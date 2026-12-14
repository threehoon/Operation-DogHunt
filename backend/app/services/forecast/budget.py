"""No implicit grants or network calls. Commit the reservation before dispatch.

The caller supplies the trusted worker clock. All writes share the archive's
transaction lock, including absent request IDs and provider-wide spend checks.
"""
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.forecast import Game, GameRevision
from app.models.forecast_budget import BudgetClaim, ProviderBudget, TaskBudget
from app.models.slots import AnalysisSlot
from app.services.forecast import protocol
from app.services.forecast.archive import _digest, _lock_archive
from app.services.strategy_lab.capture import WINDOW


class BudgetError(ValueError):
    """Denied before dispatch, or conflicting settlement."""


@dataclass(frozen=True, kw_only=True)
class ProviderPolicy:
    provider: str
    currency: str
    starts_at: datetime
    ends_at: datetime
    max_calls: int
    daily_calls: int
    max_cost: Decimal
    daily_cost: Decimal
    approved: bool
    approval_ref: str


@dataclass(frozen=True, kw_only=True)
class TaskPolicy(ProviderPolicy):
    task_id: UUID
    model: str
    protocol: str
    book: str
    version_hash: str
    game_date: date
    stages: tuple[int, ...]
    slot_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class Receipt:
    request_id: UUID
    dispatch: bool
    state: str
    snapshot_hash: str
    deadline: datetime


def _time(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise BudgetError('须提供带时区的时间。')
    return value.astimezone(UTC)


def _cost(value: Decimal) -> Decimal:
    if (not isinstance(value, Decimal) or not value.is_finite() or not 0 <= value < 10**8
            or value.as_tuple().exponent < -6):
        raise BudgetError('费用未知、超出范围或精度超过六位。')
    return value


def _limits(policy: ProviderPolicy) -> dict:
    start, end = _time(policy.starts_at), _time(policy.ends_at)
    if (policy.approved is not True or not isinstance(policy.approval_ref, str)
            or not 0 < len(policy.approval_ref.strip()) <= 160 or len(policy.approval_ref) > 160
            or not isinstance(policy.provider, str) or not re.fullmatch('[a-z0-9._-]{1,80}', policy.provider)
            or not isinstance(policy.currency, str) or not re.fullmatch('[A-Z]{3}', policy.currency)
            or start >= end or any(type(n) is not int or not 0 < n < 2**31
                                   for n in (policy.max_calls, policy.daily_calls))):
        raise BudgetError('须明确批准供应商、有效期、币种、次数和费用上限。')
    return dict(provider=policy.provider, currency=policy.currency, starts_at=start, ends_at=end,
                max_calls=policy.max_calls, daily_calls=policy.daily_calls, max_cost=_cost(policy.max_cost),
                daily_cost=_cost(policy.daily_cost), approval_ref=policy.approval_ref)


def _save(session, table, key, fields):
    row = session.get(table, key, populate_existing=True)
    if row is not None:
        if any(getattr(row, k) != v for k, v in fields.items()):
            raise BudgetError('已登记授权不可变更。')
        return row
    row = table(**fields)
    session.add(row)
    session.flush()
    return row


def authorize_provider(session: Session, policy: ProviderPolicy) -> ProviderBudget:
    fields = _limits(policy)
    _lock_archive(session)
    grants = select(ProviderBudget).filter_by(provider=policy.provider)
    for grant in session.scalars(grants):
        if (grant.currency != policy.currency or (grant.starts_at != fields['starts_at']
                and grant.starts_at < fields['ends_at'] and fields['starts_at'] < grant.ends_at)):
            raise BudgetError('同一供应商的币种必须一致，授权时段不得重叠。')
    return _save(session, ProviderBudget, (policy.provider, fields['starts_at']), fields)


def _slot_matches(session, task, slot):
    if (not slot or slot.engine != 'model' or slot.offset_minutes not in task.stages
            or slot.protocol != task.protocol or slot.book != task.book or slot.version_hash != task.version_hash
            or _digest(slot.versions) != task.version_hash or slot.versions.get('model') != task.model):
        return False
    revision = session.get(GameRevision, (slot.game_id, slot.game_revision))
    return revision.game_date == task.game_date


def authorize_task(session: Session, policy: TaskPolicy) -> TaskBudget:
    fields = _limits(policy)
    if (not isinstance(policy.task_id, UUID) or not isinstance(policy.model, str)
            or not policy.model.strip() or len(policy.model) > 160 or policy.protocol != protocol.PROTOCOL
            or policy.book != protocol.BOOK or type(policy.game_date) is not date or not policy.slot_ids
            or not policy.stages or any(type(m) is not int or m not in protocol.OFFSETS for m in policy.stages)
            or not all(isinstance(i, UUID) for i in policy.slot_ids)):
        raise BudgetError('任务授权缺少日常协议、版本、模型、比赛日或档位。')
    _lock_archive(session)
    grant = session.scalar(select(ProviderBudget).where(
        ProviderBudget.provider == policy.provider, ProviderBudget.currency == policy.currency,
        ProviderBudget.starts_at <= fields['starts_at'], ProviderBudget.ends_at >= fields['ends_at'],
        ProviderBudget.stopped_at.is_(None)))
    if not grant:
        raise BudgetError('没有覆盖此任务的供应商授权。')
    for key in policy.slot_ids:
        if not _slot_matches(session, policy, session.get(AnalysisSlot, key, populate_existing=True)):
            raise BudgetError('任务授权与登记档位不符。')
    fields.update(task_id=policy.task_id, provider_start=grant.starts_at, model=policy.model,
                  protocol=policy.protocol, book=policy.book, version_hash=policy.version_hash,
                  game_date=policy.game_date, stages=sorted(set(policy.stages)),
                  slot_ids=sorted(set(map(str, policy.slot_ids))))
    return _save(session, TaskBudget, policy.task_id, fields)


def _allow(policy, claims, now, ceiling):
    if policy.stopped_at or not policy.starts_at <= now < policy.ends_at:
        raise BudgetError('授权未生效、已过期或已停用。')
    # A timeout or crash cannot prove the provider charged zero. Keep the ceiling.
    used = [r.actual_cost if r.actual_cost is not None else r.max_cost for r in claims]
    day = now.astimezone(protocol.ET).date()
    today = [v for r, v in zip(claims, used, strict=True) if r.reserved_at.astimezone(protocol.ET).date() == day]
    if (len(used) >= policy.max_calls or len(today) >= policy.daily_calls
            or sum(used) + ceiling > policy.max_cost or sum(today) + ceiling > policy.daily_cost):
        raise BudgetError('调用次数或费用超过授权上限。')


def reserve(session: Session, *, task_id: UUID, slot_id: UUID, request_id: UUID, provider: str,
            model: str, stage: int, max_cost: Decimal, now: datetime) -> Receipt:
    now, ceiling = _time(now), _cost(max_cost)
    if type(stage) is not int or not all(isinstance(key, UUID) for key in (task_id, slot_id, request_id)):
        raise BudgetError('无效的领取编号或档位。')
    _lock_archive(session)
    fields = dict(task_id=task_id, slot_id=slot_id, request_id=request_id, provider=provider,
                  model=model, stage=stage, max_cost=ceiling)
    previous = session.scalar(select(BudgetClaim).where(
        (BudgetClaim.request_id == request_id) | (BudgetClaim.slot_id == slot_id)).execution_options(populate_existing=True))
    if previous:
        if any(getattr(previous, key) != value for key, value in fields.items()):
            raise BudgetError('该请求或时点已被其他任务领取。')
        return Receipt(request_id, False, previous.state, previous.snapshot_hash, previous.deadline)
    task = session.get(TaskBudget, task_id, populate_existing=True)
    slot = session.get(AnalysisSlot, slot_id, populate_existing=True)
    if (not task or provider != task.provider or model != task.model or str(slot_id) not in task.slot_ids
            or not _slot_matches(session, task, slot) or stage != slot.offset_minutes
            or slot.state != 'pending' or not slot.staged_at or not slot.snapshot
            or not slot.deadline - WINDOW <= slot.staged_at <= now <= slot.deadline
            or _digest(slot.snapshot) != slot.snapshot_hash or not slot.versions.get('prompt')
            or session.get(Game, slot.game_id, populate_existing=True).current_revision != slot.game_revision):
        raise BudgetError('未获授权、未及时冻结或赛程已变更。')
    grant = session.get(ProviderBudget, (provider, task.provider_start), populate_existing=True)
    if not grant or grant.currency != task.currency:
        raise BudgetError('供应商授权缺失。')
    claims = list(session.scalars(select(BudgetClaim).where(
        BudgetClaim.provider == provider, BudgetClaim.reserved_at >= grant.starts_at,
        BudgetClaim.reserved_at < grant.ends_at).execution_options(populate_existing=True)))
    _allow(grant, claims, now, ceiling)
    _allow(task, [r for r in claims if r.task_id == task_id], now, ceiling)
    row = BudgetClaim(**fields, reserved_at=now, state='reserved', snapshot_hash=slot.snapshot_hash,
                      deadline=min(slot.deadline, min(task.ends_at, grant.ends_at) - timedelta(microseconds=1)))
    session.add(row)
    session.flush()
    return Receipt(request_id, True, row.state, row.snapshot_hash, row.deadline)


def _stop(session, table, key, now):
    _lock_archive(session)
    row = session.get(table, key, populate_existing=True)
    if not row:
        raise BudgetError('找不到该授权。')
    if row.stopped_at is None:
        row.stopped_at = _time(now)
        session.flush()
    return row


def stop_provider(session: Session, provider: str, starts_at: datetime | None = None, *, now: datetime) -> ProviderBudget:
    if starts_at is None:
        _lock_archive(session)
        starts_at = session.scalar(select(ProviderBudget.starts_at).where(
            ProviderBudget.provider == provider, ProviderBudget.starts_at <= _time(now), ProviderBudget.ends_at > _time(now)))
        if starts_at is None:
            raise BudgetError('没有覆盖当前时间的授权。')
    return _stop(session, ProviderBudget, (provider, _time(starts_at)), now)


def stop_task(session: Session, task_id: UUID, *, now: datetime) -> TaskBudget:
    return _stop(session, TaskBudget, task_id, now)


def settle(session: Session, *, task_id: UUID, request_id: UUID, actual_cost: Decimal | None,
           outcome: str, now: datetime) -> BudgetClaim:
    now = _time(now)
    if actual_cost is not None:
        _cost(actual_cost)
    _lock_archive(session)
    row = session.get(BudgetClaim, request_id, populate_existing=True)
    if (not row or row.task_id != task_id or now < row.reserved_at
            or outcome not in ('success', 'timeout', 'failed')):
        raise BudgetError('核销参数与原预留不符。')
    if row.state != 'reserved':
        if row.state != outcome or row.actual_cost != actual_cost:
            raise BudgetError('核销结果不可覆盖。')
        return row
    row.state, row.actual_cost, row.settled_at = outcome, actual_cost, now
    session.flush()
    if actual_cost is not None and actual_cost > row.max_cost:
        task = stop_task(session, task_id, now=now)
        stop_provider(session, row.provider, task.provider_start, now=now)
    return row
