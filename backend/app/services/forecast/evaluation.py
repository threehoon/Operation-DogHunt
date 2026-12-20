"""Evaluate archived public decisions, never the current board, research or personal ledger."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from math import sqrt

from sqlalchemy import and_, func, select, text
from app.core.config import get_settings
from sqlalchemy.orm import defer

from app.models.forecast import AnalysisRun, Game, GameRevision, Prediction, PredictionRef, PredictionScore, Result
from app.models.slots import AnalysisSlot
from app.services.forecast import archive, references, scoring
from app.services.personal_statistics import period_scope
from app.services.strategy_lab.capture import WINDOW
from app.services.wager_games import eastern_day
from app.services.wagers import WagerError, transaction


@dataclass(frozen=True)
class Track:
    game: GameRevision
    market: str
    engine: str
    phase: str
    version: str
    versions: dict
    state: str
    reason: str | None
    slot: AnalysisSlot | None
    prediction: Prediction | None
    run: AnalysisRun | None
    result: Result | None
    verdict: str | None
    marked_at: datetime | None

    @property
    def source(self):
        return 'daily' if self.slot else 'chat'

    @property
    def protocol(self):
        return self.slot.protocol if self.slot else self.versions['archive']

    @property
    def valid(self):
        return self.state == 'locked' and self.prediction is not None and self.prediction.eligible

    @property
    def decision(self):
        if not self.valid:
            return None
        p = self.prediction
        return 'lean' if p.decision == 'pass' and p.side else p.decision

    @property
    def directed(self):
        return self.decision in ('recommend', 'lean') and bool(self.prediction.side)


def _chat_version(run, p):
    # Round number, event IDs and session identity are evidence, not engine versions.
    versions = {k: v for k, v in run.versions.items() if k not in ('session', 'cards', 'analysis_views', 'analysis_estimates')}
    versions.update(archive=versions.get('archive', 'chat-v1'), model=run.model,
                    algorithm=(run.versions.get('cards') or {}).get(p.event_id))
    return archive._digest(versions), versions


def _read(session, query, start, end):
    """Bounded number of SQL reads. Determine positions before phase/version filters."""
    dates = [GameRevision.game_date.between(start, end)] if start else []
    game_query = select(GameRevision, Game.current_revision).join(Game, Game.id == GameRevision.game_id).where(*dates)
    games = {(g.game_id, g.revision): (g, current) for g, current in session.execute(game_query)}
    if not games:
        return []

    def scoped(stmt, table):
        return stmt.join(GameRevision, and_(GameRevision.game_id == table.game_id,
                         GameRevision.revision == table.game_revision)).where(*dates)

    finals = {}
    for final in session.scalars(scoped(select(Result).where(scoring.active_result()), Result).order_by(Result.revision)):
        finals[final.game_id, final.game_revision] = final
    verdicts = {}
    for score in session.scalars(scoped(select(PredictionScore), PredictionScore)):
        final = finals.get((score.game_id, score.game_revision))
        if final and final.revision == score.result_revision:
            verdicts[score.prediction_id] = score.verdict

    statement = select(Prediction, AnalysisRun, PredictionRef.marked_at).join(
        AnalysisRun, AnalysisRun.id == Prediction.run_id).outerjoin(PredictionRef, PredictionRef.prediction_id == Prediction.id)
    statement = scoped(statement, Prediction)
    if query.source:
        statement = statement.where(AnalysisRun.source == query.source)
    if query.market:
        statement = statement.where(Prediction.market == query.market)
    if query.engine:
        statement = statement.where(Prediction.engine == query.engine)
    daily, chats, checked = {}, defaultdict(list), set()
    for p, run, marked in session.execute(statement):
        key = p.game_id, p.game_revision
        if run.id not in checked:
            if archive._digest(run.snapshot) != run.snapshot_hash:
                raise WagerError(409, 'snapshot_mismatch', '快照摘要不一致，无法核对该轮判断。')
            checked.add(run.id)
        if run.source == 'daily':
            daily[run.id, key, p.engine, p.market] = (p, run)
        elif run.source == 'chat':
            game, current = games[key]
            state, reason = 'locked', p.exclusion
            if current != p.game_revision:
                state, reason = 'superseded', 'rescheduled'
            elif run.outcome != 'done':
                state, reason = 'failed', run.outcome
            elif not p.eligible:
                state = 'excluded'
            version, versions = _chat_version(run, p)
            chats[key, p.engine, p.market].append(Track(game, p.market, p.engine, '', version, versions, state,
                  reason, None, p, run, finals.get(key), verdicts.get(p.id), marked))
    output = []
    for history in chats.values():
        history.sort(key=lambda t: references._order((t.prediction, t.run)))
        valid = [r for r in history if r.valid]
        # Preserve unsuccessful attempts if no eligible decision exists. Never let an
        # explanation, failed turn or hypothesis replace a real final judgment.
        choices = [r for r in history if r.valid or references.unresolved(r.prediction, r.run)] or history
        output.extend((replace((valid or choices)[0], phase='first'), replace(choices[-1], phase='final')))
        marked = [r for r in valid if r.marked_at and r.prediction.locked_at <= r.marked_at < r.game.commence_time]
        if marked:
            output.append(replace(max(marked, key=lambda r: (r.marked_at, r.prediction.id)), phase='reference'))
    if query.source == 'chat':
        return output
    statement = scoped(select(AnalysisSlot), AnalysisSlot).options(defer(AnalysisSlot.evidence))
    if query.engine:
        statement = statement.where(AnalysisSlot.engine == query.engine)
    for slot in session.scalars(statement):
        key = slot.game_id, slot.game_revision
        game, current = games[key]
        if (archive._digest(slot.versions) != slot.version_hash or
                (slot.snapshot_hash and archive._digest(slot.snapshot) != slot.snapshot_hash)):
            raise WagerError(409, 'snapshot_mismatch', '时点版本或冻结记录不一致，无法核对。')
        for market in ([query.market] if query.market else ['spread', 'total']):
            p, run = daily.get((slot.run_id, key, slot.engine, market), (None, None))
            state, reason = slot.state, slot.reason
            if current != slot.game_revision:
                state, reason = 'superseded', 'rescheduled'
            elif state == 'locked':
                if not p or run.snapshot_hash != slot.snapshot_hash or run.ended_at != slot.locked_at:
                    state, reason = 'excluded', 'no_matching_prediction'
                elif not p.eligible:
                    state, reason = 'excluded', p.exclusion
            output.append(Track(game, market, slot.engine, str(slot.offset_minutes), slot.version_hash, slot.versions,
                          state, reason, slot, p, run, finals.get(key), verdicts.get(p.id) if p else None, None))
    return output


def _flag(denominator, numerator, reason):
    included = bool(denominator and numerator)
    return dict(denominator=bool(denominator), numerator=included, reason=None if included else reason)


def _coverage(t):
    slot = t.slot
    registered = slot is not None and t.state not in ('disabled', 'superseded')
    sampled = bool(registered and slot.snapshot_hash and slot.deadline and slot.staged_at and slot.captured_at
                   and slot.deadline - WINDOW <= slot.captured_at <= slot.staged_at <= slot.deadline)
    reason = t.reason or t.decision or t.state
    return dict(sampling=_flag(registered, sampled, reason if slot else 'not_registered'),
                direction=_flag(t.valid and t.decision != 'insufficient', t.directed, reason),
                recommendation=_flag(t.valid, t.decision == 'recommend', reason))


def _number(value):
    parsed = archive._decimal(value)
    return float(parsed) if parsed is not None else None


def _forecast(t):
    """No synthetic scores or inferred recommendations. Positive margin is always home."""
    if not t.valid:
        return {}
    p = t.prediction
    card = (t.run.snapshot.get('analysis') or {}).get(p.event_id) or {}
    spread = t.market == 'spread'
    market = _number(card.get('consensus_home_point' if spread else 'consensus_total'))
    if spread and market is not None:
        market = -market
    estimate = _number(p.estimate)
    result = t.result
    fields = dict(home=_number(p.detail.get('home_score')), away=_number(p.detail.get('away_score')),
                  margin=estimate if spread else None, total=None if spread else estimate,
                  market=market if estimate is not None else None, paired=estimate if market is not None else None)
    if not result or result.captured_at <= p.locked_at:
        return dict(estimates=fields, errors={}, winner_correct=None)
    home, away = result.home_score, result.away_score
    actual = dict(home=home, away=away, margin=home-away, total=home+away,
                  market=home-away if spread else home+away, paired=home-away if spread else home+away)
    winner = p.detail.get('winner')
    if winner not in ('home', 'away') and fields['margin']:
        winner = 'home' if fields['margin'] > 0 else 'away'
    correct = (winner == 'home') == (home > away) if winner in ('home', 'away') else None
    return dict(estimates=fields, errors={k: round(v - actual[k], 6) for k, v in fields.items() if v is not None},
                winner_correct=correct)


def _line(t):
    """Normalize the chosen book to home/over even when the answer abstained."""
    p = t.prediction
    if p.line is not None:
        return float(-p.line if p.side == 'away' else p.line)
    for event in t.run.snapshot.get('events', []):
        if event['id'] == p.event_id:
            side = event['home_team'] if t.market == 'spread' else 'Over'
            points = [row.get('point') for book in event.get('bookmakers', []) if book.get('key') == p.book
                      for m in book['markets'] if m['key'] == t.market + 's'
                      for row in m['outcomes'] if row.get('selection') == side]
            if len(points) == 1:
                return _number(points[0])
    return None


def _sources(t):
    sources = t.run.snapshot.get('sources') or {}
    card = (t.run.snapshot.get('analysis') or {}).get(t.prediction.event_id) or {}
    result = dict(card.get('sources') or {})
    for name, data in sources.items():
        if isinstance(data, dict):
            # Timers and age counters change even when the underlying source did not.
            data = data.get('sha256') or data.get('capture_completed_at') or data.get('fetched_at')
        if data is not None and name not in ('carried', 'history_files'):
            result[name] = data
    return result


def _stability(series):
    ordered = sorted((t for t in series if t.valid and t.phase != 'reference'),
                     key=lambda t: references._order((t.prediction, t.run)))
    record = dict(first_id=None, final_id=None, first_phase=None, final_phase=None, first_side=None, final_side=None,
                  first_line=None, final_line=None, reversal=False, to_pass=False, line_changed=False, followup=False,
                  directional=False, scored=False, source_changes=[], reason='no_pair')
    if not ordered:
        return record
    first, last = ordered[0], ordered[-1]
    a, b = first.prediction, last.prediction
    record.update(first_id=a.id, final_id=b.id, first_phase=first.phase, final_phase=last.phase,
                  first_side=a.side, final_side=b.side, first_line=_line(first), final_line=_line(last),
                  first_verdict=first.verdict, final_verdict=last.verdict)
    if a.id == b.id:
        return record
    old, new = _sources(first), _sources(last)
    directional = first.directed and last.directed
    scored = bool(directional and first.verdict and last.verdict)
    followup = bool(first.source == 'chat' and first.run.session_id and first.run.session_id == last.run.session_id)
    record.update(directional=directional, scored=scored, reversal=directional and a.side != b.side,
                  to_pass=first.decision == 'recommend' and last.decision in ('lean', 'pass'), followup=followup,
                  source_changes=sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k)),
                  line_changed=None not in (record['first_line'], record['final_line']) and
                               record['first_line'] != record['final_line'],
                  reason=None if scored else ('pending_score' if directional else 'no_paired_direction'))
    return record


def _simulation(t):
    # Use the exact frozen selection. Missing or ambiguous prices are never imputed.
    if not t.directed or not t.run:
        return None, None
    p = t.prediction
    prices = []
    for event in t.run.snapshot.get('events', []):
        if event.get('id') != p.event_id:
            continue
        name = event.get(p.side + '_team') if t.market == 'spread' else p.side.title()
        prices.extend(archive._decimal(row.get('price'))
                      for book in event.get('bookmakers', []) if book.get('key') == p.book
                      for m in book.get('markets', []) if m.get('key') == t.market + 's'
                      for row in m.get('outcomes', []) if row.get('selection') == name
                      and archive._decimal(row.get('point')) == p.line)
    if len(prices) != 1 or not prices[0] or prices[0] <= 1:
        return None, None
    return float(prices[0]), {'win': float(prices[0] - 1), 'loss': -1, 'push': 0}.get(t.verdict)


def _returns(samples):
    units = [s['simulated_units'] for s in samples if s['simulated_units'] is not None]
    return dict(settled=len(units), net=round(sum(units), 6) if units else None,
                roi=round(sum(units) / len(units), 8) if units else None)


def _sample(t, pair):
    g, slot, p = t.game, t.slot, t.prediction
    verdict = (t.verdict or 'pending') if t.directed else None
    state = t.state
    price, units = _simulation(t)
    return dict(decimal_price=price, simulated_units=units, game_id=g.game_id, game_revision=g.revision, game_date=g.game_date, home_team=g.home_team,
                away_team=g.away_team, commence_time=g.commence_time, slot_id=slot.id if slot else None,
                prediction_id=p.id if p else None, run_id=slot.run_id if slot else t.run.id,
                locked_at=slot.locked_at if slot else p.locked_at, marked_at=t.marked_at,
                deadline=slot.deadline if slot else None, captured_at=slot.captured_at if slot else None,
                staged_at=slot.staged_at if slot else None, snapshot_hash=slot.snapshot_hash if slot else t.run.snapshot_hash,
                decision=t.decision or (p.decision if p else None), side=p.side if p else None,
                line=_number(p.line) if p else None, book=p.book if p else (slot.book if slot else None),
                confidence=p.confidence if p and p.confidence in ('高', '中', '低') else None,
                state=state, reason=t.reason or (p.detail.get('reason') if p else None), verdict=verdict, eligible=t.valid,
                result_revision=t.result.revision if t.result else None,
                home_score=t.result.home_score if t.result else None, away_score=t.result.away_score if t.result else None,
                coverage=_coverage(t), forecast=_forecast(t), stability=pair)


def _ratio(n, d):
    return dict(numerator=n, denominator=d, rate=n / d if d else None)


def _score(verdicts):
    counts = Counter(verdicts)
    w, l = counts['win'], counts['loss']
    return dict(wins=w, losses=l, pushes=counts['push'], pending=counts['pending'],
                hit_rate=w / (w + l) if w + l else None)


def _bucket(recommended, confidence):
    verdicts = [s['verdict'] for s in recommended if s['confidence'] == confidence]
    score = _score(verdicts)
    n, rate = score['wins'] + score['losses'], score['hit_rate']
    lower = upper = None
    if n:
        z = 1.959963984540054  # two-sided 95% Wilson score interval
        center = (rate + z*z/(2*n)) / (1 + z*z/n)
        half = z * sqrt(rate*(1-rate)/n + z*z/(4*n*n)) / (1 + z*z/n)
        lower, upper = max(0., center - half), min(1., center + half)
    return dict(confidence=confidence, count=len(verdicts), **score, lower=lower, upper=upper)


def _accuracy(samples):
    forecasts = [s['forecast'] for s in samples]
    winners = [f['winner_correct'] for f in forecasts if f.get('winner_correct') is not None]
    result = {'winner': _ratio(sum(winners), len(winners))}
    for key in ('home', 'away', 'total', 'margin', 'paired', 'market'):
        errors = [f['errors'][key] for f in forecasts if key in f.get('errors', {})]
        n = len(errors)
        result[key] = dict(count=n, mae=sum(map(abs, errors))/n if n else None, bias=sum(errors)/n if n else None)
    return result


def _summary(pairs):
    # A change of direction is observable even without a final. Compare outcomes
    # only when both distinct judgments really have a score on the latest result.
    paired = [p for p in pairs if p['reason'] != 'no_pair']
    scored = [p for p in paired if p['scored']]
    return dict(pairs=len(paired), directional_pairs=sum(p['directional'] for p in paired),
                scored_pairs=len(scored), reversals=sum(p['reversal'] for p in paired),
                to_pass=sum(p['to_pass'] for p in paired), line_changes=sum(p['line_changed'] for p in paired),
                followups=sum(p['followup'] for p in paired), source_changes=sum(bool(p['source_changes']) for p in paired),
                first=_score(p['first_verdict'] for p in scored), final=_score(p['final_verdict'] for p in scored),
                excluded=len(pairs)-len(scored), exclusions=dict(Counter(p['reason'] for p in pairs if p['reason'])))


def _group(group, samples):
    samples.sort(key=lambda s: (s['game_date'], s['game_id'], s['game_revision']), reverse=True)
    counts = dict.fromkeys(('expected', 'completed', 'disabled', 'pending', 'failed', 'missing', 'late', 'unrecognized',
                            'insufficient', 'pass', 'lean', 'recommend', 'excluded', 'superseded'), 0)
    for sample in samples:
        state = sample['state']
        counts['expected'] += state not in ('disabled', 'superseded')
        if sample['eligible']:
            counts['completed'] += 1
            counts[sample['decision']] += 1
        elif sample['reason'] == 'unrecognized':
            counts['unrecognized'] += 1
        else:
            counts[state] += 1
    coverage = {}
    for key in ('sampling', 'direction', 'recommendation'):
        flags = [s['coverage'][key] for s in samples]
        coverage[key] = _ratio(sum(f['numerator'] for f in flags), sum(f['denominator'] for f in flags))
    recs = [s for s in samples if s['coverage']['recommendation']['numerator']]
    leans = [s for s in samples if s['eligible'] and s['decision'] == 'lean']
    return dict(source=group.source, engine=group.engine, phase=group.phase, market=group.market,
                protocol=group.protocol, version=group.version, versions=group.versions,
                game_count=len({s['game_id'] for s in samples}), counts=counts, coverage=coverage,
                simulation=dict(recommend=_returns(recs), lean=_returns(leans)),
                recommendations=_score(s['verdict'] for s in recs), leans=_score(s['verdict'] for s in leans),
                calibration=[_bucket(recs, k) for k in ('高', '中', '低', None)], forecast=_accuracy(samples),
                stability=_summary([s['stability'] for s in samples]), samples=samples)


def _series_key(t):
    return (t.source, t.protocol, t.game.game_id, t.game.revision, t.market, t.engine, t.version if t.slot else None)


def report(query) -> dict:
    now = datetime.now(UTC)
    start = end = None
    if query.start or query.preset not in (None, 'all'):
        period = period_scope([], eastern_day(now), query)
        start, end = period.start, period.to
    with transaction() as session:
        if session.get_bind().dialect.name == 'postgresql':
            session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        tracks = _read(session, query, start, end)
        conflicts = select(AnalysisRun.request_id, AnalysisRun.ended_at).where(
            AnalysisRun.source == 'chat', AnalysisRun.versions['manual_review'].as_boolean().is_(True))
        recent = session.execute(conflicts.order_by(AnalysisRun.ended_at.desc()).limit(5))
        sources = dict(manual_reviews=session.scalar(select(func.count()).select_from(conflicts.subquery())),
                       recent_reviews=[dict(request_id=archive._public(key), at=at) for key, at in recent],
                       archive_enabled=get_settings().forecast_archive,
                       chat_runs=session.scalar(select(func.count()).select_from(AnalysisRun).filter_by(source='chat')),
                       daily_games=session.scalar(select(func.count(AnalysisSlot.game_id.distinct()))))
    histories = defaultdict(list)
    for t in tracks:
        histories[_series_key(t)].append(t)
    pairs = {key: _stability(rows) for key, rows in histories.items()}
    groups, versions, games = defaultdict(list), {}, set()
    for t in tracks:
        if (query.phase and t.phase != query.phase) or (query.protocol and t.protocol != query.protocol):
            continue
        versions[t.version] = t.versions
        if query.version and query.version != t.version:
            continue
        if query.decision and query.decision != (t.decision or ('unrecognized' if t.reason == 'unrecognized' else None)):
            continue
        games.add(t.game.game_id)
        groups[t.source, t.phase, t.engine, t.market, t.protocol, t.version].append(t)
    return dict(as_of=now, sources=sources, scope={'from': start, 'to': end, 'timezone': 'America/New_York'}, game_count=len(games),
                available_versions=[dict(version=k, versions=versions[k]) for k in sorted(versions)],
                groups=[_group(rows[0], [_sample(t, pairs[_series_key(t)]) for t in rows])
                        for _, rows in sorted(groups.items())])
