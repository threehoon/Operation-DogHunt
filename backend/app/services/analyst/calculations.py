"""Pure calculations shared by archived and frozen evidence reports.

All values are read-only projections.  Nothing in this module writes a
prediction, score, result or note back to the formal forecast tables.
"""
from __future__ import annotations

from statistics import median
from math import isfinite

DIRECTIONAL = {'spread': {'home', 'away'}, 'total': {'over', 'under'}}


def rnd(value, places=6):
    if value is None:
        return None
    return round(float(value), places)


def normalize_status(decision, side=None, line=None):
    status = (decision or 'unrecognized').lower()
    if status not in {'recommend', 'lean', 'pass', 'insufficient', 'unrecognized'}:
        return 'unrecognized'
    if status in {'recommend', 'lean'} and (side is None or line is None):
        return 'unrecognized'
    return status


def directional_line(market, side, line, *, home_line_style=False):
    """Return (selected-side signed line, home handicap/total line).

    Directional records already store the selected side’s signed handicap.
    """
    if side not in DIRECTIONAL.get(market, set()) or line is None:
        return None, None
    value = float(line)
    if market == 'total':
        return value, None
    if home_line_style:
        home_line = value
        selected = value if side == 'home' else -value
    else:
        selected = value
        home_line = value if side == 'home' else -value
    return rnd(selected), rnd(home_line)


def estimate_block(market, own_estimate, other_estimate, low=None, high=None,
                   *, derived_hint=False):
    """Build estimate centres and derived two-team split.

    own_estimate is the estimate for ``market`` (margin or total);
    other_estimate is the same engine's estimate for the other market when a
    row for it exists.  The two-team split is only labelled derived when both
    centres are present.  Missing values stay None, never zero.
    """
    own = None if own_estimate is None else float(own_estimate)
    other = None if other_estimate is None else float(other_estimate)
    est_m = own if market == 'spread' else other
    est_t = own if market == 'total' else other
    derived = est_m is not None and est_t is not None
    home = (est_t + est_m) / 2 if derived else None
    away = (est_t - est_m) / 2 if derived else None
    return {
        'margin': rnd(est_m),
        'total': rnd(est_t),
        'home_points': rnd(home),
        'away_points': rnd(away),
        'derived': bool(derived and derived_hint),
        'split_method': ('derived_from_margin_and_total' if derived and derived_hint else
                         'reported_by_source' if derived else 'not_available'),
        'possessions': None,
        'home_ppp': None,
        'away_ppp': None,
        'low': None if low is None else rnd(low),
        'high': None if high is None else rnd(high),
    }


def consensus_split(margin, total):
    if margin is None or total is None:
        return None, None
    return rnd((float(total) + float(margin)) / 2), rnd((float(total) - float(margin)) / 2)


def settle(market, side, line, home_score, away_score):
    """Settle one directional judgement using the existing forecast rules.

    ``line`` is the selected side's signed spread, or the total line.  A
    positive result is a win, zero a push and a negative result a loss.
    """
    if side not in DIRECTIONAL.get(market, set()) or line is None:
        return None
    if home_score is None or away_score is None:
        return None
    h, a, point = float(home_score), float(away_score), float(line)
    margin = h - a
    total = h + a
    if market == 'spread':
        value = margin + point if side == 'home' else -margin + point
    else:
        value = total - point if side == 'over' else point - total
    value = rnd(value)
    verdict = 'win' if value > 0 else 'loss' if value < 0 else 'push'
    return {'margin': value, 'verdict': verdict}


def error_block(estimate, home_score, away_score):
    if home_score is None or away_score is None:
        return None
    H, A = float(home_score), float(away_score)
    actual_m = H - A
    actual_t = H + A
    out = {
        'actual': {'home_points': rnd(H), 'away_points': rnd(A), 'margin': rnd(actual_m), 'total': rnd(actual_t)},
        'margin_error': None, 'total_error': None,
        'home_error': None, 'away_error': None,
        'split_derived': bool(estimate.get('derived')),
        'identity_ok': None,
    }
    if estimate.get('margin') is not None:
        out['margin_error'] = rnd(float(estimate['margin']) - actual_m)
    if estimate.get('total') is not None:
        out['total_error'] = rnd(float(estimate['total']) - actual_t)
    if estimate.get('derived') and estimate.get('home_points') is not None and estimate.get('away_points') is not None:
        he = float(estimate['home_points']) - H
        ae = float(estimate['away_points']) - A
        out['home_error'] = rnd(he)
        out['away_error'] = rnd(ae)
        out['identity_ok'] = (out['margin_error'] is not None and out['total_error'] is not None and
                              abs((out['margin_error'] - (he - ae))) < 1e-5 and
                              abs((out['total_error'] - (he + ae))) < 1e-5)
    return out


def market_summary(consensus_home, consensus_total, books, home_team=None):
    """Return consensus line and count of two-sided, same-line books."""
    homes, totals = [], []
    for book in books or []:
        home_line, total_line = book_pair_lines(book, home_team)
        if home_line is not None:
            homes.append(home_line)
        if total_line is not None:
            totals.append(total_line)
    return {
        'home_point': rnd(median(homes)) if homes else consensus_home,
        'total': rnd(median(totals)) if totals else consensus_total,
        'book_count': len(homes),
        'total_book_count': len(totals),
        'home_book_count': len(homes),
        'spread_book_count': len(homes),
        'books_with_spread': len(homes),
        'books_with_total': len(totals),
    }


def book_pair_lines(book_markets, home_team=None):
    """Extract valid same-line home handicap and total from one bookmaker."""
    home = total = None
    for market in book_markets or []:
        key = str(market.get('key', ''))
        outcomes = market.get('outcomes') or []
        if not isinstance(outcomes, list) or len(outcomes) != 2:
            continue
        try:
            names = [o.get('name') for o in outcomes]
            points = [float(o.get('point')) for o in outcomes]
        except (TypeError, ValueError, AttributeError):
            continue
        if key in ('spreads', 'spread'):
            # Spread sides are the two team names; their points must be opposites.
            if abs(points[0] + points[1]) < 1e-9:
                if home_team is not None:
                    match = [p for n, p in zip(names, points) if n == home_team]
                    home = match[0] if len(match) == 1 else None
                else:
                    home = max(points) if points[0] != points[1] else points[0]
        elif key in ('totals', 'total'):
            if points[0] == points[1] and points[0] > 0:
                total = points[0]
    return home, total


def quote_for(bookmakers, book_key, market, *, side, line, home, away, require_match=True):
    """Find exactly one quote for a bookmaker/line for the chosen side.

    For a no-direction judgement the caller uses ``side`` equal to the home
    team (spread) or Over (total), mirroring diagnostics.py.  Returns None if
    zero or more than one exact candidate exists.
    """
    side_name = side
    if side == 'home':
        side_name = home
    elif side == 'away':
        side_name = away
    elif side == 'over':
        side_name = 'Over'
    elif side == 'under':
        side_name = 'Under'
    if side_name is None:
        return None
    found = []
    for b in bookmakers or []:
        if not isinstance(b, dict) or b.get('key') != book_key:
            continue
        for m in b.get('markets') or []:
            if not isinstance(m, dict) or str(m.get('key')) not in (market, market + 's'):
                continue
            outcomes = m.get('outcomes')
            if not isinstance(outcomes, list) or len(outcomes) != 2:
                continue
            names = [o.get('name') for o in outcomes if isinstance(o, dict)]
            expected = {home, away} if market == 'spread' else {'Over', 'Under'}
            if set(names) != expected:
                continue
            try:
                pts = [float(o.get('point')) for o in outcomes]
            except (TypeError, ValueError):
                continue
            ok_line = (abs(pts[0] + pts[1]) < 1e-9 if market == 'spread' else pts[0] == pts[1] and pts[0] > 0)
            if not ok_line:
                continue
            if require_match:
                matching = [o for o in outcomes if o.get('name') == side_name and
                            (line is None or abs(float(o.get('point')) - float(line)) < 1e-9)]
                if len(matching) != 1:
                    continue
            found.append(m)
    return found[0] if len(found) == 1 else None


def quote_checks(quote, *, market, book, as_of, home, away, require_line=None, delta_lower_bound_only=False):
    """Validate two sides, same line, valid decimal prices, and freshness.

    Freshness rules mirror the fixed V2 control: quote may not be in the future
    and may be at most 900 seconds before the observation.  When the actual
    read time is unknown (ordinary chat archives), a lower bound older than 900
    seconds still proves staleness; otherwise timing remains unknown.
    """
    reasons = []
    checks = {
        'quote_found': quote is not None,
        'same_line': False,
        'prices_valid': False,
        'age_seconds': None,
        'quote_at': None,
        'timing_state': 'unknown',
        'state': 'missing',
    }
    if quote is None:
        reasons.append({'code': 'QUOTE_MISSING', 'category': '资料缺失',
                        'need': '补该平台同线双边报价', 'triggers': ['指定平台和玩法没有可配对的同线报价']})
        return checks, reasons
    checks['quote_found'] = True
    outcomes = quote.get('outcomes') or []
    checks['quote_at'] = quote.get('last_update') or quote.get('updated_at')
    try:
        if any(not isinstance(o, dict) or any(type(o.get(k)) not in (float, int) or not isfinite(o[k])
                                                for k in ('point', 'price')) for o in outcomes):
            raise ValueError('invalid quote')
        names = [o.get('name') for o in outcomes]
        expected = {home, away} if market == 'spread' else {'Over', 'Under'}
        points = [float(o.get('point')) for o in outcomes]
        prices = [float(o.get('price')) for o in outcomes]
        checks['same_line'] = (set(names) == expected and len(outcomes) == 2 and
            (abs(points[0] + points[1]) < 1e-9 if market == 'spread' else points[0] == points[1] and points[0] > 0))
        checks['prices_valid'] = all(isinstance(p, (int, float)) and p == p and p > 1.0 for p in prices)
        if require_line is not None:
            checks['line_matched'] = any(abs(p - float(require_line)) < 1e-9 for p in points)
        else:
            checks['line_matched'] = True
        checks['state'] = 'valid' if checks['same_line'] and checks['prices_valid'] and checks['line_matched'] else 'conflict'
    except (TypeError, ValueError):
        checks['same_line'] = False
        checks['prices_valid'] = False
        checks['line_matched'] = False
        checks['state'] = 'conflict'
    if checks['state'] == 'conflict':
        reasons.append({'code': 'QUOTE_CONFLICT', 'category': '口径冲突',
                        'need': '核对平台两侧是否同线、价格是否有效及玩法线是否匹配',
                        'triggers': ['所选平台报价两侧不同线、价格无效或与判断线不一致']})
    qt = checks['quote_at']
    if qt:
        try:
            from .evidence import parse_time
            q = parse_time(qt)
            t = parse_time(as_of)
            age = (t - q).total_seconds()
            checks['age_seconds'] = rnd(age, 3)
            if age < 0:
                checks['timing_state'] = 'conflict'
                reasons.append({'code': 'QUOTE_FUTURE', 'category': '时间或身份错误',
                                'need': '核对报价更新时间与观察时点', 'triggers': ['报价更新时间晚于观察时点']})
                checks['state'] = 'conflict'
            elif age > 900:
                checks['timing_state'] = 'stale'
                reasons.append({'code': 'QUOTE_STALE', 'category': '过期或时点不明',
                                'need': '核对报价更新时间与观察时点', 'triggers': ['报价距观察时点超过 900 秒']})
                checks['state'] = 'stale' if checks['state'] != 'conflict' else 'conflict'
            elif delta_lower_bound_only:
                # The actual read may be later than the snapshot lower bound;
                # this observation alone cannot certify freshness.
                checks['timing_state'] = 'unknown'
                checks['state'] = 'valid' if checks['state'] == 'valid' else checks['state']
            else:
                checks['timing_state'] = 'valid'
        except (TypeError, ValueError):
            checks['timing_state'] = 'unknown'
    elif delta_lower_bound_only:
        checks['timing_state'] = 'unknown'
    else:
        checks['timing_state'] = 'unknown'
        reasons.append({'code': 'QUOTE_TIME_UNKNOWN', 'category': '过期或时点不明',
                        'need': '补可核实的报价更新时间', 'triggers': ['报价没有更新时间']})
        if checks['state'] == 'valid':
            checks['state'] = 'conflict'
    if checks['timing_state'] == 'unknown' and checks['state'] == 'valid':
        checks['state'] = 'missing'
        reasons.append({'code': 'QUOTE_TIME_UNKNOWN', 'category': '过期或时点不明',
                        'need': '核对报价与读取时刻', 'triggers': ['无法确认报价在有效期内']})
    if not checks.get('line_matched', True) and not any(r['code'] == 'QUOTE_CONFLICT' for r in reasons):
        reasons.append({'code': 'QUOTE_CONFLICT', 'category': '口径冲突',
                        'need': '核对玩法线是否与所选平台一致', 'triggers': ['报价线数与判断所用线不一致']})
        checks['state'] = 'conflict'
    return checks, reasons


def directional_scenarios(market, side, line, scenarios, estimate_value):
    """Return the full scenario table and the strongest counterexample.

    Counterexample ordering follows the approved plan: for a directional call,
    opposite/over-line scenarios first, sorted by how far they cross the
    original platform line (descending); below-line scenarios next, nearest to
    the line first; stable ties keep the original array order.  Without a
    chosen direction we only report sensitivity to the estimate centre.
    """
    items = []
    for index, raw in enumerate(scenarios or []):
        if not isinstance(raw, dict):
            continue
        label, val = raw.get('label'), raw.get('value')
        if not isinstance(label, str) or not isinstance(val, (int, float)) or isinstance(val, bool):
            continue
        entry = {'index': index, 'reference': f'{market}.scenarios[{index}]', 'label': label, 'value': rnd(val)}
        if side is not None and line is not None:
            if market == 'spread':
                chosen = (float(val) if side == 'home' else -float(val)) + float(line)
            else:
                chosen = float(val) - float(line) if side == 'over' else float(line) - float(val)
            chosen = rnd(chosen)
            entry['chosen_margin'] = chosen
            entry['distance_to_line'] = chosen
            entry['over_line_by'] = rnd(max(0.0, -chosen))
            entry['relation'] = 'beyond_line' if chosen < 0 else 'touch_line' if chosen == 0 else 'inside_line'
        elif estimate_value is not None:
            entry['deviation'] = rnd(float(val) - float(estimate_value))
        items.append(entry)
    if side is not None and line is not None:
        counter = None
        candidates = [x for x in items if x['chosen_margin'] <= 0]
        if candidates:
            counter = sorted(candidates, key=lambda x: (x['chosen_margin'], x['index']))[0]
            counter = {**counter, 'selection': 'strongest_adverse'}
        elif items:
            nearest = sorted(items, key=lambda x: (abs(x['chosen_margin']), x['index']))[0]
            counter = {**nearest, 'selection': 'nearest_to_line'}
        return items, counter
    if not items or estimate_value is None:
        return items, None
    sensitivities = sorted(items, key=lambda x: (-abs(x.get('deviation') or 0.0), x['index']))
    return items, {**sensitivities[0], 'selection': 'sensitivity', 'scenarios': [dict(x) for x in sensitivities]}


def comparison(tracks):
    """One engine and one event at the original clock. Never mix platform and consensus."""
    spread, total = (tracks.get(m, {}) for m in ('spread', 'total'))
    margin = spread.get('estimate', {}).get('margin')
    points = total.get('estimate', {}).get('total')
    hp = spread.get('market_quote', {}).get('consensus_home_point')
    market_margin = -hp if hp is not None else None
    market_total = total.get('market_quote', {}).get('consensus_total')

    def values(m, t):
        home, away = consensus_split(m, t)
        return dict(margin=m, total=t, home=home, away=away)

    estimate = values(margin, points)
    consensus = values(market_margin, market_total)
    gap = {k: rnd(v - consensus[k]) if v is not None and consensus[k] is not None else None
           for k, v in estimate.items()}
    largest = None
    if gap['home'] is not None and gap['away'] is not None:
        largest = ('tie' if abs(gap['home']) == abs(gap['away']) else
                   max(('home', 'away'), key=lambda k: abs(gap[k])))
    return dict(estimate=estimate, consensus=consensus, gap=gap, largest=largest,
                split_method='approximate', formal_team_score=False)


def finalize(group, market):
    """Compute after joining, filter before counting. Sign only the public projection."""
    from . import evidence as ev
    sections = group['markets']
    engines = sorted({k for s in sections for k in s['tracks']})
    group['comparisons'] = {engine: comparison({s['market']: s['tracks'][engine] for s in sections
                                               if engine in s['tracks']}) for engine in engines}
    group['format'] = 'analyst-v2'
    group['markets'] = [s for s in sections if not market or s['market'] == market]
    pairs = [(row, sections[0]['postgame']['result_state'] == 'final') for row in group['evidence']]
    outcomes = dict.fromkeys(('win', 'loss', 'push', 'pass', 'void', 'pending', 'no_quote', 'unknown'), 0)
    tracks = []
    for section in group['markets']:
        post = section['postgame']
        state = post['result_state']
        if state != 'final':
            section['postgame'] = dict(result_state=state, result_reason=post['result_reason'],
                                       evaluations={}, settled_count=0)
        else:
            post.update(observed_at=post['captured_at'], scope='full_game_ot', overtime='unknown')
            post['settled_count'] = sum(e['settled'] for e in post['evaluations'].values())
            post['evidence_categories'] = sorted({r['category'] for r in section['reasons']
                if r['code'] in ('scenario', 'quote_missing', 'missing_quote', 'stale_quote',
                                 'quote_stale', 'postgame', 'late_source', 'line_mismatch')})
        for engine, track in section['tracks'].items():
            tracks.append(track)
            if not track.get('counterexample') and track.get('primary_reason'):
                track['counterexample'] = dict(selection='gap', label=track['primary_reason']['trigger'],
                                                reference=track['primary_reason']['code'])
            track['data_sufficient'] = bool(track['estimate'].get('available') and
                                            track['market_quote']['checks']['state'] == 'valid'
                                            and not track['reasons'] and track.get('eligible', True))
            if track['status'] == 'pass':
                outcome = 'pass'
            elif not track['side']:
                outcome = 'unknown'
            elif state in ('withdrawn', 'superseded'):
                outcome = 'void'
            elif track['market_quote']['checks']['state'] != 'valid':
                outcome = 'no_quote'
            elif not track.get('eligible', True):
                outcome = 'void'
            elif state == 'final':
                outcome = post['evaluations'][engine]['line_result']
            else:
                outcome = 'pending' if state in ('pending', 'not_started') else 'unknown'
            checks = track['market_quote']['checks']
            family = section['market'] + '_quote'
            if group['source'] != 'control_r4':
                family = engine + '_' + family
            pairs.append((dict(source=family, state=checks['state'], on_time=checks.get('timing_state') == 'valid',
                               reasons=[] if checks['state'] == 'valid' else [checks['state']]),
                          outcome in ('win', 'loss', 'push')))
            outcomes[outcome] += 1
    group['readiness'] = ev.readiness(pairs)
    n = outcomes['win'] + outcomes['loss']
    group['counts'] = dict(tracks=len(tracks), directional_settled=n + outcomes['push'],
                           non_directional=sum(not t['side'] for t in tracks),
                           missing_markets=[s['market'] for s in group['markets'] if not s['available']],
                           historical_excerpt_only=sum(bool(s.get('historical_v1_excerpt')) for s in group['markets']),
                           outcomes=outcomes, hit_denominator=n, hit_rate=rnd(outcomes['win'] / n) if n else None)
    return ev.with_digest(group)
