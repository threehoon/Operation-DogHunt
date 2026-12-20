"""Persist one daily engine result in the caller's transaction. No model or provider I/O."""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.models.forecast import AnalysisRun, GameRevision
from app.services.forecast import archive, protocol, slots
from app.services.forecast.conversation import DECISION_VERSION, LEGACY_VERSION, public_decisions
from app.services.wagers import WagerError


def finish(session: Session, slot_id: UUID, *, started_at: datetime, ended_at: datetime,
           reply: str = '', outcome: str = 'done') -> AnalysisRun:
    """Accept a trusted worker's public answer only. Replays must match the original result."""
    slot = slots._get(session, slot_id)
    start, end = archive._utc(started_at), archive._utc(ended_at)
    snapshot = slot.snapshot
    if (not slot.staged_at or not snapshot or archive._digest(snapshot) != slot.snapshot_hash
            or slot.protocol != protocol.PROTOCOL or archive._digest(slot.versions) != slot.version_hash
            or not slot.staged_at <= start <= slot.deadline or end < start
            or (slot.state != 'pending' and not slot.run_id)):
        raise WagerError(409, 'inactive_slot', '该档位未冻结、已停用、已过期或已变更。')
    program = slot.engine == 'program'
    event, = snapshot['events']
    card = snapshot['analysis'][event['id']]
    model = slot.versions.get('model')
    if (card.get('version') != slot.versions.get('algorithm') or not isinstance(reply, str)
            or outcome not in ('done', 'failed', 'timeout') or (reply and (program or outcome != 'done'))
            or (not program and (not model or not slot.versions.get('prompt')
                                 or (outcome == 'done' and not reply.strip())))):
        raise WagerError(422, 'invalid_engine_output', '引擎版本、公开回答或完成状态不匹配。')
    previous = session.get(AnalysisRun, slot.run_id) if slot.run_id else None
    version = previous.versions.get('decision_version') if previous else LEGACY_VERSION if program else DECISION_VERSION
    versions = dict(slot.versions, protocol=slot.protocol, offset_minutes=slot.offset_minutes,
                    engine=slot.engine, version_hash=slot.version_hash, decision_version=version)
    public = archive._public(reply)
    request_id = f'daily:{slot.id}'
    digest = archive._digest(dict(request_id=request_id, snapshot=slot.snapshot_hash, versions=versions,
                                  start=start.isoformat(), end=end.isoformat(), outcome=outcome, reply=public))
    if slot.run_id:
        if previous and previous.request_hash == digest and archive._digest(previous.snapshot) == slot.snapshot_hash:
            return previous
        raise WagerError(409, 'daily_conflict', '同一时点已有不同的完成记录。')
    run = AnalysisRun(id=uuid4(), request_id=request_id, request_hash=digest, source='daily', kind='analysis',
                      model='' if program else model, outcome=outcome, reply=public, versions=versions,
                      started_at=start, ended_at=end, snapshot=snapshot, snapshot_hash=slot.snapshot_hash)
    game = session.get(GameRevision, (slot.game_id, slot.game_revision))
    decisions = public_decisions(snapshot, public) if not program and outcome == 'done' else []
    predictions = []
    if outcome == 'done':
        for row in archive._predictions(run, event, game, decisions):
            if row.engine != slot.engine:
                continue
            if end > slot.deadline:
                row.eligible, row.exclusion = False, 'engine_after_deadline'
            predictions.append(row)
    session.add(run)
    session.flush()
    failure = None if outcome == 'done' else {'state': 'failed', 'reason': outcome}
    slots.lock(session, slot_id, failure, at=end, run_id=run.id)
    session.add_all(predictions)
    session.flush()
    return run
