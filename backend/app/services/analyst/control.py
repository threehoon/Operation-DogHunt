"""Read-only reports for the frozen r3 strategy-lab control batch.

The only data source is the fixed local r3 envelope.  Nothing here reads live
data directories, writes predictions/scores, or presents V1 excerpts as V2.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

from app.services.wager_games import eastern_day, TEAM_CODE
from app.services.match_analysis.forecast import fit
from app.services.forecast.identity import compatible
from app.services.wagers import WagerError
from app.services.strategy_lab import batch, diagnostics

from . import calculations as calc
from . import evidence as ev
from .archive import _reason, evaluate_track, sort_reasons

CONTROL_PATH = Path(ev.PROJECT_ROOT) / ev.CONTROL_RELATIVE


def _control_path(path=None):
    return Path(path) if path is not None else CONTROL_PATH


def _load_verified(path):
    path = _control_path(path)
    try:
        if not ev._local(path).is_file():
            raise ValueError()
    except (OSError, ValueError):
        raise WagerError(503, 'control_not_found', '无法核验固定的 r3 效果统计文件。') from None
    try:
        raw = path.read_bytes()
        envelope = json.loads(raw, object_pairs_hook=ev._unique)
        if not isinstance(envelope, dict) or not isinstance(envelope.get('batch'), dict):
            raise ValueError('invalid envelope')
        if batch.digest(envelope['batch']) != ev.CONTROL_ID:
            raise WagerError(409, 'control_digest_mismatch', '固定 r3 批次摘要不一致，不能使用。')
        if envelope.get('batch_id') != ev.CONTROL_ID:
            raise WagerError(409, 'control_id_mismatch', '固定 r3 批次编号不一致，不能使用。')
        inspected = diagnostics.inspect(path)
        if inspected.get('batch_id') != ev.CONTROL_ID or raw != path.read_bytes():
            raise WagerError(409, 'control_replay_conflict', '固定 r3 的重放结果与批次编号不一致。')
        return envelope, inspected, raw
    except WagerError:
        raise
    except Exception as exc:
        raise WagerError(409, 'control_invalid', f'固定 r3 文件未通过核验（{type(exc).__name__}）。') from None


def event_exists(event_id, path=None):
    _, inspected, _ = _load_verified(path)
    return any(row['event_id'] == event_id for row in inspected['rows'])


def _map_side(market, raw, home, away):
    if raw in (None, '', 'Pass', 'pass', 'pass '):
        return None
    text = str(raw).strip()
    if market == 'spread':
        if text.lower() in ('home', 'away'):
            return text.lower()
        if text == home:
            return 'home'
        if text == away:
            return 'away'
        return None
    if text.lower() in ('over', 'under'):
        return text.lower()
    return None


def _normalized_choice_side(market, status, raw, home, away):
    if status not in ('lean', 'recommend'):
        return None
    return _map_side(market, raw, home, away)


def _gap_reasons(gates, market):
    result = []
    for code in (gates or {}):
        gate = gates[code]
        if not isinstance(gate, dict):
            continue
        triggers = gate.get('triggers') if isinstance(gate.get('triggers'), list) else []
        result.append(_reason(
            str(code).lower(), gate.get('category') or '证据不足', gate.get('need') or '核对通过门槛',
            str(triggers[0]) if triggers else '该门槛未通过', source='r3_gates', market=market))
    return result


def _quote_reason_objects(raw_reasons, market):
    out = []
    for item in raw_reasons or []:
        code = item.get('code', 'QUOTE_CONFLICT')
        triggers = item.get('triggers') if isinstance(item.get('triggers'), list) else []
        out.append(_reason(
            code.lower(), item.get('category') or '口径冲突', item.get('need') or '核对平台报价',
            str(triggers[0]) if triggers else '报价不可核验', source='r3_quote', market=market))
    return out


def _merge_reasons(base, extra):
    seen = {(r.get('code'), r.get('category'), r.get('trigger')) for r in base}
    merged = list(base)
    for r in extra:
        key = (r.get('code'), r.get('category'), r.get('trigger'))
        if key not in seen:
            merged.append(r)
            seen.add(key)
    return sort_reasons(merged)


def _raw_event_index(envelope):
    """Map event_id -> (raw odds event, raw odds blob metadata)."""
    result = {}
    inputs = envelope['batch']['inputs']
    blobs = inputs.get('blobs') or {}
    for game in inputs.get('games') or []:
        meta = (game.get('sources') or {}).get('odds') or {}
        blob = blobs.get(meta.get('blob') or '') or {}
        events = blob.get('raw_events') or []
        for raw in events:
            if isinstance(raw, dict) and raw.get('id') == game.get('event_id'):
                result[game['event_id']] = (raw, meta)
                break
    return result


def _history_summary(history, event_id, market, book, home, away, as_of):
    """First/last observed book line from the frozen snapshot history only."""
    entries = [h for h in history or [] if isinstance(h, dict)]
    lines = []
    for h in entries:
        stamp = h.get('available_by')
        if not stamp:
            continue
        try:
            if ev.parse_time(stamp) > ev.parse_time(as_of):
                continue
            node = ((h.get('lines') or {}).get(event_id) or {}).get(book)
        except (TypeError, ValueError, AttributeError):
            continue
        if not isinstance(node, (list, tuple)) or len(node) < 2:
            continue
        home_point, total_point = node[0], node[1]
        lines.append({'available_by': stamp, 'home_point': home_point, 'total': total_point,
                      'book': book})
    if not lines:
        return None, None
    lines.sort(key=lambda x: ev.parse_time(x['available_by']))
    first, last = lines[0], lines[-1]
    key = 'home_point' if market == 'spread' else 'total'
    if (ev.parse_time(first['available_by']) >= ev.parse_time(last['available_by'])
            or first[key] is None or last[key] is None):
        return first, None
    move = {'from': {'home_point': first['home_point'], 'total': first['total']},
            'to': {'home_point': last['home_point'], 'total': last['total']},
            'home_point_delta': (round(float(last['home_point']) - float(first['home_point']), 6)
                                 if last['home_point'] is not None and first['home_point'] is not None else None),
            'total_delta': (round(float(last['total']) - float(first['total']), 6)
                            if last['total'] is not None and first['total'] is not None else None)}
    return first, move


def _result_from_label(label, row, raw_event, now):
    """Return allowed postgame facts from the verified frozen label only."""
    base = {'state': 'not_started', 'home_score': None, 'away_score': None,
            'actual_margin': None, 'actual_total': None, 'source': None, 'source_id': None,
            'captured_at': None, 'revision': None, 'reason': 'before_commence'}
    try:
        tip = ev.parse_time(row.get('tip')) if row.get('tip') else None
    except (TypeError, ValueError):
        tip = None
    raw_tip = raw_event.get('commence_time') if isinstance(raw_event, dict) else None
    try:
        raw_tip_dt = ev.parse_time(raw_tip) if raw_tip else None
    except (TypeError, ValueError):
        raw_tip_dt = None
    if tip is None or raw_tip_dt is None or not compatible(tip, raw_tip_dt):
        if tip is not None and tip > now:
            return base
        if tip is None or raw_tip_dt is None:
            return {**base, 'state': 'conflict', 'reason': 'commence_time_conflict'}
        return {**base, 'state': 'conflict', 'reason': 'commence_time_conflict'}
    if now <= tip or now <= raw_tip_dt:
        return base
    history = label.get('history') if isinstance(label, dict) and isinstance(label.get('history'), list) else []
    final_entries = [h for h in history if isinstance(h, dict) and h.get('reason') == 'final' and h.get('score')]
    reason = label.get('reason') if isinstance(label, dict) else None
    if reason != 'final':
        if final_entries:
            return {**base, 'state': 'withdrawn', 'reason': f'latest_label_{reason or "not_final"}'}
        return {**base, 'state': 'pending', 'reason': f'latest_label_{reason or "not_final"}'}
    score = label.get('score') if isinstance(label, dict) else None
    if (not isinstance(score, (list, tuple)) or len(score) != 2 or
            not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in score) or
            score[0] == score[1]):
        return {**base, 'state': 'conflict', 'reason': 'invalid_final_score'}
    source = label.get('source') if isinstance(label.get('source'), dict) else {}
    captured = source.get('capture_completed_at')
    if not captured:
        return {**base, 'state': 'pending', 'reason': 'result_time_unknown'}
    try:
        captured_dt = ev.parse_time(captured)
    except (TypeError, ValueError):
        return {**base, 'state': 'conflict', 'reason': 'result_time_invalid'}
    if captured_dt <= max(tip, raw_tip_dt) or captured_dt > now:
        return {**base, 'state': 'conflict', 'reason': 'result_time_outside_window'}
    # Earlier entries bound the observed sequence; the final observation must
    # not predate any label observation that is still in the supplied history.
    if label.get('score') and source.get('sha256') and not isinstance(source.get('sha256'), str):
        return {**base, 'state': 'conflict', 'reason': 'result_source_invalid'}
    home, away = score
    return {
        'state': 'final', 'home_score': home, 'away_score': away,
        'actual_margin': home - away, 'actual_total': home + away,
        'source': 'season', 'source_id': str(source.get('game_id') or source.get('path') or ''),
        'captured_at': ev.time_text(captured), 'revision': source.get('sha256'),
        'reason': 'final',
    }


def _source_evidence_row(row, name, meta):
    meta = dict(meta) if isinstance(meta, dict) else meta
    return ev.source_evidence(
        name, meta, as_of=row.get('as_of'), cutoff=row.get('as_of'),
        source_version='r3-frozen', content_hash=(meta.get('source_hash') if isinstance(meta, dict) else None),
    )


def _v2_track(row, raw_event, all_choices):
    market = row['market']
    choice = row.get('choice')
    home, away = row.get('home'), row.get('away')
    as_of = row.get('as_of')
    book = row.get('book')
    if not isinstance(choice, dict):
        # Frozen V2 lacks a card for this market.  Keep the row visible as
        # insufficient with a missing-card reason; never promote it to pass.
        reasons = sort_reasons(_gap_reasons(row.get('gates'), market) + [_reason(
            'card_missing', '资料缺失', '保留可核对的 V2 冻结卡', '固定批次该玩法没有可核对的 V2 卡。',
            source='r3_frozen', market=market)])
        return {
            'engine': 'program', 'origin': 'r3_frozen_replay', 'track_kind': 'v2_frozen_card',
            'strategy_version': 'match_analysis_v2', 'protocol': 'r3-v2-frozen',
            'market': market, 'original_status': 'insufficient', 'status': 'insufficient',
            'side': None, 'line': None, 'home_line': None, 'total_line': None,
            'raw_side': None, 'raw_line': None, 'confidence': None, 'probability': None,
            'probability_available': False, 'book': book, 'estimate': {
                'available': False, 'has_any_estimate': False, 'margin': None, 'total': None,
                'home_points': None, 'away_points': None, 'derived': False,
                'split_method': 'not_available', 'possessions': None, 'home_ppp': None,
                'away_ppp': None, 'low': None, 'high': None,
            },
            'direction_verified': False, 'reasons': reasons,
            'primary_reason': reasons[0] if reasons else None, 'scenarios': [],
            'counterexample': None, 'basis': [], 'quote': None,
            'market_quote': {'book': book, 'line': None, 'home_point': None, 'total': None,
                             'consensus_home_point': row.get('consensus') if market == 'spread' else None,
                             'consensus_total': row.get('consensus') if market == 'total' else None,
                             'book_count': None, 'quote_at': None, 'first_seen': None, 'move': None,
                             'delta': None, 'delta_state': 'source_history_unavailable',
                             'checks': {'state': 'missing'}, 'consensus_available': False},
            'card': None, '_historical': {'before': row.get('before')},
        }
    status = calc.normalize_status(str(choice.get('status')), _normalized_choice_side(market, str(choice.get('status')), choice.get('side'), home, away), choice.get('point'))
    # Map V2 side names (full team/Over/Under) to normalized side.
    side = _normalized_choice_side(market, status, choice.get('side'), home, away)
    raw_point = choice.get('point')
    point = float(raw_point) if isinstance(raw_point, (int, float)) and not isinstance(raw_point, bool) else None
    if status in ('recommend', 'lean') and (side is None or point is None):
        status = 'unrecognized'
        side = None
    if status in ('recommend', 'lean'):
        selected_line, home_line = calc.directional_line(market, side, point, home_line_style=False)
    else:
        selected_line = None
        home_line = point if market == 'spread' else None
    total_line = point if market == 'total' else None
    if status not in ('recommend', 'lean'):
        selected_line = point if market == 'total' else None
    own_estimate = choice.get('estimate') if isinstance(choice.get('estimate'), (int, float)) and not isinstance(choice.get('estimate'), bool) else None
    other = all_choices.get('total' if market == 'spread' else 'spread')
    other_estimate = other.get('estimate') if isinstance(other, dict) and isinstance(other.get('estimate'), (int, float)) and not isinstance(other.get('estimate'), bool) else None
    expected = choice.get('expected')
    low = high = None
    if isinstance(expected, (list, tuple)) and len(expected) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in expected):
        low, high = sorted((float(expected[0]), float(expected[1])))
    estimate = calc.estimate_block(market, own_estimate, other_estimate, low, high, derived_hint=True)
    estimate['available'] = own_estimate is not None
    estimate['has_any_estimate'] = own_estimate is not None or other_estimate is not None
    estimate['expected_text'] = choice.get('expected_text')
    estimate['sample'] = choice.get('sample')
    estimate['distribution'] = choice.get('distribution')
    estimate['confidence_reason'] = choice.get('confidence_reason')
    estimate['range_kind'] = 'v2_expected_interval'
    book = book or choice.get('book')
    quote = row.get('quote')
    platform_line = point
    checks, raw_quote_reasons = calc.quote_checks(
        quote, market=market, book=book, as_of=as_of, home=home, away=away,
        require_line=platform_line, delta_lower_bound_only=False,
    )
    checks['delta'] = None
    checks['delta_state'] = 'source_history_unavailable'
    checks['book_match'] = quote is not None
    checks['timing_precision'] = 'exact_cutoff' if quote is not None else 'unknown'
    consensus = row.get('consensus')
    books = raw_event.get('bookmakers') if isinstance(raw_event, dict) else []
    raw_markets = []
    for b in books or []:
        if isinstance(b, dict):
            raw_markets.append(b.get('markets') or [])
    summary = calc.market_summary(consensus if market == 'spread' else None,
                                  consensus if market == 'total' else None, raw_markets, home)
    first_seen, move = _history_summary(row.get('history'), row.get('event_id'), market, book, home, away, as_of)
    if move:
        checks['delta'] = move['home_point_delta' if market == 'spread' else 'total_delta']
        checks['delta_state'] = 'observed'
    reasons = _merge_reasons(_gap_reasons(row.get('gates'), market), _quote_reason_objects(raw_quote_reasons, market))
    if status == 'insufficient':
        reasons = sort_reasons(reasons + [_reason(
            'insufficient', '证据不足', '核对 V2 未给出方向的具体原因', 'V2 冻结卡将该玩法标为资料不足。',
            source='r3_frozen', market=market)])
    if status == 'unrecognized' and not any(r['code'] == 'unrecognized' for r in reasons):
        reasons = sort_reasons(reasons + [_reason(
            'unrecognized', '口径冲突', '核对 V2 冻结卡的方向与点位', 'V2 冻结卡状态或侧别无法映射。',
            source='r3_frozen', market=market)])
    if own_estimate is None:
        reasons = sort_reasons(reasons + [_reason(
            'estimate_missing', '资料缺失', '核对 V2 冻结卡估分', 'V2 冻结卡没有可核对的估分。',
            source='r3_frozen', market=market)])
    scenarios, counterexample = calc.directional_scenarios(
        market, side if status in ('recommend', 'lean') else None,
        selected_line if status in ('recommend', 'lean') else None,
        choice.get('scenarios') or [], own_estimate,
    )
    directional = side is not None and status in ('recommend', 'lean')
    # V2 pass with any unresolved gate never becomes a direction.  The frozen
    # card's own status is authoritative; diagnostics gates explain it.
    normalized = {
        'engine': 'program', 'origin': 'r3_frozen_replay', 'track_kind': 'v2_frozen_card',
        'strategy_version': 'match_analysis_v2', 'protocol': 'r3-v2-frozen',
        'market': market,
        'original_status': str(choice.get('status')),
        'status': status, 'side': side, 'line': selected_line,
        'home_line': home_line, 'total_line': total_line,
        'raw_side': choice.get('side'), 'raw_line': point,
        'confidence': choice.get('confidence'),
        'probability': choice.get('probability') if isinstance(choice.get('probability'), (int, float)) else None,
        'probability_available': isinstance(choice.get('probability'), (int, float)) and not isinstance(choice.get('probability'), bool),
        'book': book, 'estimate': estimate,
        'direction_verified': bool(directional and checks.get('state') == 'valid' and not reasons),
        'reasons': reasons, 'primary_reason': reasons[0] if reasons else None,
        'scenarios': scenarios, 'counterexample': counterexample,
        'basis': choice.get('basis') or [], 'quote': quote,
        'market_quote': {
            'book': book, 'line': platform_line,
            'home_point': home_line,
            'total': total_line,
            'consensus_home_point': row.get('consensus') if market == 'spread' else None,
            'consensus_total': row.get('consensus') if market == 'total' else None,
            'book_count': summary.get('book_count') if market == 'spread' else summary.get('total_book_count'),
            'quote_at': checks.get('quote_at'), 'quote_available_by': row['sources']['odds'].get('available_by'), 'first_seen': first_seen, 'move': move,
            'delta': checks['delta'], 'delta_state': checks['delta_state'],
            'checks': checks, 'consensus_available': row.get('consensus') is not None,
            'quote_time_precision': 'exact_cutoff',
        },
        'card': {'version': 'match_analysis_v2', 'confidence_reason': choice.get('confidence_reason'),
                 'confidence': choice.get('confidence'), 'gates': row.get('gates') or {},
                 'checks': row.get('checks') or [], 'evidence': row.get('evidence') or [],
                 'factors': row.get('factors') or [], 'sample': choice.get('sample'),
                 'distribution': choice.get('distribution'), 'expected_text': choice.get('expected_text'),
                 'weak': choice.get('weak'), 'adjust': choice.get('adjust'), 'basis': choice.get('basis') or []},
        '_historical': {'before': row.get('before')},
    }
    return normalized


def _v1_excerpt(row):
    """Build the separately labeled V1 historical excerpt; never V2 status."""
    market = row['market']
    before = row.get('before') if isinstance(row.get('before'), dict) else None
    home, away = row.get('home'), row.get('away')
    if not before:
        reasons = [_reason('v1_excerpt_missing', '资料缺失', '保留可核对的 V1 历史摘录',
                           '固定 r3 该玩法没有 V1 原始摘录。', source='r3-v1-excerpt', market=market)]
        return {'market': market, 'availability': 'missing', 'original_status': 'insufficient',
                'status': 'insufficient', 'side': None, 'line': None, 'home_line': None,
                'total_line': None, 'raw_side': None, 'raw_line': None, 'book': row.get('book'),
                'confidence': None, 'expected': None, 'estimate': {
                    'available': False, 'margin': None, 'total': None, 'home_points': None,
                    'away_points': None, 'derived': False, 'low': None, 'high': None},
                'book_quote': None, 'market_quote': None, 'reasons': reasons,
                'primary_reason': reasons[0], 'note': 'V1 历史原始摘录缺失；未用 V2 结果补写。'}
    raw_side = before.get('side')
    side = _map_side(market, raw_side, home, away)
    point = before.get('point') if isinstance(before.get('point'), (int, float)) and not isinstance(before.get('point'), bool) else None
    is_pass = str(raw_side or '').strip().lower() in ('pass', '', 'none') or before.get('status') in ('pass', 'insufficient')
    # V1 cards in this frozen batch are original leans or explicit pass only.
    if is_pass:
        status = 'pass' if str(raw_side or '').strip().lower() == 'pass' else 'insufficient'
        side = None
        selected_line = None
        home_line = point if market == 'spread' else None
        total_line = point if market == 'total' else None
    elif side is not None and point is not None:
        status = 'lean'
        selected_line, home_line = calc.directional_line(market, side, point, home_line_style=False)
        total_line = point if market == 'total' else None
    else:
        status = 'unrecognized'
        side = None
        selected_line = None
        home_line = None
        total_line = point if market == 'total' else None
    expected = before.get('expected')
    low = high = None
    if isinstance(expected, (list, tuple)) and len(expected) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in expected):
        low, high = sorted((float(expected[0]), float(expected[1])))
    estimate = calc.estimate_block(market, None, None, low, high, derived_hint=False)
    estimate['available'] = False
    estimate['range_kind'] = 'v1_expected_interval_not_estimate'
    estimate['expected_text'] = before.get('expected')
    return dict(market=market, original_status=status, status=status, side=side, line=selected_line,
                home_line=home_line, total_line=total_line, raw_side=raw_side, raw_line=point,
                book=before.get('book'), confidence=before.get('confidence'), expected=expected,
                estimate=estimate, book_quote=None, market_quote=None, reasons=[], primary_reason=None,
                note='仅保留 V1 原始摘录，不补报价或推算成绩。')


def _v2_evaluation(track, result_info, all_tracks):
    # evaluate_track reads estimate['available'] and centres; pass split of the
    # same event/engine (program).
    split = {}
    if all_tracks.get('spread', {}).get('estimate', {}).get('available') and all_tracks.get('total', {}).get('estimate', {}).get('available'):
        est = all_tracks.get('spread', {}).get('estimate', {})
        if est.get('home_points') is not None and est.get('away_points') is not None:
            split = {'home': est['home_points'], 'away': est['away_points']}
    return evaluate_track(track, result_info, split)


def _group_from_inspected(envelope, inspected, raw_bytes, event_id, *, market=None, now=None):
    now = now or datetime.now(timezone.utc)
    rows = [r for r in inspected.get('rows', []) if r.get('event_id') == event_id]
    if not rows:
        raise WagerError(404, 'event_not_found', '固定 r3 效果统计文件中没有该事件。')
    rows = sorted(rows, key=lambda r: (r.get('market') != 'spread', r.get('market') != 'total'))
    # Two rows share event identity/as_of in the fixed batch; a mismatch is a conflict.
    identities = {(r.get('home'), r.get('away'), r.get('tip'), r.get('as_of')) for r in rows}
    first = rows[0]
    raw_by_event = _raw_event_index(envelope)
    raw_event, raw_odds_meta = raw_by_event.get(event_id, (None, None))
    if raw_event is None:
        raise WagerError(409, 'control_raw_missing', '固定 r3 文件缺少该事件的原始盘口数据。')
    blobs = envelope['batch']['inputs']['blobs']
    data = {name: blobs[meta['blob']] for name, meta in first['sources'].items()}
    event_tip = ev.parse_time(raw_event['commence_time'])
    day = eastern_day(event_tip)
    home, away = first['home'], first['away']
    matches = [g for g in data.get('schedule', {}).get('games', [])
               if (g.get('date'), g.get('home'), g.get('away')) == (day.isoformat(), home, away)]
    if len(matches) != 1 or not TEAM_CODE.get(home) or not TEAM_CODE.get(away):
        raise WagerError(409, 'identity_conflict', '冻结赛程不能唯一匹配比赛。')
    schedule = matches[0]
    try:
        schedule_tip = ev.parse_time(schedule.get('status'))
    except ValueError:
        raise WagerError(409, 'identity_conflict', '无法核验赛程原定时间。') from None
    identity_conflicts = []
    if len(identities) != 1 or len({r['market'] for r in rows}) != len(rows):
        identity_conflicts.append(_reason(
            'identity_conflict', '身份冲突', '两个玩法的比赛身份与截止时点必须一致',
            '固定 r3 同一事件的玩法行给出了不同的比赛身份或 as_of。', source='r3_control'))
    if (raw_event.get('home_team') != first.get('home') or raw_event.get('away_team') != first.get('away')):
        identity_conflicts.append(_reason(
            'identity_conflict', '身份冲突', '核对原始盘口与冻结卡的主客队',
            '原始 odds 事件与冻结卡主客队不一致。', source='r3_control'))
    tip_ok = None
    try:
        tip_ok = compatible(schedule_tip, event_tip) and ev.parse_time(first.get('tip')) == event_tip
    except (TypeError, ValueError):
        tip_ok = False
    if not tip_ok:
        identity_conflicts.append(_reason(
            'identity_conflict', '时间或身份错误', '核对冻结卡与原始盘口的开赛时刻',
            '冻结卡开赛时刻与原始 odds 事件不兼容。', source='r3_control'))
    # A future game must not have a score leaked even if a malformed label
    # claims final.  _result_from_label checks both clocks and now.
    if identity_conflicts:
        raise WagerError(409, 'identity_conflict', '冻结赛程与原卡身份冲突。')
    result_info = _result_from_label(first.get('label') or {}, first, raw_event, now)
    if result_info['state'] == 'final' and str(schedule['id']) != result_info['source_id']:
        raise WagerError(409, 'result_conflict', '终场来源无法对应冻结赛程。')
    source_rows = []
    for spec in ev.INVENTORY_SOURCES:
        name = spec['source']
        row = _source_evidence_row(first, name, first['sources'].get(name))
        values = data.get(name, {}).get(spec['measure'])
        row.update(sample_n=len(values) if values is not None else None, unit=spec['measure'])
        source_rows.append(row)
    evidence_time = ev.timing(source_rows, first['as_of'])
    evidence_time.update(basis='frozen_replay_cutoff',
                         note='r3 以原轮结束时刻作为重放截止。原程序具体读取时刻未知，来源上界仅证明最迟可得时间。')
    valid = {r['source'] for r in source_rows if r['state'] == 'valid'}
    context = _context(data, day, home, away, valid)
    all_choices = {r.get('market'): r.get('choice') for r in rows}
    # V2 frozen tracks (one per market) and V1 labeled excerpts.
    tracks = []
    for row in rows:
        if row['market'] in ('spread', 'total'):
            tracks.append(_v2_track(row, raw_event, all_choices))
    # Evaluate after group normalization so V2 split estimates are available.
    markets = []
    for m in ('spread', 'total'):
        row = next((r for r in rows if r.get('market') == m), None)
        track = next((t for t in tracks if t['market'] == m), None)
        if row is None or track is None:
            markets.append({'market': m, 'available': False, 'missing_track': 'program_and_model',
                            'judgment': None, 'estimate': None, 'tracks': {}, 'scenarios': [],
                            'counterexample': None, 'reasons': [_reason(
                                'no_record', '资料缺失', '保留该玩法冻结卡与来源',
                                '固定 r3 该事件没有此玩法行。', source='r3_control', market=m)],
                            'primary_reason': None, 'postgame': {
                                'result_state': result_info.get('state'), 'result_reason': result_info.get('reason'),
                                'evaluations': {}, 'settled_count': 0, 'home_score': None,
                                'away_score': None, 'actual_margin': None, 'actual_total': None,
                                'source': None, 'source_id': None, 'captured_at': None, 'result_revision': None},
                            'historical_v1_excerpt': None})
            continue
        # prepend identity reasons (if any) to reasons
        reasons = _merge_reasons(identity_conflicts + (track.get('reasons') or []), [])
        track['reasons'] = reasons
        track['primary_reason'] = reasons[0] if reasons else None
        excerpt = _v1_excerpt(row)
        if identity_conflicts:
            excerpt['reasons'] = _merge_reasons(identity_conflicts + excerpt.get('reasons', []), [])
            excerpt['primary_reason'] = excerpt['reasons'][0] if excerpt['reasons'] else None
        # V2 settlement: only directional V2 rows settled; V1 excerpt is shown
        # separately and its postgame review is never merged into V2 counts.
        v2_eval = _v2_evaluation(track, result_info, {t['market']: t for t in tracks})
        postgame = {
            'result_state': result_info.get('state'), 'result_reason': result_info.get('reason'),
            'home_score': result_info.get('home_score') if result_info.get('state') == 'final' else None,
            'away_score': result_info.get('away_score') if result_info.get('state') == 'final' else None,
            'actual_margin': result_info.get('actual_margin') if result_info.get('state') == 'final' else None,
            'actual_total': result_info.get('actual_total') if result_info.get('state') == 'final' else None,
            'source': result_info.get('source') if result_info.get('state') == 'final' else None,
            'source_id': result_info.get('source_id') if result_info.get('state') == 'final' else None,
            'captured_at': result_info.get('captured_at') if result_info.get('state') == 'final' else None,
            'result_revision': result_info.get('revision') if result_info.get('state') == 'final' else None,
            'settled_count': 1 if v2_eval.get('settled') else 0,
            'evaluations': {'program': v2_eval},
            'result_hash': result_info.get('revision'),
            'revised': len({tuple(h['score']) for h in row['label'].get('history', []) if h.get('score')}) > 1,
            'v2_occurrences': 1,
        }
        public_track = {k: v for k, v in track.items() if not k.startswith('_')}
        markets.append({
            'market': m, 'available': True, 'missing_track': 'model',
            'judgment': public_track, 'estimate': track['estimate'],
            'tracks': {'program': public_track},
            'scenarios': track['scenarios'], 'counterexample': track['counterexample'],
            'reasons': reasons, 'primary_reason': reasons[0] if reasons else None,
            'postgame': postgame, 'historical_v1_excerpt': excerpt,
        })
    # drop internal helper keys from public track copies
    for section in markets:
        section['judgment'] = {k: v for k, v in (section.get('judgment') or {}).items() if not k.startswith('_')} if section.get('judgment') else None
        section['tracks'] = {k: {kk: vv for kk, vv in v.items() if not kk.startswith('_')}
                             for k, v in (section.get('tracks') or {}).items()}
    group = {
        'kind': 'analyst_report', 'format': 'analyst-v1',
        'group_id': f"r3:{ev.CONTROL_ID}:{event_id}",
        'source': 'control_r3',
        'identity': {
            'event_id': event_id,
            'home': first.get('home'), 'away': first.get('away'),
            'home_code': TEAM_CODE[home], 'away_code': TEAM_CODE[away],
            'date_et': eastern_day(ev.parse_time(first['tip'])).isoformat() if first.get('tip') else None,
            'commence_time': ev.time_text(schedule_tip),
            'tip_difference_seconds': (event_tip - schedule_tip).total_seconds(),
            'event_commence_time': ev.time_text(raw_event.get('commence_time')) if raw_event.get('commence_time') else None,
            'game_id': str(schedule['id']),
            'game_revision': None,
            'home_match': raw_event.get('home_team') == first.get('home'),
            'away_match': raw_event.get('away_team') == first.get('away'),
            'tip_compatible': tip_ok,
            'conflict': bool(identity_conflicts),
        },
        'origin': {
            'source': 'r3_control', 'batch_id': ev.CONTROL_ID, 'file': ev.CONTROL_RELATIVE,
            'file_sha256': hashlib.sha256(raw_bytes).hexdigest(),
            'protocol': 'r3-v2-frozen', 'replay': 'frozen_control_regeneration',
            'note': '读取固定 r3 冻结批次；V2 逐行重放并核验摘要，V1 仅作独立标注的历史原始摘录。',
        },
        'protocol': 'r3-v2-frozen',
        'evidence': source_rows,
        'evidence_time': evidence_time,
        'facts': first.get('evidence') or [], 'context': context,
        'factors': first.get('factors') or [],
        'reasons': _merge_reasons(identity_conflicts or [], []),
        'primary_reason': (identity_conflicts[0] if identity_conflicts else None),
        'status_note': '固定效果统计 r3 只读报告：保留 V2 冻结判断状态、门槛与历史回放；不产生新的推荐、评分或现金判断。',
        'as_of': first.get('as_of'),
        'markets': markets,
    }
    return calc.finalize(group, market)


def _context(data, day, home, away, valid):
    # The frozen source already existed at as_of. Exclude unfinished and same-day games.
    rows = data.get('season', {}).get('games', []) if 'season' in valid else []
    model = fit([g for g in rows if g.get('status') == 'Final'], day.isoformat())
    schedule = data.get('schedule', {}) if 'schedule' in valid else {}
    teams = data.get('team_stats', {}).get('teams', {}) if 'team_stats' in valid else {}
    out = {}
    for key, team in (('home', home), ('away', away)):
        n = min(len(model.rows.get(team, [])), 10)
        scored, allowed = model.recent(team) if n else (None, None)
        yesterday = (day - timedelta(days=1)).isoformat()
        back_to_back = None
        if yesterday in schedule.get('dates', []):
            games = [g for g in schedule['games'] if g['date'] == yesterday and team in (g['home'], g['away'])]
            if not games:
                back_to_back = False
            elif len(games) == 1 and games[0].get('status') == 'Final':
                back_to_back = True
        efg = teams.get(team, {}).get('efg_pct')
        out[key] = dict(sample_n=n, scored=calc.rnd(scored, 1), allowed=calc.rnd(allowed, 1),
                        back_to_back=back_to_back, efg_pct=efg if type(efg) in (int, float) and 0 <= efg <= 100 else None)
    return out


def report_for_event(event_id, *, market=None, now=None, path=None):
    path = _control_path(path)
    envelope, inspected, raw_bytes = _load_verified(path)
    return _group_from_inspected(envelope, inspected, raw_bytes, event_id, market=market, now=now)


def list_events(path=None):
    path = _control_path(path)
    envelope, inspected, raw_bytes = _load_verified(path)
    events = {}
    readiness = {}
    now = datetime.now(timezone.utc)
    for row in inspected['rows']:
        event_id = row['event_id']
        if event_id in events:
            continue
        group = _group_from_inspected(envelope, inspected, raw_bytes, event_id, now=now)
        state = group['markets'][0]['postgame']['result_state']
        events[event_id] = dict(event_id=event_id, home=row['home'], away=row['away'],
                                tip=group['identity']['commence_time'], as_of=row['as_of'],
                                state=state, evidence_state=group['evidence_time']['state'])
        for name, counts in group['readiness'].items():
            target = readiness.setdefault(name, dict(expected=0, on_time=0, valid=0, scorable=0, reasons=Counter()))
            for k in ('expected', 'on_time', 'valid', 'scorable'):
                target[k] += counts[k]
            target['reasons'].update(counts['reasons'])
    return dict(batch_id=inspected['batch_id'], events=list(events.values()), readiness=readiness)
