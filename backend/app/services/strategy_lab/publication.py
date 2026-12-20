"""Read-only P0-08 audit. A local sampler directory is a CLI argument, never an HTTP parameter."""
import argparse
from collections import Counter
from contextlib import closing
import sqlite3
from datetime import timedelta
from itertools import combinations
import json
from pathlib import Path
from statistics import fmean

from . import day, sampling, settle
from .capture import WINDOW, build_capture
from .sampling import BOOK, OFFSETS, instant
from .sandbox import read_history


class ReplayMismatch(ValueError):
    """A registered lock cannot be reproduced from its frozen inputs."""

    def __init__(self, day):
        super().__init__('locked prediction or snapshot does not replay')
        self.day = day


def _latest(directory, prefix):
    files = sorted(directory.glob(f'{prefix}-*.json'))
    if not files:
        raise ValueError(f'missing {prefix} evidence')
    return json.loads(files[-1].read_bytes())


def _time(raw):
    value = instant(raw)
    if value is None:
        raise ValueError('invalid time in sampler evidence')
    return value


def _index(plan, history):
    if settle.digest(plan['protocol']) != settle.digest(sampling.PROTOCOL) or not plan['games']:
        raise ValueError('unexpected sampling protocol')
    versions = {v['game_id']: v for v in history['versions'] if v['active']}
    if set(versions) != {g['game_id'] for g in plan['games']} or len(versions) != sum(
            v['active'] for v in history['versions']):
        raise ValueError('active schedule differs from sampling plan')
    targets = {}
    for row in plan['games']:
        version = versions[row['game_id']]
        game = version['game']
        if (any(game[k] != row[k] for k in ('game_id', 'home', 'away', 'date_et'))
                or instant(game['start_utc']) != instant(row['start_utc'])):
            raise ValueError('schedule identity mismatch')
        tip = _time(row['start_utc']) if row['start_utc'] else None
        expected = {str(m): tip - timedelta(minutes=m) for m in OFFSETS} if tip else {}
        if expected != {k: _time(t) for k, t in row['targets_utc'].items()}:
            raise ValueError('plan does not preserve four offsets')
        for offset, target in expected.items():
            targets[version['rev'], int(offset)] = target
    return versions, targets


def _attempts(directory, history):
    path = directory / 'odds-attempts.jsonl'
    targets = {_time(s['target']) for s in history['slots']}
    attempts = {}
    for line in path.read_text(encoding='utf-8').splitlines() if path.exists() else ():
        item = json.loads(line)
        target, at = _time(item['target']), _time(item['at'])
        if target not in targets or target in attempts or not target - WINDOW <= at <= target:
            raise ValueError('duplicate or out-of-window attempt')
        attempts[target] = at
    return attempts


def _audit_locks(directory, history, versions, targets, attempts):
    active = {v['rev']: v for v in versions.values()}
    raw, schedules = {}, {}
    for prefix in ('schedule', 'odds'):
        for path in directory.glob(f'{prefix}-*.json'):
            record = json.loads(path.read_bytes())
            raw[settle.digest(record)] = record
            if prefix == 'schedule':
                schedules[path.name] = record
    # A plan and its digest alone cannot prove a full day: match the last supplier manifest too.
    if not schedules:
        raise ValueError('missing schedule revision')
    date = next(iter(versions.values()))['game']['date_et']
    latest = sampling.plan(date, schedules[max(schedules)], None)
    if latest['coverage']['status'] != 'covered_local_schedule' or {
            (g['game_id'], g['home'], g['away']) for g in latest['games']} != {
            (v['game_id'], v['game']['home'], v['game']['away']) for v in versions.values()}:
        raise ValueError('incomplete or mismatched schedule manifest')
    for row in latest['games']:
        # Once a game starts the supplier can replace its tip with a live status.
        # A newly published time, however, must not leave a stale version active.
        if row['start_utc'] and _time(row['start_utc']) != instant(versions[row['game_id']]['game']['start_utc']):
            raise ValueError('latest schedule revision not registered')
    for v in versions.values():
        source = schedules.get(v['source'])
        if not source or _time(source['capture_completed_at']) != _time(v['known']) or _time(v['known']) > _time(v['seen']):
            raise ValueError('missing or mistimed schedule revision')
        game = v['game']
        matches = [r for r in source['games'] if r['id'] == v['game_id']]
        if len(matches) != 1 or (matches[0]['date'], matches[0]['home'], matches[0]['away'],
                                 instant(matches[0]['status'])) != (
                game['date_et'], game['home'], game['away'], instant(game['start_utc'])):
            raise ValueError('registered game differs from original schedule')
    # A reschedule creates no replacement for an offset whose deadline has passed.
    # Other absent slots are evidence loss, not an ordinary missed capture.
    present = {(s['rev'], s['offset']) for s in history['slots']}
    for (rev, offset), deadline in targets.items():
        if (rev, offset) not in present:
            revised = any(v['game_id'] == active[rev]['game_id'] and v['rev'] < rev for v in history['versions'])
            if not revised or _time(active[rev]['seen']) <= deadline:
                raise ValueError('missing registered sampling slot')
    locks = []
    for slot in history['slots']:
        rev, offset = slot['rev'], slot['offset']
        if rev not in active:
            continue
        target = targets.get((rev, offset))
        if target != _time(slot['target']):
            raise ValueError('unplanned or shifted slot')
        if slot['state'] != 'locked':
            continue
        version, locked = active[rev], _time(slot['recorded'])
        capture = slot['data']
        evidence = capture['evidence']
        sources = evidence['sources']
        inputs = dict(evidence['inputs'])
        for name in ('odds', 'schedule'):
            snapshot = raw.get(sources[name]['sha256'])
            if not snapshot:
                raise ValueError('missing original snapshot')
            inputs[name] = snapshot
        # One board can serve several overlapping windows, but it must have one prior reservation.
        requested = _time(inputs['odds']['requested_at'])
        completed = _time(inputs['odds']['capture_completed_at'])
        if not any(at <= requested <= completed <= end for end, at in attempts.items()):
            raise ValueError('no matching odds attempt')
        observed = completed + timedelta(seconds=sources['odds']['age_seconds'])
        if not (_time(evidence['as_of']) == observed and _time(version['seen']) <= observed <= locked <= target
                and target - WINDOW <= observed
                and locked < _time(evidence['odds_start_utc'])):
            raise ValueError('invalid lock window')
        # Optional team data was stored as filtered replay inputs, not full original responses.
        per_market = evidence.get('format') == 'sandbox-capture/2'
        if per_market:
            inputs['odds_history'] = []
            for key in evidence['history']['boards']:
                old = raw.get(key)
                if not old or not any(begin <= _time(old['requested_at']) <= _time(old['capture_completed_at']) <= end
                                      for end, begin in attempts.items()):
                    raise ValueError('unverified historical board')
                inputs['odds_history'].append(old)
        replay = build_capture(version['game'], observed, inputs, per_market=per_market)
        if (replay['state'] != 'locked' or capture['state'] != 'locked'
                or replay['prediction'] != capture['prediction']
                or any(v != evidence.get(k) for k, v in replay['evidence'].items() if k != 'sources')
                or any(replay['evidence']['sources'][k] != sources[k] for k in ('schedule', 'odds'))):
            raise ReplayMismatch(version['game']['date_et'])
        locks.append(dict(game_id=version['game_id'], rev=rev, offset=offset, recorded=slot['recorded'],
                          event_id=evidence['event_id'], snapshot_sha256=settle.digest(capture),
                          sources={k: v.get('sha256') for k, v in sources.items() if not v['reason']},
                          unavailable={k: v['reason'] for k, v in sources.items() if v['reason']}))
    return locks


def _pairs(rows):
    """Compare only common scored fixtures; include the actual IDs behind each denominator."""
    pairs = []
    for market in settle.MARKETS:
        errors = {(r['offset'], r['game_id']): r['estimate_error'] for r in rows
                  if r['market'] == market and r['estimate_error'] is not None}
        for early, late in combinations(OFFSETS, 2):
            games = sorted(g for m, g in errors if m == early and (late, g) in errors)
            pairs.append(dict(market=market, early=early, late=late, games=games, count=len(games),
                              early_mae=fmean(errors[early, g] for g in games) if games else None,
                              late_mae=fmean(errors[late, g] for g in games) if games else None))
    return pairs


def _decisions(history, view):
    """One row per game/market/offset. A price comparison is not a recommendation."""
    active = {v['rev'] for v in history['versions'] if v['active']}
    quotes = {(s['rev'], s['offset']): s['data']['evidence']['quotes'][BOOK]
              for s in history['slots'] if s['state'] == 'locked' and s['rev'] in active}
    rows = []
    for market, key in (('total', 'totals'), ('spread', 'spreads')):
        for offset in OFFSETS:
            entries = [(g['game_id'], e) for g in view['comparison'] if g['market'] == market
                       for e in g['entries'] if e['active'] and e['offset'] == offset]
            eligible, missing, directed, insufficient = [], [], [], []
            outcomes = Counter()
            for game, entry in entries:
                quote = quotes[entry['rev'], offset][key]
                if quote['reason']:
                    missing.append(game)
                elif entry['status'] == 'insufficient':
                    insufficient.append(game)
                elif entry['status'] in ('pass', 'lean'):
                    eligible.append(game)
                    if entry['status'] == 'lean':
                        if not any(o['name'] == entry['side'] and o['point'] == entry['point']
                                   for o in quote['outcomes']):
                            raise ValueError('decision not in fixed book quote')
                        directed.append(game)
                        if entry['settled']:
                            outcomes[entry['settled']['result']] += 1
            wins, losses = outcomes['win'], outcomes['loss']
            rows.append(dict(market=market, offset=offset, locked=len(entries), missing_quote=missing,
                             eligible_games=eligible, directed_games=directed, insufficient_games=insufficient,
                             decision_coverage=len(directed)/len(eligible) if eligible else None,
                             wins=wins, losses=losses, pushes=outcomes['push'],
                             hit_rate=wins/(wins+losses) if wins+losses else None))
    return rows


def _check_ledger(directory, result):
    path = directory / 'strategy-lab-settlement.sqlite3'
    if not path.is_file() or path.is_symlink():
        raise ValueError('missing settlement ledger')
    with closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True)) as db:
        active = db.execute('''SELECT game_id, rev, offset, market, status, result, reason, score,
                              score_revision, prediction_sha256, observed_at FROM settlements
                              WHERE active=1 ORDER BY game_id, rev, offset DESC, market''').fetchall()
    expected = [(r['game_id'], r['rev'], r['offset'], r['market'], r['status_effective'], r['result'],
                 r['reason'], settle.canonical(r['score']), r['score_revision'], r['prediction_sha256'],
                 r['score_observed_at']) for r in result['rows']]
    if active != expected:
        raise ValueError('settlement ledger differs from current scores or locks')


def audit(directory: Path, *, require_final=False):
    plan = _latest(directory, 'plan')
    history = read_history(directory)
    versions, targets = _index(plan, history)
    attempts = _attempts(directory, history)
    locks = _audit_locks(directory, history, versions, targets, attempts)
    date = plan['date_et']
    report = _latest(directory, 'day-report') if any(directory.glob('day-report-*.json')) else None
    result = None
    unfinished = list(versions)
    if report:
        scores = {int(k): v for k, v in _latest(directory, 'scores').items()}
        if scores.keys() - versions.keys():
            raise ValueError('unplanned score')
        saved = report['settlement']
        result = settle.evaluate(history, scores, saved['generated_at'])
        for key, row in result['scoreboard'].items():
            observed = _time(row['observed_at'])
            if observed > _time(saved['generated_at']) or (row['status'] == 'final' and
                    observed <= _time(versions[key]['game']['start_utc'])):
                raise ValueError('invalid score time')
        _check_ledger(directory, result)
        if saved['samples'] != result['summary']['samples'] or settle.digest(result) != settle.digest({k: saved[k] for k in result}):
            raise ValueError('settlement does not match scores or locks')
        unfinished = [k for k in versions if scores.get(k, {}).get('status') not in ('final', *settle.VOID)]
    view = day.report(date, plan, history, result)
    view.update(offsets=day.offsets_summary(view), schedule_coverage=plan['coverage'])
    if report and (sorted(report['unfinished']) != sorted(unfinished) or any(
            report.get(k) != value for k, value in view.items())):
        raise ValueError('day report differs from original plan or locks')
    coverage = view['coverage']
    scope = plan['coverage']
    verified_slate = (scope['status'] == 'covered_local_schedule' and not scope['reasons']
                      and scope['schedule_games'] == scope['listed_games'] == len(versions))
    final = bool(verified_slate and attempts and report and coverage['locked'] and coverage['scored']
                 and not unfinished and not coverage['pending']
                 and not coverage['awaiting_settlement'] and not coverage['unplanned'])
    if require_final and not final:
        raise ValueError('incomplete sampling day or missing odds journal')
    gaps = Counter(s['reason'] or s['state'] for game in view['games'] for s in game['slots']
                   if s['active'] and s['state'] != 'locked')
    gaps.update(unregistered=coverage['unregistered'], untimed_games=coverage['untimed_games'])
    evidence = dict(task='P0-08', date_et=date, book=BOOK, offsets_minutes=OFFSETS,
                    schedule_coverage=scope, protocol=plan['protocol'],
                    scores=result['scoreboard'] if result else {},
                    batch_id=settle.digest([plan, history, report, sorted((str(t), str(a)) for t, a in attempts.items())]),
                    final=final, unfinished=unfinished, attempts=len(attempts), reserved_credits=2 * len(attempts),
                    sampling_coverage=coverage['locked']/coverage['expected'] if coverage['expected'] else None,
                    gaps=dict(+gaps), locks=locks, decisions=_decisions(history, view),
                    paired=_pairs(result['rows'] if result else []), **{
                        k: view[k] for k in ('coverage', 'offsets', 'games', 'comparison')})
    return evidence, history, result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live-dir', required=True, type=Path)
    parser.add_argument('--require-final', action='store_true')
    args = parser.parse_args()
    print(json.dumps(audit(args.live_dir, require_final=args.require_final)[0], ensure_ascii=False, allow_nan=False))
