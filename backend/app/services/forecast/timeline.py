"""Local, revision-bound single-game evidence. Never expose raw replies, tickets or snapshots."""
from collections import defaultdict
from datetime import UTC, datetime
import re

from sqlalchemy import func, select, text
from sqlalchemy.orm import defer, load_only

from app.models.forecast import AnalysisRun, Game, GameRevision, Prediction, PredictionScore, Result, ResultWithdrawal
from app.models.forecast_notes import Review
from app.models.slots import AnalysisSlot
from app.models.wagers import Wager, WagerReconciliation
from app.services.forecast import archive, comparison, evaluation, references, scoring
from app.services.forecast.conversation import public_decisions
from app.services.forecast.rules import confirmed_rules
from app.services.personal_statistics import period_scope
from app.services.wager_games import eastern_day
from app.services.wagers import WagerError, number, transaction


_ORDER = ('slot', 'snapshot', 'prediction', 'reference', 'wager', 'result', 'reconciliation')
_SOURCES = {'odds', 'schedule', 'injuries', 'season_strength', 'team_efficiency', 'team_form', 'schedule_rest',
            'season', 'efficiency', 'market_signals', 'standings', 'form', 'rest'}
_FACTORS = {'strength', 'pace', 'rest', 'injury', 'movement', 'price', 'opponent_adjusted', 'rolling_errors'}


def _read_only(session):
    if session.get_bind().dialect.name == 'postgresql':
        session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))


def _game(g, current, sources, predictions, wagers, result):
    status = 'pending'
    if result:
        status = 'home_win' if result.home_score > result.away_score else 'away_win'
    return dict(game_id=g.game_id, game_revision=g.revision, current_revision=current, game_date=g.game_date,
                home_team=g.home_team, away_team=g.away_team, commence_time=g.commence_time,
                sources=sorted(sources), prediction_count=predictions, wager_count=wagers, result=status,
                home_score=result.home_score if result else None, away_score=result.away_score if result else None,
                result_revision=result.revision if result else None, review_category=None, review_status=None)


def _tickets(session, conditions, *, detail=False):
    # Same identity rules as comparison. Do not attach unmatched trades to a nearby revision.
    stmt = select(Wager).where(*conditions)
    if detail:
        stmt = stmt.options(defer(Wager.notes), defer(Wager.market))
    else:
        stmt = stmt.options(load_only(Wager.game_date, Wager.home_team, Wager.away_team, Wager.game_ref,
                                      Wager.commence_time, Wager.market_type))
    matches, tickets = {}, defaultdict(list)
    for w in session.scalars(stmt):
        identity = w.game_date, w.home_team, w.away_team, w.game_ref, w.commence_time
        if identity not in matches:
            matches[identity], _ = scoring._game_for_wager(session, w)
        match = matches[identity]
        if match:
            tickets[match.game_id, match.revision].append(w)
    return tickets


def _reviews(session, where):
    # Rank before applying status/category. No personal prose or facts are needed here.
    rank = func.row_number().over(partition_by=(Review.game_id, Review.game_revision, Review.market),
                                  order_by=Review.version.desc()).label('rank')
    ranked = (select(Review.game_id, Review.game_revision, Review.market, Review.category, Review.status, rank)
              .join(GameRevision).where(*where).subquery())
    reviews = defaultdict(list)
    for row in session.execute(select(ranked).where(ranked.c.rank == 1)):
        reviews[row.game_id, row.game_revision].append(row)
    return reviews


def _apply_review(item, reviews, query, markets):
    scoped = [row for row in reviews if not query.market or query.market == row.market]
    if query.review_status == 'none':
        return not scoped
    matches = [row for row in scoped
               if (not (query.source or query.engine) or row.market in markets)
               and (not query.review_category or query.review_category == row.category)
               and query.review_status in (None, 'all', row.status)]
    if len(matches) == 1:
        item.update(review_category=matches[0].category, review_status=matches[0].status)
    return bool(matches) or (not query.review_category and query.review_status in (None, 'all'))


def _index(session, query, start, end):
    where, trades = [], []
    if start:
        where.append(GameRevision.game_date.between(start, end))
        trades.append(Wager.game_date.between(start, end))
    if query.team:
        where.append((GameRevision.home_team == query.team) | (GameRevision.away_team == query.team))
        trades.append((Wager.home_team == query.team) | (Wager.away_team == query.team))
    rows = session.execute(select(GameRevision, Game.current_revision).join(Game, GameRevision.game_id == Game.id)
                           .where(*where).order_by(GameRevision.game_date.desc(), GameRevision.game_id,
                                                  GameRevision.revision.desc())).all()
    if not rows:
        return []
    tickets = _tickets(session, trades)
    tracks, registered, finals = defaultdict(list), defaultdict(set), {}
    predictions = (select(Prediction.game_id, Prediction.game_revision, AnalysisRun.source,
                          Prediction.engine, Prediction.market).select_from(Prediction)
                   .join(AnalysisRun).join(GameRevision).where(*where))
    for game_id, rev, source, engine, market in session.execute(predictions):
        tracks[game_id, rev].append((source, engine, market))
    slots = select(AnalysisSlot.game_id, AnalysisSlot.game_revision, AnalysisSlot.engine).join(GameRevision).where(*where)
    for game_id, rev, engine in session.execute(slots):
        registered[game_id, rev].add(engine)
    for result in session.scalars(select(Result).join(GameRevision).where(*where, scoring.active_result()).order_by(Result.revision)
                                  .options(defer(Result.snapshot))):
        finals[result.game_id, result.game_revision] = result
    reviews = _reviews(session, where)
    items = []
    for g, current in rows:
        key = g.game_id, g.revision
        attempts, wagers = tracks[key], tickets[key]
        # Match the combination on one track, never combine one engine's market with another's source.
        evidence = attempts + [('daily', engine, None) for engine in registered[key]]
        evidence.extend(('wager', None, w.market_type) for w in wagers)
        markets = {m for s, e, m in evidence if (not query.source or query.source == s)
                   and (not query.engine or query.engine == e) and (not query.market or query.market == m)}
        # A final can have only a manual review. It proves a market, never a source or engine.
        if query.market and not (query.source or query.engine):
            markets.update(row.market for row in reviews[key] if row.market == query.market)
        if (query.source or query.engine or query.market) and not markets:
            continue
        item = _game(g, current, {s for s, _, _ in evidence}, len(attempts), len(wagers), finals.get(key))
        if not _apply_review(item, reviews[key], query, markets):
            continue
        if not query.result or item['result'] == query.result or (query.result == 'final' and key in finals):
            items.append(item)
    return items


def games(query) -> dict:
    now = datetime.now(UTC)
    start = end = None
    if query.start or query.preset not in (None, 'all'):
        period = period_scope([], eastern_day(now), query)
        start, end = period.start, period.to
    with transaction() as session:
        _read_only(session)
        rows = _index(session, query, start, end)
    stop = query.offset + query.limit
    return dict(as_of=now, scope={'from': start, 'to': end, 'timezone': 'America/New_York'},
                filters=query.model_dump(include={'source', 'engine', 'market', 'team', 'result',
                                                  'review_category', 'review_status'}), total=len(rows),
                items=rows[query.offset:stop], next_offset=stop if stop < len(rows) else None)


def _event(kind, key, at, **fields):
    return dict(id=f'{kind}:{key}', kind=kind, at=at, **fields)


def _safe_book(value):
    return value if value and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', value) else None


def _snapshot(snapshot, digest, run_id, slot=None):
    captured = slot.captured_at if slot else None
    if not slot:
        stamp = snapshot.get('capture_completed_at') or snapshot.get('fetched_at')
        if stamp:
            try:
                captured = archive._utc(stamp)
            except WagerError:
                pass  # Invalid source times are never replaced by the answer time.
    return _event('snapshot', slot.id if slot else run_id, slot.staged_at if slot else captured,
                  run_id=run_id, slot_id=slot.id if slot else None, source='daily' if slot else 'chat',
                  engine=slot.engine if slot else None, phase=str(slot.offset_minutes) if slot else 'chat',
                  snapshot_hash=digest, captured_at=captured, staged_at=slot.staged_at if slot else None,
                  book=_safe_book(slot.book if slot else (snapshot.get('selection') or {}).get('bookmaker_key')),
                  sources=sorted(_SOURCES.intersection(snapshot.get('sources') or {})))


def _proof(run, p):
    card = (run.snapshot.get('analysis') or {}).get(p.event_id) or {}
    # Only known program facts and independently parseable public decision lines are displayable.
    missing = [x for x in card.get('missing') or [] if isinstance(x, str) and
               (x in ('spread', 'total') or re.fullmatch(r'[\u4e00-\u9fff、（）， 0-9/]{1,90}', x))]
    lines = p.basis if isinstance(p.basis, list) else [p.basis]
    if p.engine == 'program':
        return [x for x in lines if isinstance(x, str) and x in _FACTORS], missing
    proof = []
    for line in lines:
        if not isinstance(line, str) or len(line) > 150 or len(line.splitlines()) != 1:
            continue
        for decision in public_decisions(run.snapshot, line):
            if (decision['event_id'] == p.event_id and decision['market'] == p.market
                    and decision['decision'] == p.decision and decision['side'] == p.side
                    and archive._decimal(decision['line']) == p.line):
                proof.append(line)
    return proof, missing


def _attempts(session, fields, current, results, scores, events):
    slots = {}
    for slot in session.scalars(select(AnalysisSlot).filter_by(**fields).options(defer(AnalysisSlot.evidence))):
        if (archive._digest(slot.versions) != slot.version_hash or
                (slot.snapshot_hash and archive._digest(slot.snapshot) != slot.snapshot_hash)):
            raise WagerError(409, 'snapshot_mismatch', '登记或快照摘要不一致。')
        events.append(_event('slot', slot.id, slot.registered_at, slot_id=slot.id, engine=slot.engine,
                             phase=str(slot.offset_minutes), state=slot.state, reason=slot.reason,
                             deadline=slot.deadline, locked_at=slot.locked_at))
        if slot.snapshot_hash:
            events.append(_snapshot(slot.snapshot, slot.snapshot_hash, slot.run_id, slot))
        if slot.run_id:
            slots[slot.run_id] = slot
    linked = comparison._linked(session, select(Prediction.id).filter_by(**fields))
    positions = references.positions(session, fields['game_id'], fields['game_revision'])
    shown = set()
    latest = results[-1].revision if results else None
    for p, run, marked, active in linked.values():
        slot = slots.get(run.id)
        if run.source == 'daily' and (not slot or slot.snapshot_hash != run.snapshot_hash or slot.engine != p.engine):
            raise WagerError(409, 'snapshot_mismatch', '引擎记录与冻结时点不符。')
        if run.source == 'chat' and run.id not in shown:
            shown.add(run.id)
            events.append(_snapshot(run.snapshot, run.snapshot_hash, run.id))
        first, last = positions.get((p.market, p.engine), (None, None))
        valid = current and active
        basis, missing = _proof(run, p)
        verdict = None
        score = scores.get((p.id, latest))
        if valid and p.side:
            verdict = score.verdict if score else 'pending'
        events.append(_event('prediction', p.id, p.locked_at, prediction_id=p.id, run_id=run.id,
                      slot_id=slot.id if slot else None, source=run.source, engine=p.engine,
                      phase=str(slot.offset_minutes) if slot else 'chat', market=p.market, decision=p.decision,
                      side=p.side, line=evaluation._number(p.line), book=_safe_book(p.book),
                      confidence=p.confidence if p.confidence in ('高', '中', '低') else None,
                      eligible=valid, reason=(p.exclusion if current else 'rescheduled'),
                      first=valid and p.id == first, final=valid and p.id == last, basis=basis, missing=missing,
                      snapshot_hash=run.snapshot_hash, version=slot.version_hash if slot else evaluation._chat_version(run, p)[0],
                      verdict=verdict, result_revision=latest if score and valid else None))
        if marked:
            start = session.get(GameRevision, (p.game_id, p.game_revision)).commence_time
            events.append(_event('reference', p.id, marked, prediction_id=p.id,
                                 marked_pregame=bool(start and p.locked_at <= marked < start)))
    return linked


def _trade_events(session, game, wagers, linked, scores, latest, events):
    if not wagers:
        return
    rules = confirmed_rules(session)
    analyzed = {p.market for p, _, _, active in linked.values() if active}
    elsewhere = {w.prediction_id for w in wagers if w.prediction_id and w.prediction_id not in linked}
    references_by_id = linked | (comparison._linked(session, elsewhere) if elsewhere else {})
    versions = {w.id: w.reconciliation_version for w in wagers}
    for w in wagers:
        comparison_row = comparison._compare(w, game, None, latest, (w.id, w.revision) in rules,
                                             w.market_type in analyzed, references_by_id.get(w.prediction_id), scores)
        public = {name: comparison_row[name] for name in (
            'wager_id', 'revision', 'placed_at', 'market', 'side', 'line', 'odds', 'odds_format', 'stake',
            'amount_basis', 'currency', 'decision_source', 'prediction_id', 'status', 'relation', 'outcome',
            'reasons', 'rule_confirmed', 'personal_verdict', 'ai_verdict')}
        events.append(_event('wager', w.id, w.placed_at, **public))
    history = select(WagerReconciliation).where(WagerReconciliation.wager_id.in_(versions)).options(
        defer(WagerReconciliation.snapshot), defer(WagerReconciliation.reason))
    for rec in session.scalars(history):
        events.append(_event('reconciliation', f'{rec.wager_id}:{rec.version}', rec.confirmed_at,
                             wager_id=rec.wager_id, version=rec.version, action=rec.action, status=rec.status,
                             actual_net=number(rec.actual_net), currency=rec.currency,
                             actual_settled_at=rec.actual_settled_at, current=versions[rec.wager_id] == rec.version))


def detail(game_id, query) -> dict:
    key = game_id, query.game_revision
    fields = dict(game_id=game_id, game_revision=query.game_revision)
    events = []
    with transaction() as session:
        _read_only(session)
        game = session.get(GameRevision, key)
        if game is None:
            raise WagerError(404, 'no_game_revision', '未找到该场比赛的指定赛程版本。')
        current = session.get(Game, game_id).current_revision
        if query.prediction_id and not session.scalar(select(Prediction.id).filter_by(id=query.prediction_id, **fields)):
            raise WagerError(404, 'no_game_prediction', '该判断不属于此场比赛的指定版本，请仅查看本场。')
        results = session.scalars(select(Result).filter_by(**fields).order_by(Result.revision)).all()
        withdrawals = {w.revision: w for w in session.scalars(select(ResultWithdrawal).filter_by(**fields))}
        latest = results[-1] if results and results[-1].revision not in withdrawals else None
        for row in results:
            if archive._digest(row.snapshot) != row.source_hash:
                raise WagerError(409, 'snapshot_mismatch', '终场比分来源摘要不一致。')
            events.append(_event('result', row.revision, row.recorded_at, result_revision=row.revision,
                                 home_score=row.home_score, away_score=row.away_score,
                                 captured_at=row.captured_at, current=row is latest,
                                 withdrawn_at=withdrawals[row.revision].observed_at if row.revision in withdrawals else None))
        scores = {(s.prediction_id, s.result_revision): s for s in session.scalars(
            select(PredictionScore).filter_by(**fields))}
        linked = _attempts(session, fields, current == game.revision, results if latest else [], scores, events)
        wagers = _tickets(session, [Wager.game_date == game.game_date, Wager.home_team == game.home_team,
                                    Wager.away_team == game.away_team], detail=True).get(key, [])
        _trade_events(session, game, wagers, linked, scores, latest, events)
        sources = {run.source for _, run, _, _ in linked.values()}
        if any(e['kind'] == 'slot' for e in events):
            sources.add('daily')
        if wagers:
            sources.add('wager')
        summary = _game(game, current, sources, len(linked), len(wagers), latest)
    events.sort(key=lambda e: (e['at'] is None, e['at'], _ORDER.index(e['kind']), e['id']))
    return dict(as_of=datetime.now(UTC), game=summary, origin=query.origin, prediction_id=query.prediction_id,
                events=events)
