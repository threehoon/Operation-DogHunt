"""Run P1 totals or P2 spreads on frozen inputs. No external calls or production write path."""

import argparse
import json
from datetime import datetime, timedelta, timezone
from math import sqrt
from pathlib import Path
from random import Random
from statistics import fmean, quantiles

from . import batch, diagnostics, v3
from .ablation import shadow
from .report import verdict
from .sampling import BOOK, ET, instant
from .publication import audit

PROTOCOL = '2026-12-13-v3-1'
PHASES = {'train': ('2026-12-14', '2027-01-17'), 'validate': ('2027-01-18', '2027-02-07'),
          'holdout': ('2027-02-08', '2027-03-07')}
MIN_GAMES = {'train': 120, 'validate': 80, 'holdout': 120}
MIN_DAYS = {'train': 12, 'validate': 10, 'holdout': 12}
MIN_COVERAGE = 0.8
MIN_MAIN_GAIN = {'total': 1.0, 'spread': 0.5}
CANDIDATES = {'A': (), **{f'B_{factor}': (factor,) for factor in v3.STYLE},
              'C': ('rotation',), 'D_rest': ('rest', 'back_to_back'),
              'D_neutral': ('neutral', 'neutral_home'), 'D_cup': ('cup',),
              'ABCD': ('shooting', 'rotation', 'rest', 'back_to_back', 'neutral', 'neutral_home', 'cup')}
RIDGE = 20.0
BASELINES = ('A', 'V2', 'market')


def archive_rows(path, extras):
    report = diagnostics.inspect(path)
    envelope = json.loads(path.read_bytes())
    if envelope['batch_id'] != report['batch_id'] or batch.digest(envelope['batch']) != report['batch_id']:
        raise ValueError('control batch changed during read')
    inputs = envelope['batch']['inputs']
    forecasts = {g['event_id']: g for g in inputs['games']}
    grouped = {}
    for row in report['rows']:
        event = row['event_id']
        grouped.setdefault(event, {})[row['market']] = row
    for event, markets in grouped.items():
        entry = markets['total']
        game = forecasts[event]
        tip, as_of = instant(game['before']['commence_time']), instant(game['as_of'])
        sources = {k: m['blob'] for k, m in sorted(game['sources'].items())}
        values = {k: inputs['blobs'][ref] for k, ref in sources.items() if k != 'odds'}
        context = v3.features(values, entry['home'], entry['away'], as_of, tip, sources, extras.get(event))
        yield dict(game_id=event, mode='diagnostic', cohort='diagnostic', day=tip.astimezone(ET).date().isoformat(),
                   home=entry['home'], away=entry['away'], as_of=game['as_of'], tip=game['before']['commence_time'],
                   score=entry['label']['score'], score_ref=entry['label'].get('source'), batch_id=report['batch_id'],
                   markets={k: _archive_market(row) for k, row in markets.items()}, **context)


def _archive_market(row):
    estimate = (row['choice'] or {}).get('estimate')
    threshold = row['consensus']
    if threshold is not None and row['market'] == 'spread':
        threshold = -threshold
    _, issue = shadow(row)
    gates = sorted(row['gates'])
    return dict(V2=estimate, market=threshold, reasons=gates, status=(row['choice'] or {}).get('status'),
                quote=dict(row['quote'], book=row['book']) if issue in (None, 'on_line', 'no_estimate') and row['quote'] else None)


def live_rows(directory, extras):
    evidence, history, settlement = audit(directory, require_final=True)
    day = evidence['date_et']
    scores = {str(k): v for k, v in settlement['scoreboard'].items()}
    slots = {(row['rev'], row['offset']): row for row in history['slots']}
    for entry in history['versions']:
        if not entry['active'] or entry['game']['date_et'] != day:
            continue
        game = entry['game']
        game_id, home, away = str(game['game_id']), game['home'], game['away']
        slot = slots.get((entry['rev'], 60), {})
        score = scores.get(game_id, {})
        score_time = instant(score.get('observed_at'))
        tip, locked = instant(game.get('start_utc')), instant(slot.get('recorded'))
        # No partial/non-terminal data enters the comparison as a final score.
        actual = score.get('score') if score.get('status') == 'final' and tip and score_time and score_time > tip else None
        cohort = next((key for key, (start, end) in PHASES.items() if start <= day <= end), 'out_of_scope')
        common = dict(game_id=game_id, mode='prospective', cohort=cohort, day=day, home=home, away=away,
                      as_of=slot.get('recorded'), tip=game.get('start_utc'), score=actual,
                      score_ref=score_time.isoformat() if score_time else None, batch_id=evidence['batch_id'])
        capture = slot.get('data') or {}
        captured = capture.get('evidence', {})
        target = instant(slot.get('target'))
        if (slot.get('state') != 'locked' or not (tip and target and locked)
                or target != tip - timedelta(minutes=60) or not target - timedelta(minutes=5) <= locked <= target
                or captured.get('book') != BOOK):
            # A missed slot's recorded time is not a prediction timestamp.
            yield dict(common, as_of=None, base=None, factors={}, missing={'A': 'no_valid_primary_lock'},
                       markets={}, groups={}, sources={})
            continue
        sources = {k: v.get('sha256') for k, v in captured['sources'].items() if not v.get('reason')}
        # The sampler may spend time calculating before committing the lock. Do not give
        # supplemental features an information advantage over the original snapshot.
        observed = instant(captured['as_of'])
        common.update(as_of=captured['as_of'], locked_at=slot['recorded'])
        context = v3.features(captured['inputs'], home, away, observed, tip, sources, extras.get(game_id))
        markets = {}
        for market, raw_key, consensus in (('total', 'totals', 'consensus_total'),
                                            ('spread', 'spreads', 'consensus_home_point')):
            card = capture['prediction'].get(market) or {}
            line = capture['prediction'].get(consensus)
            quote = captured['quotes'][BOOK][raw_key]
            markets[market] = dict(V2=card.get('estimate'), market=-line if market == 'spread' and line is not None else line,
                                   reasons=[card['confidence_reason']] if card.get('confidence_reason') else [],
                                   status=card.get('status'), quote_at=quote.get('updated_at'),
                                   board_at=captured['sources']['odds'].get('capture_completed_at'),
                                   quote=dict(book=BOOK, outcomes=quote['outcomes']) if not quote['reason'] else None)
        yield dict(common, markets=markets, **context)


def _phase_dates(rows):
    return len({r['day'] for r in rows})


def _vec(row, columns, market, team=None):
    features = row['factors']
    if any(col not in features for col in columns):
        return None
    if market == 'total':
        return (1.0, float(team == 0), *(features[key][team] for key in columns))
    return (1.0, *(features[key][0] - features[key][1] for key in columns))


def _independent(row, market):
    base = row['base']
    if base is None:
        return None
    h, a = base['home_points'], base['away_points']
    return h + a if market == 'total' else h - a


def _actual(row, market):
    score = row['score']
    if score is None:
        return None
    home, away = score
    return home + away if market == 'total' else home - away


def _linear_system(xtx, xty):
    for k in range(len(xty)):
        pivot = xtx[k][k]
        xtx[k] = [value / pivot for value in xtx[k]]
        xty[k] /= pivot
        for i in range(len(xty)):
            if i == k:
                continue
            coefficient = xtx[i][k]
            xtx[i] = [a - coefficient * b for a, b in zip(xtx[i], xtx[k])]
            xty[i] -= coefficient * xty[k]
    return xty


def fit(rows, columns, market):
    """Train a small ridge residual model using the training phase only."""
    if any(r['cohort'] != 'train' or r['mode'] != 'prospective' for r in rows):
        raise ValueError('only pre-registered prospective training rows can be fitted')
    eligible = [r for r in rows if r['base'] and r['score'] is not None and _vec(r, columns, market, 0) is not None]
    if len(eligible) < MIN_GAMES['train'] or _phase_dates(eligible) < MIN_DAYS['train']:
        return None
    samples = []
    for r in eligible:
        if market == 'total':
            for i, side in enumerate(('home_points', 'away_points')):
                samples.append((_vec(r, columns, market, i), r['score'][i] - r['base'][side]))
        else:
            samples.append((_vec(r, columns, market), _actual(r, market) - _independent(r, market)))
    features = tuple(zip(*(x for x, _ in samples)))
    means = [fmean(col) for col in features]
    scales = [sqrt(fmean((x - center) ** 2 for x in col)) or 1 for col, center in zip(features, means)]
    centers = [0.0, *means[1:]]
    vectors = [tuple((v - mean) / scale for v, mean, scale in zip(x, centers, scales)) for x, _ in samples]
    columns_std = list(zip(*vectors))
    n = len(columns_std)
    xtx = [[sum(a * b for a, b in zip(columns_std[i], columns_std[j])) + (RIDGE if i == j else 0)
            for j in range(n)] for i in range(n)]
    xty = [sum(x * target for x, (_, target) in zip(col, samples)) for col in columns_std]
    return dict(weights=_linear_system(xtx, xty), centers=centers, scales=scales, training_games=len(eligible),
                training_days=_phase_dates(eligible), columns=list(columns))


def predict(row, market, model=None):
    base = _independent(row, market)
    if base is None or model is None:
        return base
    vectors = [_vec(row, model['columns'], market, i) for i in (0, 1)] if market == 'total' else [
        _vec(row, model['columns'], market)]
    if any(x is None for x in vectors):
        return None
    return base + sum(sum(w * (x - c) / s for w, x, c, s in zip(model['weights'], vector, model['centers'],
                                                              model['scales'])) for vector in vectors)


def _shadow_quote(row, market, estimate):
    """No direction unless this fixed book has both quoted sides on the same line."""
    quote = row['markets'].get(market, {}).get('quote')
    if estimate is None or not quote or quote.get('book') != BOOK:
        return None
    good, bad = (row['home'], row['away']) if market == 'spread' else ('Over', 'Under')
    options = quote.get('outcomes', ())
    if len(options) != 2 or {o['name'] for o in options} != {good, bad}:
        return None
    picks = {o['name']: o for o in options}
    point, other = picks[good]['point'], picks[bad]['point']
    if point != (-other if market == 'spread' else other):
        return None
    if any(not v3.numeric(o.get('price'), 1.000001, 1_000_000) for o in options):
        return None
    threshold = -point if market == 'spread' else point
    side = good if estimate > threshold else bad if estimate < threshold else None
    selected = picks.get(side, {})
    result = verdict(market, row['home'], row['away'], side, selected['point'], row['score']) if side and row['score'] else None
    return dict(book=BOOK, threshold=threshold, side=side, point=selected.get('point'),
                price=selected.get('price'), result=result)


def _interval(deltas):
    """Paired 95% interval by resampling whole Eastern dates, preserving games within a date."""
    buckets = {}
    for day, value in deltas:
        buckets.setdefault(day, []).append(value)
    if len(buckets) < 3:
        return None
    groups = [(sum(values), len(values)) for _, values in sorted(buckets.items())]
    rng = Random(20261213)
    draws = []
    for _ in range(1000):
        sample = rng.choices(groups, k=len(groups))
        draws.append(sum(s for s, _ in sample) / sum(n for _, n in sample))
    draws.sort()
    return [draws[25], draws[974]]


def _comparison(rows, market, model, *, bootstrap=False, interval=None):
    details = []
    for row in rows:
        estimate = predict(row, market, model)
        primary = row['markets'].get(market, {})
        low, high = (estimate + interval[0], estimate + interval[1]) if estimate is not None and interval else (None, None)
        details.append(dict(game_id=row['game_id'], day=row['day'], actual=_actual(row, market), candidate=estimate,
                            A=_independent(row, market), V2=primary.get('V2'), market=primary.get('market'),
                            interval=[low, high] if low is not None else None,
                            quote=_shadow_quote(row, market, estimate), groups=row['groups']))
    common = [r for r in details if all(r[k] is not None for k in ('candidate', 'actual', *BASELINES))]
    results = {key: dict(mae=None, bias=None) for key in ('candidate', *BASELINES)}
    for key, output in results.items():
        if common:
            errors = [r[key] - r['actual'] for r in common]
            output.update(mae=fmean(abs(e) for e in errors), bias=fmean(errors))
    paired = [r for r in details if all(r[k] is not None for k in ('candidate', 'actual', 'A'))]
    candidate_gain = ([abs(r['A'] - r['actual']) - abs(r['candidate'] - r['actual']) for r in paired])
    gains = {}
    for key in BASELINES:
        deltas = [(r['day'], abs(r[key] - r['actual']) - abs(r['candidate'] - r['actual'])) for r in common]
        gains[key] = dict(points=fmean(e for _, e in deltas) if deltas else None,
                          interval=_interval(deltas) if bootstrap else None)
    outcomes = [r['quote']['result'] for r in details if r['quote']]
    intervals = [r for r in details if r['interval'] is not None and r['actual'] is not None]
    wins, losses, pushes = (outcomes.count(key) for key in ('win', 'loss', 'push'))
    return dict(all=len(details), missing={key: sum(r[key] is None for r in details)
                                          for key in ('actual', 'candidate', *BASELINES)},
                shared=len(common), shared_days=_phase_dates(common), metrics=results, gains=gains,
                against_A=dict(n=len(paired), improvement=fmean(candidate_gain) if paired else None),
                interval=dict(n=len(intervals), inside=sum(r['interval'][0] <= r['actual'] <= r['interval'][1]
                                                          for r in intervals)),
                shadow=dict(quoted=len(outcomes), directed=sum(bool(r['quote'] and r['quote']['side']) for r in details),
                            win=wins, loss=losses, push=pushes, hit_rate=wins/(wins+losses) if wins+losses else None),
                rows=details)


def _groups(rows, market, model):
    groups = {}
    for row in rows:
        for key, value in row['groups'].items():
            groups.setdefault(f'{key}={value}', []).append(row)
    return {key: {k: v for k, v in _comparison(group, market, model).items() if k != 'rows'}
            for key, group in sorted(groups.items())}


def _sufficient(comparison, phase):
    n = comparison['shared']
    return (n >= MIN_GAMES[phase] and comparison['shared_days'] >= MIN_DAYS[phase]
            and n >= MIN_COVERAGE * comparison['all'])


def _passes(comparison, market, holdout=False):
    gains = comparison['gains']
    if any(gains[k]['points'] is None or gains[k]['points'] < MIN_MAIN_GAIN[market] for k in ('V2', 'market')):
        return False
    return not holdout or all(gains[k]['interval'] and gains[k]['interval'][0] > 0 for k in ('V2', 'market'))


def run(rows, market, selection=None, *, now=None):
    if market not in ('total', 'spread'):
        raise ValueError('unsupported market')
    rows = sorted(rows, key=lambda r: (r['day'], r['game_id']))
    identities = {(r['day'], r['home'], r['away']) for r in rows}
    for r in rows:
        if r['mode'] == 'diagnostic' and r['cohort'] == 'diagnostic':
            continue
        expected = next((phase for phase, (start, end) in PHASES.items() if start <= r['day'] <= end), 'out_of_scope')
        if r['mode'] != 'prospective' or r['cohort'] != expected:
            raise ValueError('wrong cohort for pre-registered date or source')
    if len(identities) != len(rows) or len({(r['mode'], r['game_id']) for r in rows}) != len(rows):
        raise ValueError('duplicate game across assigned cohorts')
    groups = {phase: [r for r in rows if r['cohort'] == phase] for phase in (*PHASES, 'diagnostic')}
    validation, models, training = {}, {}, {}
    for name, features in CANDIDATES.items():
        common = [r for r in groups['train'] if r['base'] and r['score'] is not None
                  and all(r['markets'].get(market, {}).get(k) is not None for k in ('V2', 'market'))
                  and all(key in r['factors'] for key in features)]
        training[name] = dict(shared=len(common), shared_days=_phase_dates(common),
                              excluded=len(groups['train']) - len(common),
                              ready=len(common) >= MIN_GAMES['train'] and _phase_dates(common) >= MIN_DAYS['train'])
        model = fit(common, features, market) if features else None
        if model or name == 'A':
            models[name] = model
            validation[name] = _comparison(groups['validate'], market, model)
    eligible = [name for name, report in validation.items() if training[name]['ready'] and _sufficient(report, 'validate')
                and _passes(report, market) and (name == 'A' or report['gains']['A']['points'] > 0)]
    chosen = min(eligible, key=lambda k: (-min(validation[k]['gains'][ref]['points'] for ref in ('V2', 'market')), k),
                 default=None)
    errors = [r['actual'] - r['candidate'] for r in validation[chosen]['rows']
              if all(r[k] is not None for k in ('actual', 'candidate', *BASELINES))] if chosen else []
    cuts = quantiles(errors, n=10, method='inclusive') if errors else []
    clock = (now or datetime.now(timezone.utc)).astimezone(ET).date().isoformat()
    frozen = dict(protocol=PROTOCOL, version=v3.VERSION, market=market, candidate=chosen,
                  development_hash=batch.digest(groups['train'] + groups['validate']),
                  strategy_hash=batch.digest([Path(__file__).read_text(), Path(v3.__file__).read_text()]),
                  model=models.get(chosen), interval=[cuts[0], cuts[-1]] if cuts else None)
    if selection:
        recorded = instant(selection.get('locked_at'))
        if not recorded or recorded.astimezone(ET).date().isoformat() != PHASES['holdout'][0]:
            raise ValueError('selection must be frozen at the start of the holdout date, before any holdout observation')
        if not chosen or any(selection.get(k) != v for k, v in frozen.items()):
            raise ValueError('selection does not match frozen training, validation and strategy')
        if any(instant(r.get('score_ref')) and instant(r['score_ref']) >= recorded
               for r in groups['train'] + groups['validate']):
            raise ValueError('development score was unavailable at freeze time')
        if any(not instant(r['as_of']) or instant(r['as_of']) <= recorded for r in groups['holdout']
               if r['as_of'] or r['base']):
            raise ValueError('a holdout observation precedes the selection freeze')
    holdout = (_comparison(groups['holdout'], market, models[chosen], bootstrap=True, interval=frozen['interval'])
               if selection and clock > PHASES['holdout'][1] else None)
    status = ('do_not_adopt' if not chosen and training['A']['ready'] and _sufficient(validation['A'], 'validate')
              and clock > PHASES['validate'][1] else 'insufficient_evidence')
    if holdout and _sufficient(holdout, 'holdout'):
        status = 'candidate_for_manual_review' if _passes(holdout, market, holdout=True) else 'do_not_adopt'
    diagnostic = _comparison(groups['diagnostic'], market, None)
    coverage = {name: sum(all(f in r['factors'] for f in fields) and r['base'] is not None for r in groups['diagnostic'])
                for name, fields in CANDIDATES.items()}
    return dict(protocol=PROTOCOL, engine=v3.VERSION, market=market, status=status, candidate=chosen,
                phases=PHASES, cohort_counts={key: len(value) for key, value in groups.items()},
                training=training, models=models, coefficients_used=models.get(chosen), validation=validation, holdout=holdout,
                selection=selection, selection_to_freeze=frozen if chosen else None,
                diagnostic=diagnostic, diagnostic_feature_coverage=coverage,
                diagnostic_subgroups=_groups(groups['diagnostic'], market, None),
                subgroup_validation={name: _groups(groups['validate'], market, models[name])
                                     for name in models if name.startswith('D_')},
                retain='V2', rows=[r for r in rows if r['cohort'] != 'holdout' or holdout is not None])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--batch', type=Path, action='append', default=[])
    parser.add_argument('--live-dir', type=Path, action='append', default=[])
    parser.add_argument('--extras', type=Path, help='Local pregame evidence keyed by event/game ID')
    parser.add_argument('--selection', type=Path, help='Read the frozen validation decision')
    parser.add_argument('--freeze-selection', type=Path, help='Save the chosen candidate at the start of the holdout')
    parser.add_argument('--market', choices=('total', 'spread'), required=True)
    args = parser.parse_args()
    extras = json.loads(args.extras.read_text()) if args.extras else {}
    rows = [r for p in args.batch for r in archive_rows(p, extras)] + [r for p in args.live_dir for r in live_rows(p, extras)]
    selection = json.loads(args.selection.read_text()) if args.selection else None
    result = run(rows, args.market, selection)
    if args.freeze_selection:
        chosen = result['selection_to_freeze']
        now = datetime.now(timezone.utc)
        if not chosen or now.astimezone(ET).date().isoformat() != PHASES['holdout'][0]:
            parser.error('freeze only after validation, on the first holdout date before any locked holdout game')
        if any(r['cohort'] == 'holdout' for r in rows):
            parser.error('freeze before loading holdout games')
        with args.freeze_selection.open('x', encoding='utf-8') as out:
            json.dump(dict(chosen, locked_at=now.isoformat()), out, indent=2, allow_nan=False)
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()
