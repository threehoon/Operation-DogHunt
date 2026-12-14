"""Read active chat decisions and append a server-timed mark, never a wager."""
import re
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.forecast import AnalysisRun, Game, GameRevision, Prediction, PredictionRef
from app.services.forecast.archive import _digest, _lock_archive
from app.services.wagers import WagerError, number, transaction


def _prediction(session: Session, key: UUID) -> Prediction:
    item = session.get(Prediction, key)
    if item is None:
        raise WagerError(404, 'no_prediction', '未找到该判断，请核对参考编号。')
    return item


def _valid(session: Session, item: Prediction) -> bool:
    return item.eligible and session.get(Game, item.game_id).current_revision == item.game_revision


def _order(pair):
    p, run = pair
    turn = (run.versions.get('session') or {}).get('round')
    return p.locked_at, turn if type(turn) is int else 0, run.started_at, run.request_id


def unresolved(item: Prediction, run: AnalysisRun) -> bool:
    """A completed update for this market cannot silently reinstate an earlier choice."""
    if (item.engine != 'model' or item.eligible or run.kind not in ('analysis', 'update', 'deep')
            or run.outcome != 'done' or item.exclusion in ('postgame', 'incomplete')
            or len(run.snapshot.get('events', [])) != 1):
        return False
    markets = set('spread' if value == '让分' else 'total'
                  for value in re.findall(r'让分|大小分|总分', run.reply))
    return item.market in markets or (not markets and run.kind in ('update', 'deep'))


def positions(session: Session, game_id: UUID, revision: int) -> dict:
    """No direction/recommendation filter: final pass must replace an earlier pick."""
    pairs = session.execute(select(Prediction, AnalysisRun).join(AnalysisRun).where(
        Prediction.game_id == game_id, Prediction.game_revision == revision,
        AnalysisRun.source == 'chat')).all()
    result = {}
    for item, run in sorted(pairs, key=_order):
        key = item.market, item.engine
        if item.eligible:
            result[key] = (result.get(key, (item.id,))[0], item.id)
        elif key in result and unresolved(item, run):
            result[key] = (result[key][0], None)
    return result


def _describe(session: Session, item: Prediction, groups: dict) -> dict:
    run = session.get(AnalysisRun, item.run_id)
    if run.snapshot_hash != _digest(run.snapshot):
        raise WagerError(409, 'snapshot_mismatch', '快照摘要不一致，不能使用该轮。')
    version = item.game_id, item.game_revision
    game = session.get(GameRevision, version)
    ref = session.get(PredictionRef, item.id)
    eligible = _valid(session, item)
    if version not in groups:
        groups[version] = positions(session, *version)
    first, last = groups[version].get((item.market, item.engine), (None, None))
    return dict(id=item.id, game_id=item.game_id, game_revision=item.game_revision, game_date=game.game_date,
                home_team=game.home_team, away_team=game.away_team, commence_time=game.commence_time,
                market=item.market, engine=item.engine, decision=item.decision, side=item.side, line=number(item.line),
                book=item.book, locked_at=item.locked_at, eligible=eligible, request_id=run.request_id,
                exclusion=None if eligible else item.exclusion or 'rescheduled', kind=run.kind,
                first=eligible and item.id == first, final=eligible and item.id == last,
                marked_at=ref.marked_at if ref else None,
                marked_pregame=bool(ref and game.commence_time and ref.marked_at < game.commence_time))


def lookup(*, prediction_id: UUID | None = None, request_id: str | None = None) -> list[dict]:
    with transaction() as session:
        if prediction_id:
            return [_describe(session, _prediction(session, prediction_id), {})]
        run = session.scalar(select(AnalysisRun).filter_by(request_id=request_id, source='chat'))
        if not run:
            raise WagerError(404, 'no_run', '本轮没有可查档案，请核对调用编号或归档开关。')
        items = session.scalars(select(Prediction).filter_by(run_id=run.id).order_by(
            Prediction.event_id, Prediction.market, Prediction.engine)).all()
        groups = {}
        return [_describe(session, p, groups) for p in items]


def mark(prediction_id: UUID) -> dict:
    with transaction() as session:
        _lock_archive(session)
        item = _prediction(session, prediction_id)
        # The judgment UUID is the natural idempotency key. Retries keep the first timestamp.
        if not session.get(PredictionRef, prediction_id):
            now = datetime.now(UTC)
            if not _valid(session, item) or item.locked_at > now:
                raise WagerError(409, 'inactive_prediction', '该判断不属于当前有效赛前记录，不能新增参考。')
            session.add(PredictionRef(prediction_id=prediction_id, marked_at=now))
            session.flush()
        return _describe(session, item, {})


def check_link(session: Session, key: UUID, game, market: str | None) -> None:
    from app.services.forecast.scoring import _game_for_wager

    _lock_archive(session)
    item = _prediction(session, key)
    match, problem = _game_for_wager(session, game)
    if (not _valid(session, item) or not match or match.game_id != item.game_id
            or (market is not None and market != item.market)):
        raise WagerError(422, 'prediction_mismatch', problem or '参考判断与当前比赛或玩法不匹配，请核对或清空编号。')


def timing_exclusion(item: Prediction, placed_at: datetime | None) -> str | None:
    if placed_at is None:
        return 'missing_trade_time'
    if item.locked_at >= placed_at:
        return 'not_before_trade'
    return None
