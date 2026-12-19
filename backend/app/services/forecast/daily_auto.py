"""每日自动预测：后台定时、窗口内取数、模型预算派发与今日视图。

只处理当前美东比赛日；是否真的调用模型由配置授权与预算决定。状态以数据库为准，
进程内只保留最近一次调度/取数结果与待展示的中文原因。所有可调用入口都由调用方
注入 Settings 或测试替换，不在导入时读取密钥、不发网络请求。
"""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait as futures_wait
from contextlib import suppress
from copy import deepcopy
from datetime import UTC, date, datetime, time as dt_time, timedelta
from decimal import Decimal
from threading import Lock, RLock
from time import monotonic
from typing import Any, Callable
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.forecast import AnalysisRun, Game, GameAlias, GameRevision, Prediction
from app.models.forecast_budget import BudgetClaim, ProviderBudget
from app.models.slots import AnalysisSlot
from app.services.forecast import budget, daily_invoke, daily_progress, local_day, protocol, slots, worker
from app.services.forecast.daily_invoke import DAILY_PROVIDER as PROVIDER
from app.services.model_settings import ModelSettingsError, chat_settings
from app.services.odds import board
from app.services.odds.board import SNAPSHOT_ROOT
from app.services.odds.schedule import TEAM_BY_ABBR, load_schedule
from app.services.strategy_lab.sampling import checked_day
from app.services.wager_games import TEAM_CODE
from app.services.wagers import WagerError, transaction

REFRESH_COOLDOWN_SECONDS = board.REFRESH_COOLDOWN
MODEL_OFFSETS = (protocol.PRIMARY,)

SKIP_MESSAGES = {
    'daily_limit': '已达每日模型预算上限，本场未调用模型；仅显示规则结论。',
    'ceiling_limit': '单次调用预估费用超过每日预算上限，未调用模型；仅显示规则结论。',
    'budget_denied': '预算校验未通过，未调用模型；仅显示规则结论。',
    'model_changed': '模型配置已变更，本场未调用模型；仅显示规则结论。',
    'dispatch_error': 'AI 调度异常，未生成有效分析；仅显示规则结论。',
}
GRANT_MESSAGE = '今日模型预算授权不可用。'
_HINT = '仅显示规则结论。'

_DECISION_LABELS = {
    'recommend': '推荐', 'lean': '倾向', 'pass': '观望', 'insufficient': '资料不足', 'unrecognized': '无法识别',
}
_SIDE_LABELS = {'home': '主队', 'away': '客队', 'over': '大分', 'under': '小分'}
_EXCLUSION_LABELS = {
    'incomplete': '回答不完整', 'postgame': '生成于开赛后', 'stale_snapshot': '快照已过期',
    'late_source': '引用了生成之后的数据', 'invalid_source_time': '来源时间无效',
    'missing_quote': '缺少对应盘口报价', 'stale_quote': '盘口报价已过期', 'ambiguous_quote': '盘口报价不唯一',
    'line_mismatch': '盘口线与结论不符', 'engine_after_deadline': '晚于分析截止时间',
    'unrecognized': '结论格式无法识别',
}
_STATE_LABELS = {
    'disabled': '已停用', 'waiting': '等待中', 'pending': '分析中', 'done': '已完成', 'late': '晚于截止',
    'timeout': '超时', 'failed': '失败', 'missed': '未生成', 'limit': '预算已满', 'unavailable': '暂无可用',
}
_SKIP_STATES = {
    'daily_limit': 'limit', 'ceiling_limit': 'limit', 'budget_denied': 'unavailable', 'model_changed': 'disabled',
    'dispatch_error': 'failed', 'switch_off': 'disabled', 'no_approval': 'disabled', 'model_settings_error': 'disabled',
    'model_not_configured': 'disabled', 'price_not_configured': 'disabled', 'grant_error': 'unavailable',
    'grant_stopped': 'unavailable',
}
_CONFIG_BLOCKS = {'switch_off', 'no_approval', 'model_settings_error', 'model_not_configured',
                  'price_not_configured', 'model_changed'}

_utcnow: Callable[[], datetime] = lambda: datetime.now(UTC)

_state: dict[str, Any] = {
    'last_tick': None,
    'last_refresh': None,
    'last_refresh_attempt_at': None,
    'skips': {},
    'grant_errors': {},
    'inflight': {},
    'futures': set(),
    'executor': None,
    'executor_workers': None,
    'scheduler_running': False,
    'stopping': False,
}
_lock = RLock()
_tick_lock = Lock()
_manual_lock = Lock()


class DailyRefreshError(Exception):
    """手动更新失败：带 HTTP 状态码与给用户看的中文原因。"""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class InactiveDayError(Exception):
    """请求的日期不是当前唯一开放的预测日。"""

    def __init__(self, message: str = '该比赛日不是当前开放的预测日，仅可查看当前预测日。'):
        super().__init__(message)
        self.message = message


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _iso(value: datetime | None) -> str | None:
    return _utc(value).isoformat() if value is not None else None


def _money(value: Decimal) -> str:
    text = format(value, 'f')
    if '.' in text:
        text = text.rstrip('0').rstrip('.')
    return text or '0'


def _decimal(value: Any) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def reset_state() -> None:
    with _lock:
        _state.update(last_tick=None, last_refresh=None, last_refresh_attempt_at=None, skips={}, grant_errors={},
                      inflight={}, futures=set(), scheduler_running=False, stopping=False)
    with suppress(Exception):
        executor = _state.get('executor')
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)
    with _lock:
        _state.update(executor=None, executor_workers=None)


def shutdown(timeout: float = 10.0) -> bool:
    """停止接收新 tick，并在时限内等待在途 tick 与模型线程收尾；返回是否全部收尾。"""
    limit = monotonic() + max(0.0, timeout)
    with _lock:
        _state['stopping'] = True
    tick_idle = _tick_lock.acquire(timeout=max(0.0, limit - monotonic()))
    if tick_idle:
        _tick_lock.release()
    models_idle = wait_idle(max(0.0, limit - monotonic()))
    with _lock:
        executor = _state.pop('executor', None)
        _state['executor_workers'] = None
    if executor is not None:
        executor.shutdown(wait=models_idle, cancel_futures=True)
    return tick_idle and models_idle


def set_scheduler_running(running: bool) -> None:
    with _lock:
        _state['scheduler_running'] = bool(running)


def _set_last_tick(summary: dict) -> None:
    with _lock:
        _state['last_tick'] = summary


def _record_skip(slot_id: UUID, code: str, message: str) -> None:
    with _lock:
        _state['skips'][slot_id] = {'code': code, 'message': message}


def _hint(message: str) -> str:
    text = (message or '').strip()
    if '仅显示规则结论' in text or '仅规则结论计入统计' in text:
        return text
    if text and text[-1] not in '。！？':
        text += '。'
    return text + _HINT


def _day_bounds(day: str) -> tuple[datetime, datetime]:
    d = date.fromisoformat(day)
    start = datetime.combine(d, dt_time(0), tzinfo=protocol.ET).astimezone(UTC)
    end = datetime.combine(d + timedelta(days=1), dt_time(0), tzinfo=protocol.ET).astimezone(UTC)
    return start, end


def _provider_usage(session: Session, start: datetime, end: datetime) -> list[BudgetClaim]:
    return list(session.scalars(select(BudgetClaim).where(
        BudgetClaim.provider == PROVIDER, BudgetClaim.reserved_at >= start, BudgetClaim.reserved_at < end)))


def _usage_totals(claims: list[BudgetClaim]) -> tuple[int, Decimal]:
    costs = [(claim.actual_cost if claim.actual_cost is not None else claim.max_cost) for claim in claims]
    return len(costs), sum((_decimal(cost) for cost in costs), Decimal(0))


def _grant_limits(grant: ProviderBudget) -> dict[str, Any]:
    return {
        'provider': grant.provider, 'currency': grant.currency, 'starts_at': grant.starts_at,
        'ends_at': grant.ends_at, 'max_calls': grant.max_calls, 'daily_calls': grant.daily_calls,
        'max_cost': _decimal(grant.max_cost), 'daily_cost': _decimal(grant.daily_cost),
        'approval_ref': grant.approval_ref,
    }


def _ensure_grant(session: Session, settings: Settings, day: str) -> ProviderBudget:
    """为比赛的日历日登记供应商预算；同一配置幂等，冲突则抛 BudgetError。"""
    start, end = _day_bounds(day)
    ref = settings.forecast_daily_approval_ref.strip()
    policy = budget.ProviderPolicy(
        provider=PROVIDER, currency=settings.forecast_daily_currency, starts_at=start, ends_at=end,
        max_calls=settings.forecast_daily_max_calls, daily_calls=settings.forecast_daily_max_calls,
        max_cost=_decimal(settings.forecast_daily_max_cost), daily_cost=_decimal(settings.forecast_daily_max_cost),
        approved=True, approval_ref=ref)
    grant = budget.authorize_provider(session, policy)
    if grant.stopped_at is not None:
        raise budget.BudgetError('今日模型预算已停用。')
    return grant


def _current_block(session: Session, settings: Settings, day: str) -> tuple[str, str] | None:
    block = daily_invoke.model_block_reason(settings)
    if block:
        return block
    with _lock:
        remembered = _state['grant_errors'].get(day)
    if remembered:
        return remembered
    start, _ = _day_bounds(day)
    grant = session.get(ProviderBudget, (PROVIDER, start))
    if grant is not None and grant.stopped_at is not None:
        return ('grant_stopped', '今日模型预算已停用。')
    return None


def _versions_now(settings: Settings) -> dict:
    try:
        return daily_invoke.build_versions(settings)
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def _resolved_model(settings: Settings) -> str | None:
    try:
        resolved = chat_settings(settings)
    except (ModelSettingsError, OSError, ValueError, KeyError, TypeError):
        return None
    if not resolved.model_configured:
        return None
    name = resolved.model_name.strip()
    return name or None


# ---------------------------------------------------------------------------
# 取数与帧调度
# ---------------------------------------------------------------------------


def _record_refresh(status: str, message: str, *, source: str) -> dict:
    record = {'at': _utcnow().isoformat(), 'status': status, 'message': message, 'source': source}
    with _lock:
        _state['last_refresh'] = record
    return record


def _attempted_refresh(at: datetime) -> None:
    with _lock:
        _state['last_refresh_attempt_at'] = at


def _scheduled_refresh(settings: Settings) -> dict:
    """窗口内定时取数：遵守冷却，失败只记录不改已有快照或上次实际结果。"""
    now = _utcnow()
    cooldown_message = '刚刚已尝试取数，请稍后再试。'
    with _lock:
        last = _state['last_refresh_attempt_at']
        if last is not None and (now - last).total_seconds() < REFRESH_COOLDOWN_SECONDS:
            return {'at': now.isoformat(), 'status': 'cooldown', 'message': cooldown_message, 'source': 'auto'}
    if not _manual_lock.acquire(blocking=False):
        return {'at': now.isoformat(), 'status': 'cooldown', 'message': '盘口正在更新，请等待本次请求结束。',
                'source': 'auto'}
    try:
        attempted_at = _utcnow()
        try:
            board.refresh_board()
        except board.OddsRefreshError as exc:
            if exc.status_code in (409, 429):
                return {'at': attempted_at.isoformat(), 'status': 'cooldown',
                        'message': exc.message or cooldown_message, 'source': 'auto'}
            if exc.status_code != 503:
                _attempted_refresh(attempted_at)
            return _record_refresh('failed', exc.message or '取数服务暂时不可用。', source='auto')
        except Exception:
            _attempted_refresh(attempted_at)
            return _record_refresh('failed', '取数服务暂时不可用。', source='auto')
        _attempted_refresh(attempted_at)
        return _record_refresh('ok', '盘口与赛程快照已更新。', source='auto')
    finally:
        _manual_lock.release()


def refresh(settings: Settings | None = None) -> dict:
    """手动触发一次取数 + tick；内部仍受取数冷却与预算约束。"""
    settings = settings or get_settings()
    if not _manual_lock.acquire(blocking=False):
        raise DailyRefreshError(409, '已有更新任务正在进行，请稍后再试。')
    try:
        attempted_at = _utcnow()
        try:
            board.refresh_board()
        except board.OddsRefreshError as exc:
            status = 'cooldown' if exc.status_code in (409, 429) else 'failed'
            if exc.status_code not in (409, 429, 503):
                _attempted_refresh(attempted_at)
            _record_refresh(status, exc.message or '取数服务暂时不可用。', source='manual')
            code = exc.status_code if isinstance(exc.status_code, int) and 400 <= exc.status_code <= 599 else 503
            raise DailyRefreshError(code, exc.message or '取数服务暂时不可用，请稍后重试。') from None
        except Exception:
            _attempted_refresh(attempted_at)
            _record_refresh('failed', '取数服务暂时不可用。', source='manual')
            raise DailyRefreshError(503, '取数服务暂时不可用，请稍后重试。') from None
        _attempted_refresh(attempted_at)
        record = _record_refresh('ok', '盘口与赛程快照已更新。', source='manual')
        tick = None
        try:
            tick = tick_once(settings=settings, refresh_allowed=False)
        except Exception:
            # 取数成功但 tick 暂未成功时，页面仍显示成功并保留上次 tick 记录。
            tick = None
        return {'ok': True, 'message': '盘口与赛程快照已更新。', 'refreshed': True, 'at': record['at'], 'tick': tick}
    finally:
        _manual_lock.release()


# ---------------------------------------------------------------------------
# 调度 tick 与模型派发
# ---------------------------------------------------------------------------


def _tick_view(report: dict | None) -> dict | None:
    if report is None:
        return None
    return {
        'expired': report.get('expired', 0),
        'registered': report.get('registered', 0),
        'completed': [str(x) for x in report.get('completed', [])],
        'model_ready': [str(x) for x in report.get('model_ready', [])],
        'incomplete': [[str(x[0]), x[1]] if isinstance(x, (tuple, list)) and len(x) == 2 else str(x)
                       for x in report.get('incomplete', [])],
    }


def _ensure_executor(settings: Settings) -> ThreadPoolExecutor:
    with _lock:
        workers = max(1, int(settings.forecast_daily_workers))
        executor = _state.get('executor')
        if executor is None or _state.get('executor_workers') != workers:
            if executor is not None:
                executor.shutdown(wait=False, cancel_futures=True)
            executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='forecast-daily')
            _state['executor'] = executor
            _state['executor_workers'] = workers
        return executor


def _run_task(slot_id: UUID, plan: dict, settings: Settings) -> None:
    try:
        invoke = daily_invoke.make_invoke(settings)
        worker.run_model(
            task_id=plan['task_id'], slot_id=plan['slot_id'], request_id=plan['request_id'],
            provider=plan['provider'], model=plan['model'], stage=plan['stage'], max_cost=plan['max_cost'],
            invoke=invoke, clock=_utcnow)
    except budget.BudgetError as exc:
        code = 'daily_limit' if '超过授权上限' in str(exc) else 'budget_denied'
        _record_skip(slot_id, code, SKIP_MESSAGES[code])
    except Exception:
        _record_skip(slot_id, 'dispatch_error', SKIP_MESSAGES['dispatch_error'])
    finally:
        with _lock:
            _state['inflight'].pop(slot_id, None)


def _plan_call(day: str, settings: Settings, slot_id: UUID) -> tuple[dict | None, tuple[str, str] | None]:
    block = daily_invoke.model_block_reason(settings)
    if block:
        return None, (block[0], _hint(block[1]))
    try:
        with transaction() as session:
            slot = session.get(AnalysisSlot, slot_id, populate_existing=True)
            if slot is None or slot.engine != 'model':
                return None, ('dispatch_error', SKIP_MESSAGES['dispatch_error'])
            if slot.state != 'pending' or slot.offset_minutes != protocol.PRIMARY:
                return None, None
            now = _utcnow()
            if (slot.deadline is None or now > slot.deadline or now < slot.deadline - slots.WINDOW
                    or slot.deadline is None or slot.staged_at is None):
                return None, None
            if not (slot.versions or {}).get('model'):
                return None, ('model_changed', SKIP_MESSAGES['model_changed'])
            try:
                grant = _ensure_grant(session, settings, day)
                limits = _grant_limits(grant)
            except budget.BudgetError:
                return None, ('budget_denied', '每日预算授权不可用或与登记档位不一致，未调用模型；仅显示规则结论。')
            try:
                ceiling = daily_invoke.cost_ceiling(settings, slot.snapshot)
            except daily_invoke.ModelNotConfigured:
                return None, ('budget_denied', '本次调用预估费用无法确认，未调用模型；仅显示规则结论。')
            except Exception:
                return None, ('dispatch_error', SKIP_MESSAGES['dispatch_error'])
            claims = _provider_usage(session, limits['starts_at'], limits['ends_at'])
            used_calls, used_cost = _usage_totals(claims)
            if used_calls >= min(limits['max_calls'], limits['daily_calls']):
                return None, ('daily_limit', SKIP_MESSAGES['daily_limit'])
            if used_cost + ceiling > min(limits['max_cost'], limits['daily_cost']):
                code = 'ceiling_limit' if used_calls == 0 else 'daily_limit'
                return None, (code, SKIP_MESSAGES[code])
            task_id = uuid5(NAMESPACE_URL, f'dog-hunt:daily-task:{slot_id}')
            request_id = uuid5(NAMESPACE_URL, f'dog-hunt:daily-request:{slot_id}')
            policy = budget.TaskPolicy(
                provider=PROVIDER, currency=limits['currency'], starts_at=limits['starts_at'],
                ends_at=limits['ends_at'], max_calls=1, daily_calls=1, max_cost=ceiling, daily_cost=ceiling,
                approved=True, approval_ref=limits['approval_ref'], task_id=task_id,
                model=slot.versions['model'], protocol=protocol.PROTOCOL, book=protocol.BOOK,
                version_hash=slot.version_hash, game_date=date.fromisoformat(day),
                stages=(protocol.PRIMARY,), slot_ids=(slot.id,))
            budget.authorize_task(session, policy)
            return {
                'task_id': task_id, 'request_id': request_id, 'slot_id': slot.id, 'provider': PROVIDER,
                'model': slot.versions['model'], 'stage': protocol.PRIMARY, 'max_cost': ceiling,
            }, None
    except budget.BudgetError:
        return None, ('budget_denied', '每日预算授权不可用或与登记档位不一致，未调用模型；仅显示规则结论。')
    except WagerError:
        return None, ('dispatch_error', SKIP_MESSAGES['dispatch_error'])


def _dispatch_ready(day: str, settings: Settings, ready_ids: list[UUID]) -> tuple[list[str], list[str]]:
    dispatched: list[str] = []
    skipped: list[str] = []
    for raw_id in ready_ids:
        slot_id = raw_id if isinstance(raw_id, UUID) else UUID(str(raw_id))
        with _lock:
            if slot_id in _state['inflight']:
                continue
        block = daily_invoke.model_block_reason(settings)
        if block:
            _record_skip(slot_id, block[0], _hint(block[1]))
            skipped.append(str(slot_id))
            continue
        try:
            plan, skip = _plan_call(day, settings, slot_id)
        except Exception:
            plan, skip = None, ('dispatch_error', SKIP_MESSAGES['dispatch_error'])
        if skip is not None:
            _record_skip(slot_id, skip[0], skip[1])
            skipped.append(str(slot_id))
            continue
        if plan is None:
            continue
        with _lock:
            if slot_id in _state['inflight']:
                continue
            executor = _ensure_executor(settings)
            future: Future = executor.submit(_run_task, slot_id, plan, settings)
            _state['inflight'][slot_id] = future
            _state['futures'].add(future)
            future.add_done_callback(lambda done: _forget_future(done))
        dispatched.append(str(slot_id))
    return dispatched, skipped


def _forget_future(future: Future) -> None:
    with _lock:
        _state['futures'].discard(future)


def wait_idle(timeout: float = 10.0) -> bool:
    """等待已派发的模型调用线程收尾（供测试与关机使用）。"""
    limit = monotonic() + timeout
    while True:
        with _lock:
            futures = list(_state['futures'])
            inflight = bool(_state['inflight'])
        if futures:
            futures_wait(futures, timeout=max(0.0, limit - monotonic()))
        with _lock:
            if not _state['inflight'] and not _state['futures']:
                return True
        if monotonic() >= limit:
            return False


def tick_once(settings: Settings | None = None, *, refresh_allowed: bool = True) -> dict:
    """一次调度：只在进度指针允许的唯一开放日登记、冻结与派发模型档位。"""
    settings = settings or get_settings()
    started = monotonic()
    with _tick_lock:
        now = _utcnow()
        calendar_day = now.astimezone(protocol.ET).date().isoformat()
        with _lock:
            stopping = bool(_state['stopping'])
        if stopping:
            return {'day': calendar_day, 'stopped': True, 'refreshed': False, 'refresh': None, 'tick': None,
                    'dispatched': [], 'skipped': [], 'problem': None, 'at': now.isoformat()}
        result: dict[str, Any] = {'day': None, 'refreshed': False, 'refresh': None, 'tick': None,
                                  'dispatched': [], 'skipped': [], 'problem': None}
        versions = _versions_now(settings)

        inputs: dict | None = None
        input_problem: str | None = None
        input_kind: str | None = None
        schedule: object = None
        report: dict | None = None

        def summarize() -> None:
            finished = _utcnow()
            result['at'] = finished.isoformat()
            report_value = result.get('tick')
            summary = {
                'at': finished.isoformat(), 'day': result.get('day'),
                'ok': progress.get('phase') == 'active' and input_problem is None
                      and result.get('problem') is None and report_value is not None,
                'elapsed_ms': int((monotonic() - started) * 1000), 'refreshed': result['refreshed'],
                'refresh_status': (result['refresh'] or {}).get('status') if result['refresh'] else None,
                'dispatched': len(result['dispatched']), 'skipped': len(result['skipped']),
                'model_ready': len(report['model_ready']) if isinstance(report, dict) else 0,
                'problem': result.get('problem'), 'error': None,
            }
            _set_last_tick(summary)

        def read_inputs() -> None:
            nonlocal inputs, schedule, input_problem, input_kind
            inputs, schedule, input_problem, input_kind = None, None, None, None
            try:
                inputs = local_day.inputs()
                schedule = inputs.get('schedule')
            except WagerError:
                input_problem, input_kind = '预测存储暂时不可用。', 'storage'
            except (AttributeError, ValueError, KeyError, TypeError, OSError):
                input_problem, input_kind = '等待赛程与盘口快照。', 'inputs'

        read_inputs()

        with transaction() as session:
            progress = daily_progress.reconcile(session, schedule, now)
        result['progress'] = progress
        result['day'] = progress.get('active_day')
        if input_problem is not None:
            result['problem'] = input_problem
            summarize()
            return result
        if progress.get('phase') != 'active' or not isinstance(result['day'], str):
            result['tick'] = None
            summarize()
            return result
        day = result['day']

        grant_ok = False
        block = daily_invoke.model_block_reason(settings)
        if block is None:
            try:
                with transaction() as session:
                    grant = _ensure_grant(session, settings, day)
                    _grant_limits(grant)
                grant_ok = True
                with _lock:
                    _state['grant_errors'].pop(day, None)
            except (budget.BudgetError, WagerError, OSError, ValueError, TypeError):
                with _lock:
                    _state['grant_errors'][day] = ('grant_error', GRANT_MESSAGE)
                grant_ok = False
        model_offsets = MODEL_OFFSETS if grant_ok else ()

        def attempt() -> None:
            nonlocal report, input_problem, input_kind
            try:
                if inputs is None:
                    raise ValueError('missing local inputs')
                report = worker.tick(day, inputs, versions=versions, model_offsets=model_offsets, clock=_utcnow,
                                     learning=settings.forecast_learning)
                input_problem, input_kind = None, None
            except WagerError:
                report, input_problem, input_kind = None, '预测存储暂时不可用。', 'storage'
            except (ValueError, KeyError, TypeError, OSError):
                report, input_problem, input_kind = None, '等待赛程与盘口快照。', 'inputs'

        attempt()
        incomplete = bool(report and report.get('incomplete'))
        # 赛程缺失或不可核验时不能证明任何比赛在 65–60 分钟窗口内，不自动取数；
        # 由页面提示并由用户手动刷新恢复，避免整天重复消耗盘口额度。
        if refresh_allowed and incomplete:
            result['refresh'] = _scheduled_refresh(settings)
            if result['refresh'].get('status') == 'ok':
                result['refreshed'] = True
                previous_schedule = schedule
                read_inputs()
                if not input_problem and schedule != previous_schedule:
                    with transaction() as session:
                        progress = daily_progress.reconcile(session, schedule, _utcnow())
                    result['progress'] = progress
                    result['day'] = progress.get('active_day')
                if input_problem or result['day'] != day:
                    report = None
                else:
                    attempt()
        result['problem'] = input_problem
        result['tick'] = _tick_view(report)

        dispatched: list[str] = []
        skipped: list[str] = []
        if report and report.get('model_ready'):
            dispatched, skipped = _dispatch_ready(day, settings, list(report['model_ready']))
        result['dispatched'] = dispatched
        result['skipped'] = skipped

        summarize()
        return result


# ---------------------------------------------------------------------------
# 今日视图
# ---------------------------------------------------------------------------


def _market_side_label(side: str | None) -> str | None:
    return _SIDE_LABELS.get(side) if side else None


def _market_view(prediction: Prediction | None) -> dict | None:
    if prediction is None:
        return None
    decision = prediction.decision if prediction.decision in _DECISION_LABELS else 'unrecognized'
    side = prediction.side if prediction.side in _SIDE_LABELS else None
    line = float(prediction.line) if prediction.line is not None else None
    line_display = None
    if decision in ('lean', 'recommend') and side in _SIDE_LABELS and line is not None:
        if prediction.market == 'spread':
            line_display = f'{_SIDE_LABELS[side]} {line:+g}'
        elif prediction.market == 'total':
            line_display = f'{_SIDE_LABELS[side]} {line:g}'
    confidence = prediction.confidence if isinstance(prediction.confidence, str) and prediction.confidence else None
    confidence_label = confidence if confidence in ('高', '中', '低') else None
    exclusion = prediction.exclusion
    return {
        'decision': decision, 'decision_label': _DECISION_LABELS[decision],
        'side': side, 'side_label': _market_side_label(side), 'line': line, 'line_display': line_display,
        'book': prediction.book, 'confidence': confidence, 'confidence_label': confidence_label,
        'probability': float(prediction.probability) if prediction.probability is not None else None,
        'estimate': float(prediction.estimate) if prediction.estimate is not None else None,
        'eligible': bool(prediction.eligible), 'exclusion': exclusion,
        'exclusion_label': _EXCLUSION_LABELS.get(exclusion, exclusion) if exclusion else None,
    }


def _markets(predictions: dict[str, Prediction]) -> dict:
    return {'spread': _market_view(predictions.get('spread')), 'total': _market_view(predictions.get('total'))}


def _rules_view(program: AnalysisSlot | None, run: AnalysisRun | None, now: datetime,
                program_predictions: dict[str, Prediction], *, plan_row: dict | None) -> dict:
    status, label, message = 'waiting', '等待取数', None
    if program is None:
        analyze_at = _plan_analyze_at(plan_row)
        if plan_row is None:
            status, label = 'waiting', '等待取数'
        elif analyze_at is None:
            status, label, message = 'waiting', '等待取数', '开赛时间尚未确认，等待赛程更新。'
        elif now > analyze_at:
            status, label, message = 'not_generated', '未生成', '已过分析截止时间，未生成本场预测。'
        elif now < analyze_at - slots.WINDOW:
            status, label, message = 'waiting', '等待取数', '等待后台登记分析档位。'
        else:
            status, label, message = 'analyzing', '分析中', '分析档位开放，等待登记并冻结快照。'
    elif program.state == 'pending':
        if program.deadline is None:
            status, label, message = 'waiting', '等待取数', '开赛时间尚未确认，等待赛程更新。'
        elif now > program.deadline:
            status, label, message = 'not_generated', '未生成', '已过分析截止时间，未生成本场预测。'
        elif now < program.deadline - slots.WINDOW:
            status, label, message = 'waiting', '等待取数', '等待分析档位窗口（开赛前约 65–60 分钟）。'
        elif program.staged_at is None:
            status, label, message = 'analyzing', '分析中', '分析档位开放，等待取数与冻结快照。'
        else:
            status, label, message = 'analyzing', '分析中', '规则引擎计算中。'
    elif program.state in ('locked', 'late') or program.run_id is not None:
        if run is not None and run.outcome != 'done':
            status, label, message = 'failed', '失败', '规则引擎未能完成本场预测。'
        else:
            status, label, message = 'completed', '已完成', None
    elif program.state == 'missing':
        if program.reason == 'unknown_start':
            status, label, message = 'waiting', '等待取数', '开赛时间尚未确认，等待赛程更新。'
        else:
            status, label, message = 'not_generated', '未生成', '已过分析截止时间，未生成本场预测。'
    elif program.state == 'superseded':
        status, label, message = 'not_generated', '未生成', '赛程已变更，原分析档位失效。'
    elif program.state == 'disabled':
        status, label, message = 'not_generated', '未生成', '本场规则引擎未启用。'
    elif program.state == 'failed':
        status, label, message = 'failed', '失败', '规则引擎计算失败。'
    has_run = run is not None and run.outcome == 'done'
    return {
        'status': status, 'label': label, 'message': message, 'reason': program.reason if program else None,
        'markets': _markets(program_predictions) if has_run else {'spread': None, 'total': None},
        'generated_at': _iso(run.ended_at) if has_run else None,
        'message_for_game': message,
    }


def _ai_view(slot: AnalysisSlot | None, run: AnalysisRun | None, claim: BudgetClaim | None,
             skip: dict | None, block: tuple[str, str] | None, now: datetime, versions: dict,
             model_predictions: dict[str, Prediction]) -> dict:
    state, message = 'waiting', None
    if run is not None:
        if run.outcome == 'done':
            late = slot is not None and (slot.state == 'late' or (
                slot.deadline is not None and run.ended_at is not None and _utc(run.ended_at) > _utc(slot.deadline)))
            if late:
                state, message = 'late', 'AI 分析晚于截止时间，未计入有效预测；仅规则结论计入统计。'
            else:
                state, message = 'done', None
        elif run.outcome == 'timeout':
            state, message = 'timeout', 'AI 调用超时，未生成有效分析；仅规则结论计入统计。'
        else:
            state, message = 'failed', 'AI 调用失败，未生成有效分析；仅规则结论计入统计。'
    elif claim is not None and claim.state == 'reserved':
        if slot is not None and slot.deadline is not None and now > slot.deadline:
            state, message = 'missed', 'AI 未在截止前完成，未计入有效预测；仅规则结论计入统计。'
        else:
            state, message = 'pending', 'AI 分析中，等待模型返回。'
    elif block is not None:
        code, text = block
        state = _SKIP_STATES.get(code, 'disabled')
        message = _hint(text)
    elif claim is not None and claim.state in ('timeout', 'failed'):
        if claim.state == 'timeout':
            state, message = 'timeout', 'AI 调用超时，未生成有效分析；仅规则结论计入统计。'
        else:
            state, message = 'failed', 'AI 调用失败，未生成有效分析；仅规则结论计入统计。'
    elif skip is not None:
        state = _SKIP_STATES.get(str(skip.get('code')), 'unavailable')
        message = skip.get('message') or _hint(SKIP_MESSAGES['budget_denied'])
    elif slot is None:
        state, message = 'waiting', '等待后台登记 AI 分析档位。'
    elif slot.state == 'disabled':
        state, message = 'disabled', '本场登记时未启用 AI 分析，仅显示规则结论。'
    elif slot.state == 'missing':
        state = 'missed'
        message = ('开赛时间尚未确认，未调用模型；仅规则结论计入统计。' if slot.reason == 'unknown_start'
                   else '已过 AI 分析截止时间，未调用模型；仅规则结论计入统计。')
    elif slot.state == 'failed':
        state, message = 'failed', 'AI 调用失败，未生成有效分析；仅规则结论计入统计。'
    elif slot.state == 'late':
        state, message = 'late', 'AI 分析晚于截止时间，未计入有效预测；仅规则结论计入统计。'
    elif slot.state == 'superseded':
        state, message = 'missed', '赛程已变更，原 AI 档位失效。'
    elif slot.state == 'locked':
        state, message = 'failed', 'AI 未能生成有效分析；仅规则结论计入统计。'
    elif slot.state == 'pending':
        if slot.deadline is None:
            state, message = 'missed', '开赛时间尚未确认，未调用模型；仅规则结论计入统计。'
        elif now > slot.deadline:
            state, message = 'missed', '已过 AI 分析截止时间，未调用模型；仅规则结论计入统计。'
        elif slot.staged_at is None:
            state, message = 'waiting', '等待分析档位窗口与冻结快照。'
        else:
            state, message = 'pending', 'AI 分析即将开始。'
    else:
        state, message = 'unavailable', 'AI 分析暂不可用；仅规则结论计入统计。'

    source = slot.versions if slot is not None and slot.versions else versions
    knowledge = source.get('knowledge') if isinstance(source, dict) else None
    has_run = run is not None and run.outcome == 'done'
    enabled = block is None
    return {
        'state': state, 'state_label': _STATE_LABELS.get(state, '未生成'), 'message': message,
        'will_use_ai': state in ('waiting', 'pending'), 'enabled': enabled,
        'ready': enabled and state in ('waiting', 'pending'),
        'blocked_reason': block[0] if block else None, 'blocked_message': _hint(block[1]) if block else None,
        'generated_at': _iso(run.ended_at) if has_run else None, 'outcome': run.outcome if run else None,
        'model': (source.get('model') or None) if isinstance(source, dict) else None,
        'prompt_version': source.get('prompt_version') if isinstance(source, dict) else None,
        'prompt_sha256': source.get('prompt_sha256') if isinstance(source, dict) else None,
        'knowledge': knowledge if isinstance(knowledge, dict) else None,
        'answer': run.reply if has_run and run is not None else None,
        'markets': _markets(model_predictions) if has_run else {'spread': None, 'total': None},
    }


def _plan_analyze_at(plan_row: dict | None) -> datetime | None:
    if not plan_row:
        return None
    stamp = (plan_row.get('targets_utc') or {}).get(str(protocol.PRIMARY))
    if stamp:
        try:
            return datetime.fromisoformat(str(stamp).replace('Z', '+00:00')).astimezone(UTC)
        except ValueError:
            return None
    start = plan_row.get('start_utc')
    if not start:
        return None
    try:
        return (datetime.fromisoformat(str(start).replace('Z', '+00:00')).astimezone(UTC)
                - timedelta(minutes=protocol.PRIMARY))
    except ValueError:
        return None


def _codes(name: str, fallback: str | None) -> str:
    if fallback:
        return fallback
    return TEAM_CODE.get(name, name[:3].upper() if isinstance(name, str) else '')


def _team_code(code: str | None) -> str:
    return code or ''


def _today_payload(session: Session, day: str, now: datetime, settings: Settings, versions: dict) -> dict:
    d = date.fromisoformat(day)
    plan: dict | None = None
    plan_error = False
    try:
        schedule = load_schedule()
        if schedule:
            plan = protocol.plan(day, schedule)
    except (ValueError, KeyError, TypeError, OSError):
        plan, plan_error = None, True
    plan_rows: dict[int, dict] = {}
    if plan is not None:
        plan_rows = {int(row['game_id']): row for row in plan.get('games', []) if isinstance(row.get('game_id'), int)}

    records = list(session.execute(
        select(GameRevision, Game).join(Game, Game.id == GameRevision.game_id).where(
            GameRevision.game_date == d, Game.current_revision == GameRevision.revision)).all())
    game_ids = [game.id for _, game in records]
    by_game: dict[UUID, GameRevision] = {game.id: revision for revision, game in records}

    aliases: dict[UUID, str] = {}
    if game_ids:
        for source_id, game_id in session.execute(select(GameAlias.source_id, GameAlias.game_id).where(
                GameAlias.source == 'bdl', GameAlias.game_id.in_(game_ids))).all():
            aliases[game_id] = str(source_id)

    latest: dict[UUID, tuple[AnalysisSlot, AnalysisSlot | None]] = {}
    latest_key: dict[UUID, tuple[int, datetime, str]] = {}
    if game_ids:
        rows = list(session.scalars(select(AnalysisSlot).where(
            AnalysisSlot.game_id.in_(game_ids), AnalysisSlot.protocol == protocol.PROTOCOL,
            AnalysisSlot.offset_minutes == protocol.PRIMARY)))
        grouped: dict[tuple[UUID, str, datetime], dict[str, AnalysisSlot]] = {}
        for slot in rows:
            grouped.setdefault((slot.game_id, slot.version_hash, slot.registered_at), {})[slot.engine] = slot
        for (game_id, version_hash, registered_at), pair in grouped.items():
            program = pair.get('program')
            if program is None:
                continue
            revision = by_game.get(game_id)
            current_revision = revision is not None and program.game_revision == revision.revision
            committed = (program.locked_at is not None or program.run_id is not None
                         or program.state in ('locked', 'late'))
            # 当前赛程修订里已完成/锁定的结论优先于之后因版本指纹变化登记的新档位；
            # 新修订即使尚未产出也优先于旧修订，其余保持按登记时间与版本取最新。
            tier = 2 if current_revision and committed else 1 if current_revision else 0
            key = (tier, registered_at, version_hash)
            current_key = latest_key.get(game_id)
            if current_key is None or key > current_key:
                latest_key[game_id] = key
                latest[game_id] = (program, pair.get('model'))

    program_slots = [pair[0] for pair in latest.values()]
    model_slots = [pair[1] for pair in latest.values() if pair[1] is not None]
    run_ids = [slot.run_id for slot in [*program_slots, *model_slots] if slot.run_id is not None]
    runs: dict[UUID, AnalysisRun] = {}
    if run_ids:
        for run in session.scalars(select(AnalysisRun).where(AnalysisRun.id.in_(run_ids))):
            runs[run.id] = run
    pred_rows = []
    if run_ids:
        pred_rows = list(session.scalars(select(Prediction).where(
            Prediction.run_id.in_(run_ids), Prediction.engine.in_(('program', 'model')),
            Prediction.market.in_(('spread', 'total')))))
    preds: dict[tuple[UUID, str, str], Prediction] = {}
    for row in pred_rows:
        preds.setdefault((row.run_id, row.engine, row.market), row)
    claims: dict[UUID, BudgetClaim] = {}
    if model_slots:
        for claim in session.scalars(select(BudgetClaim).where(BudgetClaim.slot_id.in_([s.id for s in model_slots]))):
            claims[claim.slot_id] = claim

    block = _current_block(session, settings, day)
    with _lock:
        skips = {key: dict(value) for key, value in _state['skips'].items()}

    # 以比赛对应的 bdl 来源编号为键：DB 记录优先，计划补充尚未登记或尚未落库的场次。
    db_by_source: dict[str, tuple[GameRevision, UUID]] = {}
    for game_id, revision in by_game.items():
        source_id = aliases.get(game_id) or str(game_id)
        db_by_source[source_id] = (revision, game_id)

    games: list[dict] = []
    seen_sources: set[str] = set()
    ordered: list[tuple[int, dict | None, tuple[GameRevision, UUID] | None, int | None, str]] = []
    for plan_id in sorted(plan_rows, key=lambda key: str(plan_rows[key].get('start_utc') or '9999')):
        row = plan_rows[plan_id]
        source_id = str(plan_id)
        db_entry = db_by_source.get(source_id)
        if db_entry is not None:
            seen_sources.add(source_id)
        ordered.append((plan_id, row, db_entry, plan_id, source_id))
    for source_id, db_entry in db_by_source.items():
        if source_id not in seen_sources:
            ordered.append((0, None, db_entry, None, source_id))

    for fallback_id, plan_row, db_entry, plan_game_id, source_id in ordered:
        revision, game_id = (db_entry if db_entry is not None else (None, None))
        if plan_row is not None:
            home_full = str(plan_row.get('home') or '')
            away_full = str(plan_row.get('away') or '')
            start_utc = plan_row.get('start_utc')
            start = _plan_start(plan_row)
            analyze_at = _plan_analyze_at(plan_row)
        else:
            assert revision is not None and game_id is not None
            home_full = TEAM_BY_ABBR.get(revision.home_team, revision.home_team)
            away_full = TEAM_BY_ABBR.get(revision.away_team, revision.away_team)
            start = _utc(revision.commence_time) if revision.commence_time is not None else None
            start_utc = start.isoformat() if start is not None else None
            analyze_at = start - timedelta(minutes=protocol.PRIMARY) if start is not None else None
        home_code = TEAM_CODE.get(home_full, revision.home_team if revision is not None else home_full[:3].upper())
        away_code = TEAM_CODE.get(away_full, revision.away_team if revision is not None else away_full[:3].upper())
        pair = latest.get(game_id) if game_id is not None else None
        program_slot, model_slot = pair if pair is not None else (None, None)
        program_run = runs.get(program_slot.run_id) if program_slot is not None and program_slot.run_id else None
        model_run = runs.get(model_slot.run_id) if model_slot is not None and model_slot.run_id else None
        program_preds = {market: preds[(program_run.id, 'program', market)] for market in ('spread', 'total')
                         if program_run is not None and (program_run.id, 'program', market) in preds}
        model_preds = {market: preds[(model_run.id, 'model', market)] for market in ('spread', 'total')
                       if model_run is not None and (model_run.id, 'model', market) in preds}
        rules = _rules_view(program_slot, program_run, now, program_preds, plan_row=plan_row)
        claim = claims.get(model_slot.id) if model_slot is not None else None
        skip = skips.get(model_slot.id) if model_slot is not None else None
        ai = _ai_view(model_slot, model_run, claim, skip, block, now, versions, model_preds)
        rules_message = rules['message']
        markets = list(rules['markets'].values()) + list(ai['markets'].values())
        has_eligible = any(row is not None and row['eligible'] for row in markets)
        stamps: list[datetime] = []
        for item in (program_slot, model_slot):
            if item is not None:
                stamps.extend(value for value in (item.locked_at, item.staged_at, item.registered_at) if value is not None)
        for run_item in (program_run, model_run):
            if run_item is not None and run_item.ended_at is not None:
                stamps.append(run_item.ended_at)
        updated_at = max((_utc(value) for value in stamps), default=None)
        generated_candidates = [value for value in (rules['generated_at'], ai['generated_at']) if value]
        generated_at = max(generated_candidates) if generated_candidates else None
        event_id = None
        if program_run is not None and program_slot is not None:
            first = next(iter(program_preds.values()), None)
            event_id = first.event_id if first is not None else None
        elif model_run is not None:
            first = next(iter(model_preds.values()), None)
            event_id = first.event_id if first is not None else None
        games.append({
            'source_id': int(plan_game_id) if plan_game_id is not None else
            (int(source_id) if source_id.isdigit() else source_id),
            'event_id': event_id, 'game_id': str(game_id) if game_id is not None else None,
            'home': home_full, 'away': away_full, 'home_code': home_code, 'away_code': away_code,
            'commence_time': start_utc, 'analyze_at': _iso(analyze_at),
            'status': rules['status'], 'status_label': rules['label'], 'message': rules_message,
            'reason': program_slot.reason if program_slot is not None else None,
            'rules': rules, 'ai': ai, 'generated_at': generated_at,
            'updated_at': _iso(updated_at) if updated_at is not None else None,
            'has_eligible': has_eligible,
        })

    if plan is None and not games:
        message = '该比赛日的赛程尚未取到，等待后台取数后再查看。'
    elif not games:
        message = '该比赛日没有安排比赛。'
    elif plan is None:
        message = '该比赛日的赛程快照暂不可用，仅显示已落库的预测。'
    elif plan_error:
        message = '该比赛日的赛程尚未取到，等待后台取数后再查看。'
    else:
        message = None
    return {
        'day': day, 'timezone': 'America/New_York', 'timezone_label': '美东时间', 'now': now.isoformat(),
        'is_today': day == now.astimezone(protocol.ET).date().isoformat(), 'schedule_available': plan is not None,
        'games': games, 'message': message,
    }


def _waiting_payload(progress: dict, now: datetime) -> dict:
    return {
        'day': None, 'timezone': 'America/New_York', 'timezone_label': '美东时间', 'now': now.isoformat(),
        'is_today': False, 'schedule_available': False, 'games': [],
        'message': progress.get('message') or '尚未开放新的预测日，等待后台核实赛程。',
        'progress': deepcopy(progress),
    }


def _read_progress(session: Session, now: datetime) -> dict:
    """Read the pointer; initialize it once when this deployment has no row yet."""
    progress = daily_progress.read(session, now)
    if progress.get('waiting_reason') == 'not_reconciled':
        try:
            schedule = load_schedule()
        except (ValueError, KeyError, TypeError, OSError):
            schedule = None
        progress = daily_progress.reconcile(session, schedule, now)
    return progress


def _plan_start(plan_row: dict | None) -> datetime | None:
    if not plan_row or not plan_row.get('start_utc'):
        return None
    try:
        return datetime.fromisoformat(str(plan_row['start_utc']).replace('Z', '+00:00')).astimezone(UTC)
    except ValueError:
        return None


def today(day: str | None = None, *, settings: Settings | None = None, now: datetime | None = None) -> dict:
    settings = settings or get_settings()
    now = _utc(now or _utcnow())
    target = checked_day(day) if day is not None else None
    versions = _versions_now(settings)
    with transaction() as session:
        progress = _read_progress(session, now)
        active = progress.get('active_day')
        if target is not None and target != active:
            raise InactiveDayError()
        if not isinstance(active, str) or progress.get('phase') != 'active':
            return _waiting_payload(progress, now)
        payload = _today_payload(session, active, now, settings, versions)
        payload['progress'] = deepcopy(progress)
        return payload


def status(*, settings: Settings | None = None, now: datetime | None = None) -> dict:
    settings = settings or get_settings()
    now = _utc(now or _utcnow())
    calendar_day = now.astimezone(protocol.ET).date().isoformat()
    versions = _versions_now(settings)
    with transaction() as session:
        progress = _read_progress(session, now)
        active = progress.get('active_day')
        day = active if isinstance(active, str) and progress.get('phase') == 'active' else None
        payload = (_today_payload(session, day, now, settings, versions) if day is not None
                   else {'games': []})
        budget_day = day or calendar_day
        block = _current_block(session, settings, budget_day)
        start, end = _day_bounds(budget_day)
        claims = _provider_usage(session, start, end)
        used_calls, used_cost = _usage_totals(claims)
    max_calls = settings.forecast_daily_max_calls
    max_cost = _decimal(settings.forecast_daily_max_cost)
    remaining_calls = max(0, max_calls - used_calls)
    remaining_cost = max(Decimal(0), max_cost - used_cost)
    counts = {'planned': len(payload['games']), 'total': len(payload['games']), 'completed': 0, 'waiting': 0,
              'analyzing': 0, 'not_generated': 0, 'failed': 0,
              'ai_done': 0, 'ai_failed': 0, 'ai_pending': 0, 'ai_disabled': 0, 'ai_missed': 0, 'ai_late': 0}
    for game in payload['games']:
        if game['status'] in counts:
            counts[game['status']] += 1
        ai_state = game['ai']['state']
        bucket = {'done': 'ai_done', 'timeout': 'ai_failed', 'failed': 'ai_failed', 'waiting': 'ai_pending',
                  'pending': 'ai_pending', 'disabled': 'ai_disabled', 'limit': 'ai_disabled',
                  'unavailable': 'ai_disabled', 'missed': 'ai_missed', 'late': 'ai_late'}.get(ai_state)
        if bucket:
            counts[bucket] += 1
    with _lock:
        last_tick = deepcopy(_state['last_tick'])
        last_refresh = deepcopy(_state['last_refresh'])
        running = bool(_state['scheduler_running'])
    model = {
        'enabled': block is None, 'blocked_reason': block[0] if block else None,
        'blocked_message': _hint(block[1]) if block else None, 'provider': PROVIDER,
        'model': versions.get('model') or _resolved_model(settings), 'currency': settings.forecast_daily_currency,
        'max_calls': max_calls, 'max_cost': _money(max_cost), 'used_calls': used_calls,
        'used_cost': _money(used_cost), 'remaining_calls': remaining_calls, 'remaining_cost': _money(remaining_cost),
        'limit_reached': used_calls >= max_calls or used_cost >= max_cost,
        'approval_ref_set': bool(settings.forecast_daily_approval_ref.strip()),
    }
    return {
        'now': now.isoformat(), 'timezone': 'America/New_York',
        'day': day, 'progress': deepcopy(progress),
        'scheduler': {'enabled': bool(settings.forecast_daily_auto), 'running': running,
                      'interval_seconds': settings.forecast_daily_interval_seconds},
        'last_tick': last_tick, 'last_refresh': last_refresh, 'model': model, 'today': counts,
    }
