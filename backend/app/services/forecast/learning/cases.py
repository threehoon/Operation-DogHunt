"""Build daily projections from the registered primary slots, never from a new prediction."""
from datetime import timedelta
from decimal import Decimal
from statistics import fmean

from sqlalchemy import and_, select

from app.models.forecast import Game, GameAlias, GameRevision, AnalysisRun, Prediction, PredictionScore
from app.models.learning import LearningCase, LearningDay
from app.models.slots import AnalysisSlot
from app.services.forecast import archive, daily_history, daily_progress, protocol, scoring

MARKETS = ('total', 'spread')


def registered(session):
    return set(session.scalars(select(GameRevision.game_date).join(
        Game, and_(Game.id == GameRevision.game_id, Game.current_revision == GameRevision.revision)
    ).join(AnalysisSlot, and_(AnalysisSlot.game_id == Game.id,
                              AnalysisSlot.game_revision == Game.current_revision)).where(
        AnalysisSlot.protocol == protocol.PROTOCOL, AnalysisSlot.engine == 'program',
        AnalysisSlot.offset_minutes == protocol.PRIMARY).distinct()))


def metric(estimate, actual, threshold, decision):
    error = round(estimate - actual, 4) if estimate is not None else None
    verdict = None
    if decision.get('status') == 'lean' and threshold is not None and estimate != threshold and estimate is not None:
        verdict = scoring._verdict((actual - threshold) * (1 if estimate > threshold else -1))
    return dict(estimate=estimate, actual=actual, error=error, line=threshold,
                decision=decision.get('status'), verdict=verdict)


def summarize(rows):
    values = [x['error'] for x in rows if x.get('error') is not None]
    counts = {k: sum(x.get('verdict') == k for x in rows) for k in ('win', 'loss', 'push')}
    n = counts['win'] + counts['loss']
    passes = sum(x.get('decision') == 'pass' for x in rows)
    return dict(n=len(values), high=sum(x > 0 for x in values), low=sum(x < 0 for x in values),
                bias=round(fmean(values), 3) if values else None,
                mae=round(fmean(map(abs, values)), 3) if values else None,
                hit=round(counts['win']/n, 4) if n else None, passes=passes,
                pass_rate=round(passes/len(rows), 4) if rows else None, **counts)


def project(session, slot, game, result, run, ai, now):
    snap = slot.snapshot or {}
    valid = (game.commence_time and slot.state == 'locked' and run and run.source == 'daily' and run.outcome == 'done'
             and run.ended_at == slot.locked_at and slot.book == protocol.BOOK
             and slot.deadline == game.commence_time - timedelta(minutes=protocol.PRIMARY)
             and slot.locked_at <= slot.deadline and slot.snapshot_hash == archive._digest(snap)
             == run.snapshot_hash == archive._digest(run.snapshot))
    state = 'pending'
    if result and (not game.commence_time or game.commence_time < result.captured_at) and result.captured_at <= now:
        state = 'final' if valid else 'missed'
    facts = dict(day=game.game_date.isoformat(), game_id=str(slot.game_id), home=game.home_team,
                 away=game.away_team, revision=game.revision, status=state, markets={})
    if state == 'pending':
        return facts
    h, a = result.home_score, result.away_score
    facts.update(score=[h, a], overtime='OT' in str(result.snapshot.get('status')).upper(),
                 result_revision=result.revision, source_hash=result.source_hash,
                 observed=result.captured_at.isoformat())
    if not valid:
        return facts
    event, = snap['events']
    card = snap['analysis'][event['id']]
    if archive._time_exclusion(run,game,card):
        return dict(facts,status='missed')
    predictions = {p.market:p for p in session.scalars(select(Prediction).filter_by(run_id=run.id,engine='program'))}
    trials = snap.get('calibration', {})
    facts.update(as_of=slot.locked_at.isoformat(), frozen=slot.snapshot_hash,
                 missing=card.get('missing', []), reasons=card.get('evidence', []),
                 ai=ai.reply if ai and ai.snapshot_hash == slot.snapshot_hash and ai.ended_at <= slot.deadline else None)
    inputs = (slot.evidence or {}).get('inputs', {})
    teams = [event['home_team'], event['away_team']]
    readings = [(inputs.get('team_stats') or {}).get('teams', {}).get(t, {}) for t in teams]
    facts['baseline'] = dict(pace=[r.get('pace') for r in readings], efg=[r.get('efg_pct') for r in readings],
                             injuries=[[(r['player'],r.get('status')) for r in
                                        (inputs.get('injuries') or {}).get('teams',{}).get(t,[])] for t in teams])
    facts['algorithm'] = run.versions.get('algorithm')
    for key, actual in [('total', h+a), ('spread', h-a)]:
        rec = trials.get(key, {})
        current = card.get(key) or {}
        base = rec.get('base', current)
        raw = next((o['point'] for b in event['bookmakers'] if b['key'] == protocol.BOOK
                    for m in b['markets'] if m['key'] == key+'s' for o in m['outcomes']
                    if o['selection'] == ('Over' if key == 'total' else event['home_team'])), None)
        line = -raw if key == 'spread' and raw is not None else raw
        pred = predictions.get(key)
        if (not pred or not pred.eligible or raw is None or archive._quote_exclusion(
                event,key,'home' if key=='spread' else 'over',protocol.BOOK,
                Decimal(str(raw)),slot.locked_at,slot.captured_at)):
            current = base = rec = {}
            line = None
        def measure(choice):
            return metric(choice.get('estimate'), actual, line, choice)
        facts['markets'][key] = dict(**measure(current), base=measure(base),
                                     trial=measure(rec['trial']) if rec.get('trial') else None,
                                     experiment=rec.get('id'), phase=rec.get('phase'),
                                     applied=rec.get('applied'), reason=current.get('confidence_reason'))
        if current.get('status')=='lean':
            score = session.get(PredictionScore,(pred.id,result.revision))
            facts['markets'][key]['verdict'] = score.verdict if score else None
    t, s = (facts['markets'][m]['estimate'] for m in MARKETS)
    if None not in (t, s):
        facts['teams'] = [metric((t+s)/2, h, None, {}), metric((t-s)/2, a, None, {})]
    return facts


def collect(session, day, now, canceled, *, calendar=None):
    rows = []
    for gid, (slot, model) in daily_history._selected_slots(session, day).items():
        if session.get(Game, gid).current_revision != slot.game_revision:
            continue
        game = session.get(GameRevision, (gid, slot.game_revision))
        previous = session.get(LearningCase, gid)
        source = session.scalar(select(GameAlias.source_id).filter_by(game_id=gid, source='bdl'))
        flag = canceled.get((str(source),game.home_team,game.away_team))
        if calendar and calendar['states'].get(source) == 'canceled':
            at = calendar['at']
            if not flag or flag[0] < at:
                flag = (at, True)
        if previous and previous.slot_id == slot.id and previous.facts['status']=='canceled':
            old = previous.facts['cancel_at']
            if not flag or flag[0] < old:
                flag = (old,True)
        if flag and flag[1]:
            facts = dict(day=day.isoformat(),game_id=str(gid),status='canceled',cancel_at=flag[0],
                         home=game.home_team,away=game.away_team,markets={})
        else:
            run = session.get(AnalysisRun, slot.run_id) if slot.run_id else None
            ai = session.get(AnalysisRun, model.run_id) if model and model.state == 'locked' and model.run_id else None
            facts = project(session, slot, game, scoring._latest(session, game), run, ai, now)
        rows.append((slot, facts))
    return rows


def refresh(session, day, now, canceled, *, view=None, known_ids=(), minimum=0, known_at=None):
    report = session.get(LearningDay, day, with_for_update=True)
    calendar = (report.report or {}).get('calendar', {}) if report else {}
    earliest = max(filter(None, (known_at, calendar.get('earliest'))), key=archive._utc, default=None)
    observed_at = view['completion'] if view and day in view['plans'] else None
    if (observed_at and daily_progress._day_start_utc(day) <= observed_at <= now
            and (not earliest or observed_at >= archive._utc(earliest))
            and (not calendar.get('at') or observed_at > archive._utc(calendar['at']))):
        ids = set(known_ids) | {int(key) for key in calendar.get('states', {})}
        states = daily_progress.fixture_states(day, view['schedule'], ids)
        calendar = dict(calendar, at=observed_at.isoformat(),
                        states={str(key): state for key, state in states.items()})
    calendar = dict(calendar, states={**{str(key): 'pending' for key in known_ids}, **calendar.get('states', {})},
                    minimum=max(minimum, calendar.get('minimum', 0)), earliest=earliest)
    current_calendar = calendar if verified_calendar(calendar) else None
    rows = collect(session, day, now, canceled, calendar=current_calendar)
    source_ids = set(session.scalars(select(GameAlias.source_id).where(
        GameAlias.source == 'bdl', GameAlias.game_id.in_([slot.game_id for slot, _ in rows]))))
    cases = []
    for slot, facts in rows:
        case = session.get(LearningCase, slot.game_id)
        digest = archive._digest(facts)
        if not case:
            case = LearningCase(game_id=slot.game_id, extra={})
            session.add(case)
        if case.digest != digest or case.slot_id != slot.id:
            case.day, case.slot_id, case.digest, case.facts, case.extra = day, slot.id, digest, facts, {}
        cases.append(case)
    if not report:
        report = LearningDay(day=day, ai={})
        session.add(report)
    unregistered = {key: state for key, state in calendar['states'].items() if key not in source_ids}
    update_report(report, cases, now, calendar=calendar, unregistered=unregistered)
    session.flush()
    return cases


def verified_calendar(calendar):
    at, earliest = calendar.get('at'), calendar.get('earliest')
    return at is not None and (earliest is None or archive._utc(at) >= archive._utc(earliest))


def update_report(report, cases, now, *, calendar=None, unregistered=None):
    previous = report.report or {}
    if calendar is None:
        calendar = previous.get('calendar', {})
        unregistered = previous.get('unregistered_fixtures', {})
    states = calendar.get('states', {})
    complete = (verified_calendar(calendar) and bool(states) and len(states) >= calendar.get('minimum', 0)
                and 'pending' not in states.values()
                and all(case.facts['status'] != 'pending' for case in cases))
    ordered = sorted(cases, key=lambda c: str(c.game_id))
    evidence = [(x.digest, {k:v for k,v in x.extra.items() if k not in ("checked","attempts","sources")}) for x in ordered]
    digest = archive._digest(evidence if complete and not unregistered else [evidence, complete, unregistered])
    rows = [x.facts for x in ordered]
    valid = [x for x in rows if x['status'] == 'final']
    report.report = dict(games=len(rows)+len(unregistered), finals=len(valid), complete=complete,
                         canceled=sum(x['status']=='canceled' for x in rows)+sum(x=='canceled' for x in unregistered.values()),
                         missed=sum(x['status']=='missed' for x in rows)+sum(x=='final' for x in unregistered.values()),
                         members=[r['game_id'] for r in rows], calendar=calendar,
                         unregistered_fixtures=unregistered,
                         markets={m: summarize([r['markets'][m] for r in valid]) for m in MARKETS})
    if report.ai and digest != report.digest:
        report.ai = dict(report.ai, state='stale')
    if digest != report.digest:
        report.digest, report.updated_at = digest, now
