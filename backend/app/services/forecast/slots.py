"""Session-owned daily registrations. No scheduler startup, I/O or clock inferred here."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.forecast import AnalysisRun, Game, GameAlias, GameRevision
from app.models.slots import AnalysisSlot
from app.services.forecast import protocol
from app.services.forecast.identity import compatible
from app.services.forecast.archive import _digest, _lock_archive, _public, _utc, resolve_game
from app.services.strategy_lab.capture import WINDOW, moment
from app.services.wager_games import TEAM_CODE
from app.services.wagers import WagerError


def _conflict() -> WagerError:
    return WagerError(409, 'slot_conflict', '登记版本、来源、时点或已冻结的记录不一致。')


def _initial(engine, enabled, deadline, at):
    if engine == 'model' and not enabled:
        return 'disabled', 'model_disabled'
    if deadline is None:
        return 'missing', 'unknown_start'
    if at > deadline:
        return 'missing', 'registered_after_deadline'
    return 'pending', None


def _close_old(session, revision, untimed):
    rows = session.scalars(select(AnalysisSlot).filter_by(game_id=revision.game_id, state='pending')
                           .execution_options(populate_existing=True))
    for row in rows:
        if row.game_revision != revision.revision:
            reason = 'schedule_withdrawn' if untimed else 'rescheduled'
            row.state, row.reason = 'superseded', reason


def _reuse_daily_tracks(session, key, versions, existing, at, model_offsets):
    # 同一配置升级为按次授权时只替换未冻结、未过期且原先停用 AI 的主档。
    # 旧停用记录不可修改，旧程序待办标为已替代，避免之后算作漏采。
    if versions.get('collector') != 'forecast-daily-v1':
        return
    enabled = versions.get('limit_mode') == 'calls'
    alternate = dict(versions)
    if enabled:
        alternate.pop('limit_mode')
    else:
        alternate['limit_mode'] = 'calls'
    other_key = dict(key, version_hash=_digest(alternate))
    other = {(r.offset_minutes, r.engine): r for r in session.scalars(
        select(AnalysisSlot).filter_by(**other_key).execution_options(populate_existing=True))}
    for offset in protocol.OFFSETS:
        program, model = other.get((offset, 'program')), other.get((offset, 'model'))
        if not program or not model or (enabled and (offset, 'program') in existing):
            continue
        if (enabled and offset == protocol.PRIMARY and offset in model_offsets
                and program.state == 'pending' and not program.staged_at
                and program.deadline and at <= program.deadline and model.state == 'disabled'):
            program.state, program.reason = 'superseded', 'calls_enabled'
            continue
        existing[offset, 'program'], existing[offset, 'model'] = program, model


def register(session: Session, plan: dict, *, at: datetime, versions: dict,
             model_offsets: tuple[int, ...] = ()) -> list[AnalysisSlot]:
    """Register all six tracks together. Retries cannot enable a previously disabled track."""
    at, observed = _utc(at), moment(plan['schedule_completed_at'])
    versions = _public(versions)
    if (observed > at or plan.get('protocol') != protocol.PROTOCOL or plan.get('book') != protocol.BOOK
            or plan.get('primary_minutes') != protocol.PRIMARY or not isinstance(versions, dict) or not versions
            or any(type(m) is not int or m not in protocol.OFFSETS for m in model_offsets)):
        raise _conflict()
    version_hash = _digest(versions)
    _lock_archive(session)
    result, seen = [], set()
    for game in plan['games']:
        source_id = game['game_id']
        start = moment(game['start_utc']) if game['start_utc'] else None
        targets = {m: start - timedelta(minutes=m) if start else None for m in protocol.OFFSETS}
        if (type(source_id) is not int or source_id <= 0 or source_id in seen or game['date_et'] != plan['date_et']
                or {str(m): protocol.stamp(t) for m, t in targets.items() if t} != game['targets_utc']):
            raise _conflict()
        seen.add(source_id)
        status = str(game.get('schedule_status', '')).strip().casefold()
        withdrawn = start is None and status in {'tbd', 'postponed', 'ppd', 'cancelled', 'canceled'}
        # The schedule writer replaces kickoff with Q4 / Final during play.
        # Such rows must retain the original revision and its locked predictions.
        revision = resolve_game(session, source='bdl', source_id=str(source_id), game_date=date.fromisoformat(game['date_et']),
                                home_team=game['home'], away_team=game['away'], commence_time=start,
                                allow_reschedule=start is not None or withdrawn, observed_at=observed)
        _close_old(session, revision, withdrawn)
        key = dict(game_id=revision.game_id, game_revision=revision.revision,
                   protocol=protocol.PROTOCOL, version_hash=version_hash)
        existing = {(r.offset_minutes, r.engine): r for r in session.scalars(
            select(AnalysisSlot).filter_by(**key).execution_options(populate_existing=True))}
        _reuse_daily_tracks(session, key, versions, existing, at, model_offsets)
        for offset, deadline in targets.items():
            for engine in ('program', 'model'):
                row = existing.get((offset, engine))
                if row is None:
                    state, reason = _initial(engine, offset in model_offsets, deadline, at)
                    row = AnalysisSlot(**key, id=uuid4(), versions=deepcopy(versions), offset_minutes=offset,
                                       book=protocol.BOOK, engine=engine, registered_at=at,
                                       schedule_completed_at=observed, deadline=deadline, state=state,
                                       reason=reason, evidence={})
                    session.add(row)
                result.append(row)
        session.flush()
    return result


def _get(session: Session, slot_id: UUID) -> AnalysisSlot:
    _lock_archive(session)
    slot = session.get(AnalysisSlot, slot_id, populate_existing=True)
    if not slot:
        raise WagerError(404, 'slot_not_found', '未找到该时点。')
    if slot.state == 'pending' and session.get(Game, slot.game_id, populate_existing=True).current_revision != slot.game_revision:
        slot.state, slot.reason = 'superseded', 'rescheduled'
        session.flush()
    return slot


def _verify(session, slot, evidence, payload, at):
    """Only accept a server-built protocol.capture for this exact fixture and cutoff."""
    try:
        event, = payload['events']
        source_id = evidence['game_id']
        alias = session.get(GameAlias, ('bdl', str(source_id)))
        revision = session.get(GameRevision, (slot.game_id, slot.game_revision))
        tip = revision.commence_time
        captured = moment(evidence['captured_at'])
        as_of = moment(evidence['as_of'])
        if (type(source_id) is not int or not alias or alias.game_id != slot.game_id
                or evidence['protocol'] != slot.protocol or evidence['book'] != slot.book
                or evidence['offset_minutes'] != slot.offset_minutes or moment(evidence['target_utc']) != slot.deadline
                or moment(evidence['schedule_start_utc']) != tip or not compatible(tip, moment(event['commence_time']))
                or moment(event['commence_time']) != moment(evidence['odds_start_utc'])
                or evidence['event_id'] != event['id'] or payload['selection']['event_id'] != event['id']
                or payload['selection']['bookmaker_key'] != slot.book or not payload['analysis'][event['id']]
                or TEAM_CODE.get(event['home_team'], event['home_team']) != revision.home_team
                or TEAM_CODE.get(event['away_team'], event['away_team']) != revision.away_team
                or moment(payload['capture_completed_at']) != captured or moment(payload['fetched_at']) > captured
                or not slot.deadline - WINDOW <= captured <= as_of <= at <= slot.deadline
                or slot.registered_at > as_of or slot.schedule_completed_at > as_of):
            raise _conflict()
        return captured
    except (KeyError, TypeError, ValueError, AttributeError):
        raise _conflict() from None


def _reason(capture, default):
    value = capture.get('reason')
    return _public(value)[:160] if isinstance(value, str) and value else default


def stage(session: Session, slot_id: UUID, capture: dict, *, at: datetime) -> AnalysisSlot:
    """Freeze one immutable input for both enabled engines. No engine is scored yet."""
    at, slot = _utc(at), _get(session, slot_id)
    payload = _public(capture.get('payload'))
    evidence = _public(capture.get('evidence') or {})
    state = capture.get('state')
    if slot.snapshot_hash:
        if state != 'locked' or _digest(payload) != slot.snapshot_hash or evidence != slot.evidence:
            raise _conflict()
        return slot
    if slot.state != 'pending':
        return slot
    if at < max(slot.registered_at, slot.deadline - WINDOW) or state not in ('missing', 'locked'):
        raise _conflict()
    if at > slot.deadline:
        state, reason = 'missing', 'capture_after_deadline'
    elif state == 'missing':
        reason = _reason(capture, 'missing_capture')
    else:
        captured = _verify(session, slot, evidence, payload, at)
        digest = _digest(payload)
    peers = session.scalars(select(AnalysisSlot).filter_by(
        game_id=slot.game_id, game_revision=slot.game_revision, offset_minutes=slot.offset_minutes,
        protocol=slot.protocol, version_hash=slot.version_hash, state='pending').execution_options(populate_existing=True))
    for peer in peers:
        peer.evidence = deepcopy(evidence)
        if state == 'missing':
            peer.state, peer.reason = state, reason
        else:
            peer.snapshot, peer.snapshot_hash = deepcopy(payload), digest
            peer.captured_at, peer.staged_at = captured, at
    session.flush()
    return slot


def lock(session: Session, slot_id: UUID, capture: dict | None = None, *, at: datetime,
         run_id: UUID | None = None) -> AnalysisSlot:
    """Finish exactly one engine. An optional failed outcome never affects the other track."""
    at = _utc(at)
    failed = capture is not None and capture.get('state') == 'failed'
    slot = (_get(session, slot_id) if capture is None or failed
            else stage(session, slot_id, capture, at=at))
    if slot.state != 'pending':
        if run_id is not None and slot.run_id != run_id:
            raise _conflict()
        return slot
    if (at < max(slot.registered_at, slot.deadline - WINDOW) or (slot.staged_at and at < slot.staged_at)
            or (slot.snapshot_hash and _digest(slot.snapshot) != slot.snapshot_hash)
            or (not slot.staged_at and (not failed or run_id is not None))):
        raise _conflict()
    if run_id is not None:
        run = session.get(AnalysisRun, run_id)
        if (not run or run.source != 'daily' or run.ended_at != at or run.snapshot_hash != slot.snapshot_hash
                or _digest(run.snapshot) != slot.snapshot_hash
                or session.scalar(select(AnalysisSlot.id).filter_by(run_id=run_id))):
            raise _conflict()
    slot.run_id, slot.locked_at = run_id, at
    if at > slot.deadline:
        slot.state, slot.reason = 'late', 'engine_after_deadline'
    elif failed:
        slot.state, slot.reason = 'failed', _reason(capture, 'engine_failed')
    else:
        slot.state, slot.reason = 'locked', None
    session.flush()
    return slot


# Offline SQLite is single-process. PostgreSQL coordinates dispatchers
# across processes with a transaction-scoped, per-slot advisory lock.
_local_flights = set()


def _try_flight(connection, slot_id):
    return connection.scalar(text('SELECT pg_try_advisory_xact_lock(17694, :key)'),
                             {'key': slot_id.int >> 97})


@contextmanager
def in_flight(engine, slot_id):
    if engine.dialect.name == 'postgresql':
        # No archive or ledger lock is held during I/O. If the worker dies
        # PostgreSQL automatically frees this lock for the expiry sweep.
        with engine.begin() as guard:
            if not _try_flight(guard, slot_id):
                raise _conflict()
            yield
    else:
        _local_flights.add(slot_id)
        try:
            yield
        finally:
            _local_flights.discard(slot_id)


def expire(session: Session, *, at: datetime) -> int:
    """Close abandoned windows on restart; never manufacture an engine response."""
    at = _utc(at)
    _lock_archive(session)
    due = select(AnalysisSlot, Game.current_revision).join(Game, Game.id == AnalysisSlot.game_id).where(
        AnalysisSlot.state == 'pending', (AnalysisSlot.deadline < at) | (AnalysisSlot.game_revision != Game.current_revision))
    count = 0
    for slot, current in session.execute(due.execution_options(populate_existing=True)):
        if slot.engine == 'model' and slot.staged_at and slot.game_revision == current:
            if session.get_bind().dialect.name == 'postgresql':
                if not _try_flight(session, slot.id):
                    continue
            elif slot.id in _local_flights:
                continue
        if slot.game_revision != current:
            slot.state, slot.reason = 'superseded', 'rescheduled'
        else:
            slot.state = 'missing'
            slot.reason = 'engine_not_completed' if slot.staged_at else 'window_missed'
        count += 1
    session.flush()
    return count
