"""Daily trial proofs are reconstructed from the archive before approval and rechecked at use."""
from datetime import date, datetime, UTC
import logging
import sqlite3

from sqlalchemy import select

from app.core.config import get_settings
from app.models.learning import Calibration
from app.services.forecast import archive, daily_history
from app.services.strategy_lab import batch, review
from app.services.wagers import transaction, WagerError
from . import cases, experiments as lab

log = logging.getLogger(__name__)
ERRORS = (ValueError, KeyError, TypeError, OSError, sqlite3.Error, IndexError)


def path():
    value = get_settings().research_journal
    if not value or not value.is_absolute() or not value.is_file() or value.is_symlink():
        raise ValueError('missing journal')
    return value


def propose(exp):
    try:
        review.Journal.propose_existing(path(), exp.id, 'daily-training', exp.proposal)
        return [e['action'] for e in review.read_status(path(),exp.id)['events']] == ['propose']
    except ERRORS:
        log.warning('learning.proposal journal unavailable')


def evidence(session, exp, at, *, rebuild=False):
    days, rows = lab.ordered(session)
    last = date.min
    for phase in ('train','validate','holdout'):
        stage = exp.stages[phase]
        start, end = date.fromisoformat(stage['start']), date.fromisoformat(stage['end'])
        if start <= last or start>end or (phase != 'train' and archive._utc(stage['at']) >= at):
            raise ValueError('invalid time split')
        data = lab.window(days, rows, start, end)
        if not data or stage['digest'] != archive._digest(data) or data[-1]['day'] != str(end):
            raise ValueError('changed evidence')
        if rebuild:
            rebuilt = {}
            for day in sorted(d for d in days if start<=d<=end):
                fresh = sorted(cases.collect(session, day, at, {}), key=lambda x:str(x[0].game_id))
                rebuilt[day] = [facts for _, facts in fresh]
            if lab.window(days, rebuilt, start, end) != data:
                raise ValueError('archive no longer matches')
        last = end
        if phase=='train':
            if lab.training(data,exp.market) != exp.proposal:
                raise ValueError('changed training')
        else:
            stats, shared = lab.compare(data,exp,phase)
            if not stats['passed'] or any(stage[k]!=v for k,v in stats.items()):
                raise ValueError('unverified trial')
    counters = []
    for f in shared:
        m = f['markets'][exp.market]
        if abs(m['trial']['error']) >= min(abs(m['base']['error']),abs(m['actual']-m['line'])):
            counters.append(lab.reference(f))
    return dict(hypothesis_id=exp.id,market=exp.market,protocol=exp.proposal['protocol'],
                method='daily_calibration_v1',mode='prospective',result='supported',
                cases=[lab.reference(f) for f in shared],counterexamples=counters,
                result_ref='sha256:'+batch.digest(exp.stages))


def verify_archive(proposal, payload, at):
    with daily_history._read_session() as session:
        exp = session.get(Calibration,proposal['id'])
        if (not exp or exp.state!='pending' or exp.proposal!=proposal
                or evidence(session,exp,at,rebuild=True)!=payload):
            raise ValueError('daily proof does not match')


def effective(session, exp):
    try:
        events = review.read_status(path(),exp.id)['events']
        if not events or events[-1]['action']!='approve' or events[0]['payload']!=exp.proposal:
            return False
        if events[-2]['payload']!=evidence(session,exp,datetime.now(UTC)):
            return False
        return current_results(session,exp)
    except ERRORS:
        return False


def current_results(session,exp):
    from app.models.forecast import Game, Result
    from app.services.forecast import scoring
    days, rows = lab.ordered(session)
    active = {str(r.game_id):(r.game_revision,r.revision,r.source_hash) for r in session.scalars(
        select(Result).join(Game,Game.id==Result.game_id).where(Game.current_revision==Result.game_revision,
        scoring.active_result()).order_by(Result.revision))}
    for stage in exp.stages.values():
        start, end = (date.fromisoformat(stage[key]) for key in ('start', 'end'))
        for f in lab.window(days, rows, start, end):
            if f['status'] in ('final', 'missed') and active.get(f['game_id']) != (
                    f['revision'], f['result_revision'], f['source_hash']):
                return False
    return True


def decide(key, action, actor, reason, version):
    with transaction() as session:
        archive._lock_archive(session)
        exp = session.get(Calibration,key,with_for_update=True)
        if (not exp or exp.state != ('active' if action=='withdraw' else 'pending')
                or version!=archive._digest([exp.stages,exp.history])):
            raise WagerError(409,'learning_changed','记录已变化，请刷新后核对。')
        now = datetime.now(UTC)
        try:
            if action=='approve':
                if not get_settings().forecast_learning:
                    raise ValueError('learning disabled')
                proof = evidence(session,exp,now,rebuild=True)
                journal = review.Journal(path())
                events = journal.events(key)
                if not events or events[0]['payload']!=exp.proposal:
                    raise ValueError('missing preregistration')
                if events[-1]['action']=='propose':
                    journal.append('verify',key,'daily-archive-verifier',proof)
                    events = journal.events(key)
                if events[-1]['action']=='verify' and events[-1]['payload']==proof:
                    journal.append('approve',key,actor,dict(reason=reason,
                                   verification_hash=batch.digest(proof)),human=True)
                if not effective(session,exp):
                    raise ValueError('approval mismatch')
                for old in session.scalars(select(Calibration).filter_by(market=exp.market,state='active')):
                    lab.transition(old,'replaced',now,'已由新版本替代',actor)
                state='active'
            else:
                state='rejected' if action=='reject' else 'withdrawn'
                try:
                    journal = review.Journal(path())
                    events = journal.events(key)
                    if events and events[-1]['action']!='withdraw':
                        journal.append('withdraw',key,actor,dict(reason=reason),human=True)
                except ERRORS:
                    reason += '（本地已停用，审核簿暂不可写）'
        except ERRORS as exc:
            log.warning('learning.review %s',type(exc).__name__)
            raise WagerError(409,'learning_evidence','审核簿缺失、未预登记或证据已变化，未启用。') from None
        lab.transition(exp,state,now,reason,actor)
        return dict(id=key,state=state)
