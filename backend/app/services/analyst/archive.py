"""Project verified chat and daily archives. Never call live loaders or write scores."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import session_scope
from app.models.forecast import (
    AnalysisRun, Game, GameRevision, Prediction, PredictionScore, Result, ResultWithdrawal,
)
from app.services.wagers import WagerError
from app.services.wager_games import TEAM_CODE, eastern_day
from app.services.forecast import scoring, notes, timeline, slots, archive as original
from app.services.forecast.conversation import DECISION_VERSION, LEGACY_VERSION, PREVIOUS_VERSION, public_decisions
from app.services.strategy_lab.diagnostics import blockers
from app.models.forecast_notes import Review
from app.models.slots import AnalysisSlot

from . import calculations as calc
from . import evidence as ev

REASON_PRIORITY = (
    ('身份冲突', 0), ('证据冲突', 0), ('时间或身份', 0),
    ('过期或时点不明', 1), ('时点不明', 1),
    ('资料缺失', 2), ('资料不足', 2), ('数据不足', 2), ('证据不足', 2),
    ('口径冲突', 3), ('情景冲突', 4), ('规则冲突', 4),
)

STATUS_MAP = {
    'recommend': 'recommend', 'lean': 'lean', 'pass': 'pass',
    'insufficient': 'insufficient', 'unrecognized': 'unrecognized',
}


def _float(value):
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def sort_reasons(reasons):
    """Stable ordering: identity/time, timing/data, completeness, conflict."""
    indexed = list(enumerate(reasons or ()))

    def priority(item):
        category = str(item[1].get('category', ''))
        for prefix, rank in REASON_PRIORITY:
            if category.startswith(prefix):
                return rank
        return 10

    return [r for _, r in sorted(indexed, key=lambda item: (priority(item), item[0]))]


def unique_reasons(reasons):
    seen = set()
    result = []
    for item in reasons or ():
        if not isinstance(item, dict):
            continue
        key = (item.get('code'), item.get('category'), item.get('trigger'))
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return sort_reasons(result)


def _reason(code, category, need, trigger, *, source=None, market=None):
    return {'code': code, 'category': category, 'need': need, 'trigger': trigger,
            'source': source, 'market': market}


def exclusion_reason(pred):
    if not pred.exclusion and pred.eligible:
        return []
    code = pred.exclusion or 'excluded'
    triggers = {
        'incomplete': ('回答没有完成或回复为空，不能视为已发布的判断。', '完成原回答后再发布'),
        'postgame': ('判断在比赛开始之后才结束，不是赛前判断。', '赛前完成并锁定'),
        'stale_snapshot': ('快照标记为过期或没有取数时间。', '使用带时间的有效快照'),
        'late_source': ('来源的完成时间晚于判断锁定时间。', '来源在可证明的截止前已完成'),
        'stale_source': ('来源时间晚于锁定时间或提前于取数时间。', '来源时间顺序一致'),
        'line_mismatch': ('模型判断的点位与锁定盘口不一致。', '使用相同点位'),
        'explanation': ('这一轮只做解释，不是新的赛前判断。', '记录独立赛前判断'),
        'hypothetical': ('这一轮是假设情景，不是正式判断。', '情景只作推演，不进入原判断'),
        'other': ('这一轮不是可评分的赛前判断。', '使用赛前分析记录'),
        'unrecognized': ('回答中的决策格式无法识别。', '结构化且可识别的判断'),
        'missing_snapshot': ('归档快照中没有这场比赛或分析卡。', '保留可核对的原始卡'),
        'conflict': ('快照内容互相冲突或摘要不一致。', '使用摘要一致的已存快照'),
    }
    trigger, need = triggers.get(code, (f'归档标记为不可用（{code}）。', '满足原始归档的可用条件'))
    category = '时间或身份错误' if code in ('incomplete', 'postgame') else (
        '过期或时点不明' if 'stale' in code or 'late' in code else (
            '口径冲突' if code in ('line_mismatch', 'conflict') else (
                '情景冲突' if code == 'hypothetical' else '证据不足')))
    return [_reason(code, category, need, trigger, source='chat_archive', market=pred.market)]


def _utcnow():
    return datetime.now(timezone.utc)


def _event_from_snapshot(snapshot, event_id):
    events = snapshot.get('events') if isinstance(snapshot, dict) else None
    if not isinstance(events, list):
        return None, 'missing_snapshot'
    matches = [e for e in events if isinstance(e, dict) and e.get('id') == event_id]
    if len(matches) != 1:
        return None, 'conflict' if len(matches) > 1 else 'missing_snapshot'
    return matches[0], None


def _bookmakers(event):
    books = event.get('bookmakers') if isinstance(event, dict) else None
    return [b for b in books or [] if isinstance(b, dict)] if isinstance(books, list) else []


def _book_markets(book):
    markets = book.get('markets') if isinstance(book, dict) else None
    return [m for m in markets or [] if isinstance(m, dict)] if isinstance(markets, list) else []


def _same_team(short, full):
    if short not in TEAM_CODE.values():
        return False
    return TEAM_CODE.get(full, full) == short


@contextmanager
def _read_session():
    try:
        with session_scope() as session:
            timeline._read_only(session)
            yield session
    except SQLAlchemyError:
        raise WagerError(503, 'archive_unavailable', '预测档案暂时无法核验。') from None


def _scope_and_pick(session, anchor: Prediction):
    run = session.get(AnalysisRun, anchor.run_id)
    if run is None:
        raise WagerError(404, 'run_not_found', '找不到这条判断所属的归档轮次。')
    if not isinstance(run.snapshot, dict) or run.snapshot_hash != ev.digest(run.snapshot):
        raise WagerError(409, 'snapshot_mismatch', '归档快照摘要不一致，不能使用这一轮。')
    revision = session.get(GameRevision, (anchor.game_id, anchor.game_revision))
    if revision is None:
        raise WagerError(409, 'identity_conflict', '判断引用的比赛版本不存在。')
    slot = None
    if run.source == 'daily':
        slot = session.scalar(select(AnalysisSlot).filter_by(run_id=run.id))
        if (not slot or slot.game_id != anchor.game_id or slot.game_revision != anchor.game_revision
                or slot.engine != anchor.engine or slot.snapshot_hash != run.snapshot_hash
                or ev.digest(slot.snapshot) != slot.snapshot_hash or ev.digest(slot.versions) != slot.version_hash
                or slot.locked_at != run.ended_at or not isinstance(slot.evidence, dict)
                or slot.evidence.get('event_id') != anchor.event_id):
            raise WagerError(409, 'slot_mismatch', '日常预测时点或快照摘要不一致。')
        slots._verify(session, slot, slot.evidence, slot.snapshot, slot.staged_at)
    elif run.source != 'chat':
        raise WagerError(409, 'source_conflict', '预测来源无法核验。')
    return run, revision, slot


def _predictions_for_run_event(session, run, event_id):
    rows = list(session.scalars(select(Prediction).filter_by(
        run_id=run.id, event_id=event_id).order_by(Prediction.market, Prediction.engine.desc())))
    return rows


def _identity(anchor, revision, event, snapshot):
    event_tip = event.get('commence_time') if isinstance(event, dict) else None
    home = event.get('home_team')
    away = event.get('away_team')
    # The archived event names and the canonical revision codes are the same
    # pairing only if each side resolves uniquely; a mismatch is a conflict.
    home_match = _same_team(revision.home_team, home)
    away_match = _same_team(revision.away_team, away)
    identity_reasons = []
    if home_match is False or away_match is False or home == away:
        identity_reasons.append(_reason(
            'identity_conflict', '身份冲突', '核对双方与比赛版本', '归档事件的主客队与比赛版本不一致。'))
    commence = revision.commence_time
    card = (snapshot.get('analysis') or {}).get(anchor.event_id) or {}
    if not isinstance(card, dict):
        raise WagerError(409, 'card_conflict', '无法核对原卡身份。')
    try:
        tip = ev.parse_time(event_tip)
        tip_compatible = (_compatible(commence, tip) and eastern_day(tip) == revision.game_date
                          and ev.parse_time(card.get('commence_time', event_tip)) == tip)
    except (ValueError, TypeError):
        tip_compatible = False
    if (not tip_compatible or card.get('home', home) != home or card.get('away', away) != away
            or card.get('event_id', anchor.event_id) != anchor.event_id):
        identity_reasons.append(_reason('identity_conflict', '时间或身份错误', '核对事件、主客和开赛时间',
                                        '原卡、盘口和比赛版本无法唯一对应。'))
    return {
        'event_id': anchor.event_id,
        'home': home, 'away': away,
        'home_code': revision.home_team, 'away_code': revision.away_team,
        'date_et': revision.game_date.isoformat(),
        'commence_time': ev.time_text(commence),
        'event_commence_time': ev.time_text(event_tip) if event_tip else None,
        'game_id': str(revision.game_id), 'game_revision': revision.revision,
        'home_match': home_match, 'away_match': away_match,
        'tip_compatible': tip_compatible,
        'conflict': bool(identity_reasons),
    }, identity_reasons


def _estimate_pair_for_run(rows, engine):
    estimates = {p.market: _float(p.estimate) for p in rows if p.engine == engine and p.estimate is not None}
    margin = estimates.get('spread')
    total = estimates.get('total')
    home = away = None
    derived = False
    if margin is not None and total is not None:
        home, away, derived = (total + margin) / 2.0, (total - margin) / 2.0, True
    return estimates, {'home': home, 'away': away}, derived


def _track_normalized(pred, run, event, snapshot, rows, *, active, as_of):
    """Normalize one archived prediction without changing its original status."""
    detail = pred.detail if isinstance(pred.detail, dict) else {}
    card = ((snapshot.get('analysis') or {}).get(pred.event_id)
            if isinstance(snapshot.get('analysis'), dict) else None)
    version = (detail.get('version') or (card or {}).get('version')
               or (run.versions or {}).get('engine') or (run.versions or {}).get('archive') or 'unknown')
    raw_status = STATUS_MAP.get(pred.decision, 'unrecognized')
    raw_side = pred.side
    line_value = _float(pred.line)
    side = raw_side if raw_status in ('recommend', 'lean') and raw_side in calc.DIRECTIONAL.get(pred.market, set()) else None
    status = calc.normalize_status(pred.decision, side, line_value)
    selected_line, home_line = calc.directional_line(pred.market, side, line_value)
    point = _float(detail.get('point')) if _number(detail.get('point')) else None
    if pred.market == 'spread' and not side and pred.engine == 'program':
        home_line = point
    total_line = (selected_line if side else point) if pred.market == 'total' else None
    estimates, split, _ = _estimate_pair_for_run(rows, pred.engine)
    own_estimate = estimates.get(pred.market)
    other_market = 'total' if pred.market == 'spread' else 'spread'
    other_estimate = estimates.get(other_market)
    expected = detail.get('expected')
    low = high = None
    if isinstance(expected, (list, tuple)) and len(expected) == 2 and all(_number(v) for v in expected):
        low, high = sorted((float(expected[0]), float(expected[1])))
    estimate = calc.estimate_block(pred.market, own_estimate, other_estimate, low, high, derived_hint=True)
    estimate['available'] = own_estimate is not None
    estimate['confidence_reason'] = detail.get('confidence_reason')
    estimate['has_any_estimate'] = own_estimate is not None or other_estimate is not None
    # Two-sided split shown in the estimate block.  It is derived only when
    # both markets actually have estimates from this same run/engine/track.
    if split['home'] is not None:
        estimate['home_estimate'] = round(split['home'], 6)
        estimate['away_estimate'] = round(split['away'], 6)
        estimate['split_derived'] = True
        estimate['split_note'] = '主客分由本引擎同一轮的让分差与总分估分推导'
    else:
        estimate['home_estimate'] = None
        estimate['away_estimate'] = None
        estimate['split_derived'] = False
        estimate['split_note'] = '仅记录单一玩法估分，不能推导两队分别得分'

    reasons = exclusion_reason(pred)
    if not estimate['available']:
        reasons.append(_reason(
            'estimate_missing', '资料缺失', '保留可核对的估分', '该玩法没有可用估分，不用其他来源补值。',
            source='chat_archive', market=pred.market))

    home = event.get('home_team') if isinstance(event, dict) else None
    away = event.get('away_team') if isinstance(event, dict) else None
    books = _bookmakers(event)
    card = card or {}
    book = pred.book or detail.get('book')
    platform_line = selected_line if side else (home_line if pred.market == 'spread' else total_line)
    quote_side = side or ('home' if pred.market == 'spread' else 'over')
    consensus_home = card.get('consensus_home_point')
    consensus_total = card.get('consensus_total')
    if pred.engine == 'program' and isinstance(detail.get('confidence_reason'), str):
        for code, gate in blockers(dict(detail, status=raw_status)).items():
            for trigger in gate['triggers']:
                reasons.append(_reason(code.lower(), gate['category'], gate['need'], trigger,
                                       source=f'{pred.market}.confidence_reason', market=pred.market))
    normalized_books = []
    for b in books:
        markets = []
        for m in _book_markets(b):
            mm = dict(m)
            outcomes = []
            for o in m.get('outcomes') or []:
                if isinstance(o, dict) and 'name' not in o and 'selection' in o:
                    o = {**o, 'name': o.get('selection')}
                outcomes.append(o)
            mm['outcomes'] = outcomes
            markets.append(mm)
        normalized_books.append({**b, 'markets': markets})
    quote = calc.quote_for(normalized_books, book, pred.market, side=quote_side, line=platform_line,
                           home=home, away=away)
    captured = snapshot.get('capture_completed_at') or snapshot.get('fetched_at')
    as_of_for_quote = as_of or ev.time_text(run.ended_at)
    quote_checks, raw_quote_reasons = calc.quote_checks(
        quote, market=pred.market, book=book, as_of=as_of_for_quote,
        home=home, away=away, require_line=platform_line,
        delta_lower_bound_only=False,
    )
    if quote:
        try:
            at = ev.parse_time(as_of_for_quote)
            if not ev.parse_time(quote_checks['quote_at']) <= ev.parse_time(captured) <= at:
                raise ValueError('invalid capture window')
        except (TypeError, ValueError):
            quote_checks.update(state='conflict', timing_state='conflict')
            raw_quote_reasons.append(dict(code='QUOTE_FUTURE', triggers=['报价更新、本地取得和判断时间不一致']))
    quote_checks['delta'] = None
    quote_checks['delta_state'] = 'source_history_unavailable'
    quote_checks['book_match'] = quote is not None
    quote_checks['quote_available_by'] = captured
    quote_checks['timing_precision'] = 'exact_cutoff' if as_of else 'archive_lock_upper_bound'
    quote_reasons = []
    for reason in raw_quote_reasons or []:
        code = reason.get('code')
        if code in ('QUOTE_STALE', 'QUOTE_CONFLICT', 'QUOTE_FUTURE', 'QUOTE_TIME_UNKNOWN'):
            code_map = {'QUOTE_STALE': 'stale_quote', 'QUOTE_CONFLICT': 'quote_conflict',
                        'QUOTE_FUTURE': 'quote_future', 'QUOTE_TIME_UNKNOWN': 'quote_time_unknown'}
            category = reason.get('category') or ('口径冲突' if code == 'QUOTE_CONFLICT' else '过期或时点不明')
            quote_reasons.append(_reason(
                code_map[code], category, reason.get('need') or '核对平台报价与时间',
                (reason.get('triggers') or ['报价不可用'])[0],
                source='chat_archive', market=pred.market))
        elif code == 'QUOTE_MISSING':
            quote_reasons.append(_reason(
                'quote_missing', '资料缺失', '核对平台同书同侧同线报价',
                '归档快照没有匹配的平台报价。', source='chat_archive', market=pred.market))
    reasons = unique_reasons(reasons + quote_reasons)

    scenarios = []
    raw_scenarios = detail.get('scenarios') if isinstance(detail.get('scenarios'), list) else None
    if raw_scenarios is None and pred.engine == 'program':
        lean = card.get(pred.market)
        if isinstance(lean, dict) and isinstance(lean.get('scenarios'), list):
            raw_scenarios = lean.get('scenarios')
    directional = side is not None and pred.decision in ('recommend', 'lean')
    scenarios, counterexample = calc.directional_scenarios(
        pred.market, side if directional else None, selected_line if directional else None,
        raw_scenarios, own_estimate,
    )

    normalized = {
        'engine': pred.engine, 'prediction_id': str(pred.id), 'eligible': active,
        'exclusion': pred.exclusion, 'locked_at': ev.time_text(pred.locked_at),
        'origin': 'archived_original',
        'track_kind': 'archived_program' if pred.engine == 'program' else 'archived_model',
        'strategy_version': str(version) if pred.engine == 'program' else str(run.model or 'unknown'),
        'protocol': (run.versions or {}).get('protocol') or (run.versions or {}).get('archive') or 'chat-archive',
        'market': pred.market,
        'original_status': raw_status,
        'status': status,
        'recorded_team_scores': {team: detail.get(team + '_score') if _number(detail.get(team + '_score')) else None
                                 for team in ('home', 'away')},
        'side': side,
        'line': selected_line,
        'home_line': home_line,
        'total_line': total_line if pred.market == 'total' else None,
        'raw_side': raw_side,
        'raw_line': line_value,
        'confidence': pred.confidence or detail.get('confidence'),
        'probability': _float(pred.probability) if pred.probability is not None else _float(detail.get('probability')),
        'book': book,
        'estimate': estimate,
        'direction_verified': bool(directional and quote_checks.get('state') == 'valid' and quote_checks.get('timing_state') == 'valid' and active and scoring._standard_line(pred.market, side, pred.line)),
        'reasons': unique_reasons(reasons),
        'primary_reason': (unique_reasons(reasons)[0] if unique_reasons(reasons) else None),
        'scenarios': scenarios,
        'counterexample': counterexample,
        'basis': detail.get('basis') if detail.get('basis') is not None else pred.basis,
        'probability_available': pred.probability is not None or detail.get('probability') is not None,
        'quote': quote,
        'market_quote': {
            'book': book,
            'line': platform_line,
            'home_point': home_line,
            'total': total_line,
            'consensus_home_point': consensus_home,
            'consensus_total': consensus_total,
            'book_count': card.get('book_count'),
            'quote_at': quote_checks.get('quote_at'),
            'first_seen': None,
            'move': None,
            'delta': quote_checks.get('delta'),
            'delta_state': quote_checks.get('delta_state'),
            'checks': quote_checks,
            'consensus_available': (consensus_home if pred.market == 'spread' else consensus_total) is not None,
        },
        '_prediction': pred,
    }
    return normalized


def _source_evidence_from_snapshot(snapshot, versions, as_of):
    sources = snapshot.get('sources') or {}
    rows = []
    for spec in ev.INVENTORY_SOURCES:
        name = spec['source']
        meta = sources.get(name)
        if name == 'odds':
            meta = {**{k: snapshot.get(k) for k in ('capture_completed_at', 'fetched_at')},
                    **(meta if isinstance(meta, dict) else {})}
        rows.append(ev.source_evidence(name, meta, as_of=as_of, source_version=versions.get('archive'),
                                       content_hash=ev.digest(meta) if meta else None))
    return rows


def _as_utc(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return ev.parse_time(value)


def _result_state(rows, withdrawals, *, game_tip, event_tip, now, check_event_tip=True):
    """Return the allowed postgame facts for a game revision.

    No score is returned while the game has not started, the winning result is
    withdrawn, a revision/source digest disagrees, or the source's captured_at
    is outside (commence, now].
    """
    base = {'state': 'not_started', 'home_score': None, 'away_score': None,
            'actual_margin': None, 'actual_total': None, 'source': None, 'source_id': None,
            'captured_at': None, 'revision': None, 'reason': 'before_commence'}
    if game_tip is None or (check_event_tip and event_tip is None):
        return {**base, 'state': 'conflict', 'reason': 'commence_unknown'}
    if now <= game_tip or (check_event_tip and now <= event_tip):
        return base
    if check_event_tip and not _compatible(game_tip, event_tip):
        return {**base, 'state': 'conflict', 'reason': 'game_time_conflict'}
    if not rows:
        return {**base, 'state': 'pending', 'reason': 'no_result'}
    latest = max(rows, key=lambda r: r.revision)
    if any(w.revision >= latest.revision for w in withdrawals):
        return {**base, 'state': 'withdrawn', 'reason': 'withdrawn'}
    if latest.source_hash != ev.digest(latest.snapshot):
        return {**base, 'state': 'conflict', 'reason': 'result_digest_mismatch', 'revision': latest.revision}
    if latest.captured_at is None:
        return {**base, 'state': 'pending', 'reason': 'result_time_unknown', 'revision': latest.revision}
    try:
        captured = _as_utc(latest.captured_at)
    except (TypeError, ValueError):
        return {**base, 'state': 'conflict', 'reason': 'result_time_invalid', 'revision': latest.revision}
    if captured <= game_tip or captured > now or (event_tip and (captured <= event_tip or captured > now)):
        return {**base, 'state': 'conflict', 'reason': 'result_time_outside_window', 'revision': latest.revision}
    home, away = latest.home_score, latest.away_score
    if (not isinstance(latest.snapshot, dict) or latest.snapshot.get('home_score') != home
            or latest.snapshot.get('away_score') != away or home == away or min(home, away) < 0):
        return {**base, 'state': 'conflict', 'reason': 'result_score_mismatch'}
    return {
        'state': 'final', 'home_score': home, 'away_score': away,
        'actual_margin': home - away, 'actual_total': home + away,
        'source': latest.source, 'hash': latest.source_hash, 'source_id': latest.source_id,
        'captured_at': ev.time_text(latest.captured_at), 'revision': latest.revision,
        'reason': 'final',
    }


def _compatible(left, right):
    try:
        from app.services.forecast.identity import compatible
        return bool(compatible(_as_utc(left), _as_utc(right)))
    except Exception:
        return False


def evaluate_track(track, result, split_estimates):
    """Postgame review for one track; settled stays true only for a directional result."""
    judgment = {
        'original_status': track['status'], 'side': track['side'], 'line': track['line'],
        'home_line': track['home_line'], 'total_line': track['total_line'],
    }
    empty = {
        'judgment': judgment, 'line_result': 'unknown', 'settled': False,
        'estimate_error': None,
        'home_error': None, 'away_error': None,
        'error_identity': {'home_minus_away_equals_margin': None,
                            'home_plus_away_equals_total': None,
                            'reason': 'score_unavailable'},
        'note': '比赛最终结果尚未通过可用性核对，不做赛后结算。',
    }
    if result.get('state') != 'final':
        empty['line_result'] = 'not_directional' if track['side'] is None else 'unknown'
        return empty
    h, a = result['home_score'], result['away_score']
    actual_margin, actual_total = result['actual_margin'], result['actual_total']
    lt = track['market']
    directional = track['side'] is not None and track['status'] in ('recommend', 'lean')
    if not directional:
        line_result = 'not_directional' if track['status'] == 'pass' else 'unknown'
    elif track['market_quote']['checks']['state'] != 'valid':
        line_result = 'no_quote'
    elif not track.get('eligible', True):
        line_result = 'void'
    elif not track.get('direction_verified'):
        line_result = 'unknown'
    else:
        line_result = calc.settle(lt, track['side'], track['line'], h, a)['verdict']
    estimate = track['estimate']
    own_estimate = estimate.get('margin' if lt == 'spread' else 'total') if estimate.get('available') else None
    actual = actual_margin if lt == 'spread' else actual_total
    estimate_error = calc.rnd(own_estimate - actual) if own_estimate is not None else None
    home_err = away_err = None
    identity = {'home_minus_away_equals_margin': None,
                'home_plus_away_equals_total': None,
                'reason': 'split_estimates_unavailable'}
    if split_estimates.get('home') is not None and split_estimates.get('away') is not None:
        home_err = round(split_estimates['home'] - h, 6)
        away_err = round(split_estimates['away'] - a, 6)
        marg_err = round((split_estimates['home'] - split_estimates['away']) - actual_margin, 6)
        total_err = round((split_estimates['home'] + split_estimates['away']) - actual_total, 6)
        ok1 = abs((home_err - away_err) - marg_err) < 1e-4
        ok2 = abs((home_err + away_err) - total_err) < 1e-4
        identity = {
            'home_minus_away_equals_margin': ok1,
            'home_plus_away_equals_total': ok2,
            'reason': None if (ok1 and ok2) else 'identity_mismatch',
        }
    settled = bool(directional and line_result in ('win', 'loss', 'push'))
    notes = []
    if not directional:
        notes.append('原判断为观望或未给出方向，不计方向成绩。')
    elif not settled:
        notes.append('方向或报价未通过核验，不计方向成绩。')
    if own_estimate is None:
        notes.append('这一玩法没有可核对的自身估分，误差留空。')
    if lt == 'total' and directional:
        notes.append('总分方向按总分线结算；归档未单独保存的主队让分线不参与该项结算。')
    return {
        'judgment': judgment, 'line_result': line_result, 'settled': settled,
        'estimate_error': estimate_error,
        'absolute_error': abs(estimate_error) if estimate_error is not None else None,
        'home_absolute_error': abs(home_err) if home_err is not None else None,
        'away_absolute_error': abs(away_err) if away_err is not None else None,
        'recorded_team_errors': {k: calc.rnd(v - (h if k == 'home' else a)) if v is not None else None
                                 for k, v in track.get('recorded_team_scores', {}).items()},
        'home_error': home_err, 'away_error': away_err, 'error_identity': identity,
        'note': ' '.join(notes) if notes else None,
    }


def _market_section(market, tracks, result_info, split_estimates):
    available = [t for t in tracks if t['market'] == market]
    by_engine = {t['engine']: t for t in available}
    program = by_engine.get('program')
    model = by_engine.get('model')
    reasons = []
    for t in available:
        reasons.extend(t['reasons'])
    if not available:
        reasons.append(_reason(
            'no_record', '资料缺失', '该玩法在归档里有可核对的记录', '这一轮没有该玩法的预测记录。',
            source='chat_archive', market=market))
    reasons = unique_reasons(reasons)
    postgame = {
        'result_state': result_info['state'],
        'result_reason': result_info['reason'],
        'home_score': result_info['home_score'] if result_info['state'] == 'final' else None,
        'away_score': result_info['away_score'] if result_info['state'] == 'final' else None,
        'actual_margin': result_info['actual_margin'] if result_info['state'] == 'final' else None,
        'actual_total': result_info['actual_total'] if result_info['state'] == 'final' else None,
        'source': result_info['source'] if result_info['state'] == 'final' else None,
        'source_id': result_info['source_id'] if result_info['state'] == 'final' else None,
        'captured_at': result_info['captured_at'] if result_info['state'] == 'final' else None,
        'result_revision': result_info['revision'] if result_info['state'] == 'final' else None,
        'settled_count': 0,
        'evaluations': {},
    }
    if result_info['state'] == 'final':
        for engine, track in by_engine.items():
            evaluation = evaluate_track(track, result_info, split_estimates.get(engine, {}))
            postgame['evaluations'][engine] = evaluation
            if evaluation['settled']:
                postgame['settled_count'] += 1
    return {
        'market': market,
        'available': bool(available),
        'missing_track': None if model else ('model' if program else 'program_and_model'),
        'judgment': ({k: v for k, v in program.items() if not k.startswith('_')} if program else None),
        'estimate': (program.get('estimate') if program else None),
        'model_track': model.get('status') if model else None,
        'tracks': {t['engine']: {k: v for k, v in t.items() if not k.startswith('_')} for t in available},
        'scenarios': (program or model or {}).get('scenarios', []),
        'counterexample': (program or model or {}).get('counterexample'),
        'reasons': reasons,
        'primary_reason': reasons[0] if reasons else None,
        'postgame': postgame,
    }


def _public_group_base(source, run, identity, reasons, evidence_rows, evidence_time, extra):
    return {
        'kind': 'analyst_report', 'format': 'analyst-v1',
        'group_id': f"{source}:{run.id}:{identity['event_id']}",
        'source': source,
        'identity': identity,
        'origin': {
            'source': source, 'snapshot_hash': run.snapshot_hash, 'run_id': str(run.id), 'request_id': run.request_id,
            'kind': run.kind, 'outcome': run.outcome,
            'started_at': ev.time_text(run.started_at), 'ended_at': ev.time_text(run.ended_at),
            'archived_read_clock': None,
            'note': '普通聊天归档保存了快照与来源取数时间，但没有统一保存当轮读取/完成时刻；不借用 fetched_at 冒充判断可读时点。',
        },
        'protocol': (run.versions or {}).get('protocol') or (run.versions or {}).get('archive') or 'chat-archive',
        'evidence': evidence_rows,
        'evidence_time': evidence_time,
        'facts': extra.get('facts') or [],
        'factors': extra.get('factors') or [],
        'reasons': sort_reasons(reasons),
        'primary_reason': None,
        'status_note': '原判断保持归档原样；这是分析师只读核对，不产生新的正式推荐或评分写入。',
    }


def build_group(session, anchor: Prediction, *, now=None, market: str | None = None):
    """Build one report group anchored on a prediction."""
    now = now or _utcnow()
    run, revision, slot = _scope_and_pick(session, anchor)
    snapshot = run.snapshot
    event, _ = _event_from_snapshot(snapshot, anchor.event_id)
    if event is None:
        raise WagerError(409, 'snapshot_conflict', '归档快照缺少可唯一核对的事件。')
    identity, reasons = _identity(anchor, revision, event, snapshot)
    if identity['conflict']:
        raise WagerError(409, 'identity_conflict', '原卡、盘口与比赛版本不一致。')
    current = session.get(Game, anchor.game_id).current_revision
    identity['current_revision'] = current
    identity['tip_difference_seconds'] = (ev.parse_time(identity['event_commence_time']) - revision.commence_time).total_seconds()
    if current != anchor.game_revision:
        reasons.append(_reason('superseded', '时间或身份错误', '查看新版本', '赛程已修订，本版只保留原判断。'))
    as_of = slot.evidence.get('as_of') if slot else None
    if slot and (run.versions.get('version_hash') != slot.version_hash or not as_of
                 or ev.parse_time(as_of) > run.ended_at):
        raise WagerError(409, 'slot_mismatch', '日常判断的时点或版本不一致。')
    rows = _predictions_for_run_event(session, run, anchor.event_id)
    if (len({(p.engine, p.market) for p in rows}) != len(rows)
            or any(p.game_id != anchor.game_id or p.game_revision != anchor.game_revision
                   or (slot and slot.engine != p.engine) for p in rows)):
        raise WagerError(409, 'ambiguous_prediction', '同一轮次出现重复或跨版本判断。')
    card = (snapshot.get('analysis') or {}).get(anchor.event_id) or {}
    if run.kind == 'postgame' or run.ended_at >= revision.commence_time:
        raise WagerError(409, 'not_pregame', '该轮不是赛前判断。')
    tracks = []
    splits = {}
    for p in rows:
        active = bool(p.eligible and not p.exclusion and p.locked_at == run.ended_at
                      and run.outcome == 'done' and run.ended_at < revision.commence_time
                      and current == anchor.game_revision and (not slot or slot.state == 'locked'))
        if p.engine == 'program' and card:
            item = original._program(event, card, p.market)
            if (item.get('decision') != p.decision or item.get('side') != p.side
                    or original._decimal(item.get('line')) != p.line
                    or original._decimal(item.get('estimate')) != p.estimate or item != p.detail
                    or (item.get('book') and item['book'] != p.book)):
                raise WagerError(409, 'prediction_mismatch', '程序记录与原卡不一致。')
        version = run.versions.get('decision_version')
        if p.engine == 'model' and version in (LEGACY_VERSION, PREVIOUS_VERSION, DECISION_VERSION):
            item = original._model(run, event, p.market, public_decisions(snapshot, run.reply, version=version))
            if (item.get('decision') != p.decision or item.get('side') != p.side
                    or original._decimal(item.get('line')) != p.line or item != p.detail
                    or original._decimal(item.get('estimate')) != p.estimate):
                raise WagerError(409, 'prediction_mismatch', '模型判断与归档公开回答不一致。')
        track = _track_normalized(p, run, event, snapshot, rows, active=active, as_of=as_of)
        tracks.append(track)
        splits[p.engine] = _estimate_pair_for_run(rows, p.engine)[1]

    tip = ev.parse_time(identity['event_commence_time'])
    key = dict(game_id=anchor.game_id, game_revision=anchor.game_revision)
    finals, withdrawals = [], []
    if now > max(tip, revision.commence_time) and current == anchor.game_revision:
        finals = list(session.scalars(select(Result).filter_by(**key).order_by(Result.revision.desc()).limit(1)))
        withdrawals = list(session.scalars(select(ResultWithdrawal).filter_by(**key)))
    result = _result_state(finals, withdrawals, game_tip=revision.commence_time, event_tip=tip, now=now)
    if current != anchor.game_revision:
        result.update(state='superseded', reason='game_revision_changed')
    if result['state'] == 'final':
        raw = finals[0].snapshot
        if finals[0].source == 'bdl':
            verified = scoring._final(raw, [identity['date_et']], finals[0].captured_at)
            if (not verified or verified['home_team'] != revision.home_team
                    or verified['away_team'] != revision.away_team or verified['source_id'] != finals[0].source_id
                    or (verified['commence_time'] and verified['commence_time'] != revision.commence_time)):
                result.update(state='conflict', reason='result_identity_conflict')
    if result['reason'] in ('result_digest_mismatch', 'result_score_mismatch'):
        raise WagerError(409, 'result_mismatch', '终场比分或来源摘要不一致。')
    if result['state'] == 'conflict':
        reasons.append(_reason('result_conflict', '证据冲突', '核对终场记录与时间', result['reason']))
    evidence = _source_evidence_from_snapshot(snapshot, run.versions, as_of)
    timing = ev.timing(evidence, as_of)
    group = _public_group_base(run.source, run, identity, reasons, evidence, timing, card)
    group['origin'].update(archived_read_clock=as_of, version_hash=ev.digest(run.versions))
    if slot:
        group['origin']['evidence_hash'] = ev.digest(slot.evidence)
        group['origin'].update(note='日常预测按原时点和已核验的快照读取。', slot_id=str(slot.id))
    group['as_of'] = as_of
    group['facts'] = [item for item in card.get('evidence') or [] if isinstance(item, str)]
    group['factors'] = [item for item in card.get('factors') or [] if isinstance(item, dict)]
    group['primary_reason'] = next(iter(reasons), None)
    group['markets'] = [_market_section(m, tracks, result, splits) for m in ('spread', 'total')]
    if result['state'] == 'final':
        for section in group['markets']:
            post = section['postgame']
            post.update(result_hash=result['hash'], revised=result['revision'] > 1, reviews=[])
            for engine, evaluation in post['evaluations'].items():
                p = next(p for p in rows if p.engine == engine and p.market == section['market'])
                score = session.get(PredictionScore, (p.id, result['revision']))
                if score:
                    if (score.game_id != p.game_id or score.game_revision != p.game_revision
                            or (evaluation['settled'] and (score.verdict != evaluation['line_result']
                                or score.margin != scoring._margin(p.market, p.side, p.line, finals[0])))):
                        raise WagerError(409, 'score_conflict', '原评分和本版终场核对不一致。')
                    evaluation['archived_verdict'] = score.verdict
            reviews = session.scalars(select(Review).filter_by(**key, market=section['market'])
                                      .order_by(Review.version.desc()))
            for review in reviews:
                valid = not post['reviews'] and notes.is_current(session, review)
                item = dict(version=review.version, status=review.status, current=valid,
                            category=review.category, recorded_at=ev.time_text(review.recorded_at))
                if valid:
                    item.update({k: getattr(review, k) for k in ('fact_note', 'hypothesis', 'support',
                                                                 'counterexample', 'unknowns', 'conclusion')})
                post['reviews'].append(item)
    return calc.finalize(group, market)


def _load_anchor(session, prediction_id):
    try:
        from uuid import UUID
        key = UUID(str(prediction_id))
    except (ValueError, TypeError, AttributeError):
        raise WagerError(404, 'prediction_not_found', '找不到这条预测判断。') from None
    pred = session.get(Prediction, key)
    if pred is None:
        raise WagerError(404, 'prediction_not_found', '找不到这条预测判断。')
    return pred


def report_for_prediction(prediction_id, *, market=None, now=None):
    with _read_session() as session:
        anchor = _load_anchor(session, prediction_id)
        return build_group(session, anchor, now=now, market=market)


def _control_event_present(event_id):
    from . import control
    return control.event_exists(event_id)


def _chat_runs_for_event(session, event_id):
    ids = select(Prediction.run_id).where(Prediction.event_id == event_id)
    return list(session.scalars(select(AnalysisRun).where(AnalysisRun.id.in_(ids)).limit(2)))


def _build_from_run_event(session, run, event_id, market, now):
    if not isinstance(run.snapshot, dict) or run.snapshot_hash != ev.digest(run.snapshot):
        raise WagerError(409, 'snapshot_mismatch', '归档快照摘要不一致，不能使用这一轮。')
    preds = _predictions_for_run_event(session, run, event_id)
    if not preds:
        raise WagerError(404, 'event_not_found', '这一轮归档没有该事件。')
    # Prefer the program row as anchor for the group; fall back to model.
    anchor = next((p for p in preds if p.engine == 'program'), preds[0])
    return build_group(session, anchor, now=now, market=market)


def report_for_event(event_id, *, request_id=None, market=None, now=None):
    now = now or _utcnow()
    with _read_session() as session:
        if request_id is not None:
            if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
                raise WagerError(422, 'invalid_request_id', '轮次编号无效。')
            run = session.scalar(select(AnalysisRun).filter_by(request_id=request_id, source='chat'))
            if run is None:
                raise WagerError(404, 'run_not_found', '找不到指定轮次的归档记录。')
            return _build_from_run_event(session, run, event_id, market, now)
        runs = _chat_runs_for_event(session, event_id)
        if len(runs) > 1:
            raise WagerError(409, 'ambiguous_turn', '该事件有多份归档，请指定聊天轮次或预测编号。')
        control_present = _control_event_present(event_id)
        if control_present and runs:
            raise WagerError(409, 'ambiguous_event_source', '该事件同时存在于效果统计固定批次和普通聊天归档，请指定来源或轮次。')
        if len(runs) == 1:
            return _build_from_run_event(session, runs[0], event_id, market, now)
        if control_present:
            from . import control
            return control.report_for_event(event_id, market=market, now=now)
        raise WagerError(404, 'event_not_found', '找不到该事件的归档记录或效果统计记录。')
