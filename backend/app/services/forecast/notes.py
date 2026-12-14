"""Append-only manual review over locally verified, revision-bound public facts."""
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.forecast import Game, GameRevision, Prediction, PredictionScore
from app.models.forecast_notes import Review
from app.services.forecast import archive, comparison, scoring
from app.services.wagers import WagerError, number, transaction


def _key(item) -> dict:
    return dict(game_id=item.game_id, game_revision=item.game_revision, market=item.market)


def _evidence(session: Session, item) -> tuple[dict, str | None]:
    game = session.get(GameRevision, (item.game_id, item.game_revision))
    if not game:
        raise WagerError(404, 'no_game_revision', '未找到指定的赛程版本。')
    current = session.scalar(select(Game.current_revision).where(Game.id == item.game_id))
    final = scoring._latest(session, game)
    if final and archive._digest(final.snapshot) != final.source_hash:
        raise WagerError(409, 'snapshot_mismatch', '终场比分来源摘要不一致。')
    reason = None
    if current != game.revision:
        reason = '赛程已变更，仅可查看本版历史。'
    elif not final:
        reason = '尚无终场比分，暂不能保存赛后复盘。'

    # Resolve public references on the server. Never accept caller-supplied facts,
    # chat replies or a verdict carried over from a superseded score.
    predictions = []
    if game.commence_time:
        ids = select(Prediction.id).filter_by(**_key(item)).where(Prediction.locked_at < game.commence_time)
        linked = comparison._linked(session, ids)
        scores = dict(session.execute(select(PredictionScore.prediction_id, PredictionScore.verdict).where(
            PredictionScore.prediction_id.in_(ids), PredictionScore.result_revision == final.revision)).all()) if final else {}
        for p, run, marked, active in sorted(linked.values(), key=lambda row: (row[0].locked_at, row[0].id)):
            if not active:
                continue
            reference = marked if marked and p.locked_at <= marked < game.commence_time else None
            predictions.append(dict(
                id=f'prediction:{p.id}', prediction_id=str(p.id), source=run.source, engine=p.engine,
                decision=p.decision, side=p.side, line=number(p.line), locked_at=p.locked_at.isoformat(),
                snapshot_hash=run.snapshot_hash, version_hash=archive._digest(run.versions),
                referenced_at=reference.isoformat() if reference else None, verdict=scores.get(p.id),
            ))
    facts = dict(
        game_id=str(game.game_id), game_revision=game.revision, market=item.market,
        game_date=game.game_date.isoformat(), home_team=game.home_team, away_team=game.away_team,
        commence_time=game.commence_time.isoformat() if game.commence_time else None,
        home_score=final.home_score if final else None, away_score=final.away_score if final else None,
        result_revision=final.revision if final else None, result_hash=final.source_hash if final else None,
        predictions=predictions,
    )
    return facts, reason


def latest_reviews(session: Session) -> list[Review]:
    """Select newest before filtering: a draft supersedes a previous confirmation."""
    ranked = select(Review.id, func.row_number().over(
        partition_by=(Review.game_id, Review.game_revision, Review.market),
        order_by=Review.version.desc()).label('rank')).subquery()
    return list(session.scalars(select(Review).join(ranked, Review.id == ranked.c.id)
                                .where(ranked.c.rank == 1).order_by(Review.recorded_at.desc(), Review.id)))


def is_current(session: Session, row: Review) -> bool:
    """Unavailable/corrupt evidence is not current. Leave storage errors to the caller."""
    try:
        facts, reason = _evidence(session, row)
        return (reason is None and row.facts == facts and row.evidence_hash == archive._digest(facts)
                and set(row.evidence_ids) <= {p['id'] for p in facts['predictions']})
    except WagerError as exc:
        if exc.code not in ('no_game_revision', 'snapshot_mismatch', 'invalid_evidence'):
            raise
        return False


def _record(row: Review) -> dict:
    return dict(**_key(row), id=row.id, version=row.version, recorded_at=row.recorded_at,
                client_request_id=row.client_request_id, evidence_hash=row.evidence_hash,
                facts=row.facts, evidence_ids=row.evidence_ids, category=row.category, status=row.status,
                fact_note=row.fact_note, hypothesis=row.hypothesis, support=row.support,
                counterexample=row.counterexample, unknowns=row.unknowns, conclusion=row.conclusion)


def history(query) -> dict:
    with transaction() as session:
        if session.get_bind().dialect.name == 'postgresql':
            session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        facts, reason = _evidence(session, query)
        rows = session.scalars(select(Review).filter_by(**_key(query)).order_by(Review.version.desc()))
        records = [_record(row) for row in rows]
        return dict(**_key(query), version=records[0]['version'] if records else 0, can_save=reason is None,
                    reason=reason, evidence_hash=archive._digest(facts), facts=facts, history=records)


def append(data) -> dict:
    digest = archive._digest(data.model_dump(mode='json'))
    with transaction() as session:
        # Same transaction lock as scheduling, scoring and archive writes, including
        # the first revision where there is no review row to lock yet.
        archive._lock_archive(session)
        prior = session.scalar(select(Review).filter_by(client_request_id=data.client_request_id))
        if prior:
            if prior.request_hash != digest:
                raise WagerError(409, 'review_conflict', '此请求编号已用于其他复盘内容。')
            return _record(prior)
        version = session.scalar(select(func.max(Review.version)).filter_by(**_key(data))) or 0
        if version != data.expected_version:
            raise WagerError(409, 'stale_review', '复盘已更新，请保留输入并核对最新版本。')
        facts, reason = _evidence(session, data)
        if reason:
            raise WagerError(409, 'review_unavailable', reason)
        if archive._digest(facts) != data.evidence_hash:
            raise WagerError(409, 'stale_evidence', '赛前依据或终场比分已变更，请重新核对事实。')
        if not set(data.evidence_ids) <= {p['id'] for p in facts['predictions']}:
            raise WagerError(422, 'invalid_reference', '只能引用本场本版同玩法的有效赛前判断。')
        row = Review(**data.model_dump(exclude={'expected_version'}), facts=facts, request_hash=digest,
                     id=uuid4(), version=version + 1, recorded_at=datetime.now(UTC))
        session.add(row)
        session.flush()
        return _record(row)
