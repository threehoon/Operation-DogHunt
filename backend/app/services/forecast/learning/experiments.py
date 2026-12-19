"""Sequential whole-day trials. Never fit against a validation or holdout score."""
from datetime import date, timedelta
from statistics import fmean

from sqlalchemy import select

from app.models.learning import Calibration, LearningCase, LearningDay
from app.services.forecast import archive, protocol
from app.services.strategy_lab import research, review
from . import cases


def reference(f):
    return {k:f[k] for k in ('game_id','day','home','away','as_of')} | {'batch_id':archive._digest(f)}


def training(rows, key):
    shared = [f for f in rows if f['status']=='final' and f['markets'][key]['base']['error'] is not None
              and f['markets'][key]['line'] is not None]
    if len(shared)<research.MIN_GAMES['train'] or len({f['day'] for f in shared})<research.MIN_DAYS['train']:
        return None
    errors = [f['markets'][key]['base']['error'] for f in shared]
    bias = round(fmean(errors), 1)
    if not bias:
        return None
    support, counter = [], []
    for f, error in zip(shared, errors):
        (support if error*bias>0 else counter).append(dict(reference(f), error=error))
    if len({f['day'] for f in support}) < 2:
        return None
    label = '总分' if key=='total' else '主队净胜分'
    return review._hypothesis(key, 'daily_calibration_v1', f'{label}原始估计平均偏差 {bias:+.1f}，试算 {-bias:+.1f} 分',
                              support, counter, len(rows)-len(shared), '未同时优于原始估分和同期盘口则不采用。')


def adjustment(proposal):
    return -round(fmean(r['error'] for r in proposal['support']+proposal['counterexamples']), 1)


def compare(rows, exp, phase):
    key = exp.market
    shared = []
    deltas = {'V2':[], 'market':[]}
    shift = adjustment(exp.proposal)
    start = archive._utc(exp.stages[phase]['at'])
    for f in rows:
        m = f['markets'].get(key)
        if (not m or m['experiment'] != exp.id or m['phase'] != phase or not m['trial']
                or m['line'] is None or m['base']['error'] is None or m['trial']['error'] is None
                or not start < archive._utc(f['as_of']) < archive._utc(f['observed'])
                or round(m['trial']['estimate']-m['base']['estimate'], 1) != shift):
            continue
        shared.append(f)
        loss = abs(m['trial']['error'])
        deltas['V2'].append((f['day'], abs(m['base']['error'])-loss))
        deltas['market'].append((f['day'], abs(m['line']-m['actual'])-loss))
    n = len(shared)
    days = len({f['day'] for f in shared})
    enough = n >= research.MIN_GAMES[phase] and days >= research.MIN_DAYS[phase]
    gains = {k:dict(points=round(fmean(v for _,v in values),6) if values else None,
                    interval=research._interval(values) if enough and phase=='holdout' else None)
             for k,values in deltas.items()}
    summary = dict(shared=n, shared_days=days, all=len(rows), gains=gains,
                   coverage=n/len(rows) if rows else 0, enough=enough,
                   base=cases.summarize([f['markets'][key]['base'] for f in shared]),
                   current=cases.summarize([f['markets'][key] for f in shared]),
                   trial=cases.summarize([f['markets'][key]['trial'] for f in shared]),
                   digest=archive._digest(rows))
    summary['passed'] = bool(research._sufficient(summary,phase) and research._passes(summary,key,phase=='holdout')
                             and summary['trial']['mae'] < summary['current']['mae'])
    if enough:
        summary['evidence'] = [dict(day=f['day'], game_id=f['game_id'], home=f['home'], away=f['away'],
                                    base=m['base']['estimate'], trial=m['trial']['estimate'], actual=m['actual'],
                                    line=m['line']) for f in shared for m in (f['markets'][key],)]
    return summary, shared


def transition(exp, state, now, reason, actor='系统'):
    exp.state = state
    exp.history = [*exp.history, dict(state=state, at=now.isoformat(), reason=reason, actor=actor)]


def ordered(session):
    days = {d.day:d.report for d in session.scalars(select(LearningDay).order_by(LearningDay.day))}
    rows = {}
    for case in session.scalars(select(LearningCase).order_by(LearningCase.day, LearningCase.game_id)):
        if str(case.game_id) in days.get(case.day,{}).get('members',[]):
            rows.setdefault(case.day,[]).append(case.facts)
    return days, rows


def window(days, rows, start, end=None):
    group = []
    for day, report in days.items():
        if day < start or (end and day>end):
            continue
        if not report['complete']:
            break
        unregistered = report.get('unregistered_fixtures', {})
        if len(rows.get(day, [])) + len(unregistered) != report['games']:
            break
        if 'final' in unregistered.values():
            continue
        group.extend(f for f in rows.get(day,[]) if f['status']!='canceled')
    return group


def advance(session, now):
    days, rows = ordered(session)
    for key in cases.MARKETS:
        old = list(session.scalars(select(Calibration).filter_by(market=key).order_by(Calibration.created_at.desc())))
        for exp in old:
            if exp.state not in ('validate','holdout','pending','active'):
                continue
            for name, stage in exp.stages.items():
                if 'end' not in stage:
                    continue
                data = window(days, rows, date.fromisoformat(stage['start']), date.fromisoformat(stage['end']))
                if archive._digest(data) != stage['digest']:
                    transition(exp, 'invalid', now, '赛程、终场或原始证据已变化，停用并重新学习')
                    break
        current = next((x for x in old if x.state in ('validate','holdout','pending')), None)
        if not current:
            start = date.min
            if old:
                # A failed or completed exam must never become the next fit's training set.
                last = max(date.fromisoformat(s['end']) for s in old[0].stages.values() if s.get('end'))
                start = last + timedelta(days=1)
            data = window(days, rows, start)
            proposal = training(data, key)
            if not proposal or any(x.id == proposal['id'] for x in old):
                continue
            exp = Calibration(id=proposal['id'], market=key, created_at=now, proposal=proposal, history=[],
                              stages={'train':dict(start=data[0]['day'],end=data[-1]['day'],digest=archive._digest(data)),
                                      'validate':_next(now)})
            transition(exp, 'validate', now, proposal['statement'])
            from .approval import propose
            if propose(exp):
                session.add(exp)
        elif current.state in ('validate','holdout'):
            phase = current.state
            stage = current.stages[phase]
            data = window(days, rows, date.fromisoformat(stage['start']))
            stats, _ = compare(data,current,phase)
            if not stats['enough']:
                current.stages = dict(current.stages, **{phase:{**stage, **stats}})
                continue
            current.stages = dict(current.stages, **{phase:{**stage, **stats,'end':data[-1]['day']}})
            if not stats['passed']:
                transition(current,'failed',now,'覆盖率、误差改善或稳定性未达标')
            elif phase=='validate':
                current.stages = dict(current.stages,holdout=_next(now))
                transition(current,'holdout',now,'验证通过，冻结参数进入独立考试')
            else:
                transition(current,'pending',now,'独立考试通过，等待人工确认')
    session.flush()


def _next(now):
    return dict(start=str(now.astimezone(protocol.ET).date()+timedelta(days=1)), at=now.isoformat())
