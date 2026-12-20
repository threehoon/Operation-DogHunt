"""Single-attempt daily dispatch. No scheduler, default provider or network fallback."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.models.slots import AnalysisSlot
from app.models.forecast_budget import BudgetClaim, ProviderBudget, TaskBudget
from app.services.forecast import archive, autonomous, budget, pregame, protocol, slots
from app.services.strategy_lab import capture as rules
from app.services.wagers import transaction


@dataclass(frozen=True)
class Answer:
    reply: str
    cost: Decimal | None


def _clock():
    return datetime.now(UTC)


def _awaiting_report(snapshots, evidence, now, deadline, poll_seconds):
    # 盘口先返回，伤病更新在后台。仅在下轮仍有足够时间冻结时让出一次轮询。
    started = snapshots.get('injuries_pending_since')
    if not started or not poll_seconds:
        return False
    reserve = poll_seconds + 90
    quotes = evidence['quotes'][protocol.BOOK]
    if ((deadline-now).total_seconds() <= reserve or
            any(quotes[k]['age_seconds'] + reserve >= rules.STALE_SECONDS for k in rules.MARKETS)):
        return False
    try:
        elapsed = now - rules.moment(started)
    except (ValueError, TypeError):
        return False
    return timedelta() <= elapsed < timedelta(seconds=60)


def tick(day: str, snapshots: dict, *, versions: dict, model_offsets: tuple[int, ...] = (), clock=_clock,
         learning=False, poll_seconds=None) -> dict:
    """Register the slate and run due program tracks from already available local inputs.

    The caller polls again for incomplete sources within a window. No polling or
    external I/O is started here. Only run_model can dispatch an enabled track.
    """
    with transaction() as session:
        expired = slots.expire(session, at=clock())
    plan = protocol.plan(day, snapshots['schedule'])
    with transaction() as session:
        rows = slots.register(session, plan, at=clock(), versions=versions, model_offsets=model_offsets)
        # register returns one ordered program/model pair per game and offset.
        pairs = [(p.id, m.id, game, p.offset_minutes) for game, group in zip(
            plan['games'], _groups(rows), strict=True) for p, m in group]
    ready, locked, missing = [], [], []
    for program_id, model_id, game, offset in pairs:
        with transaction() as session:
            program = slots._get(session, program_id)
            now = archive._utc(clock())
            if not program.deadline or not program.deadline - slots.WINDOW <= now <= program.deadline:
                continue
            if program.state == 'pending':
                if versions.get('limit_mode') == 'calls' and offset == protocol.PRIMARY:
                    # 新版本不能覆盖已有领取的主档，包括旧版以档位 ID 生成的领取号。
                    claimed = session.scalar(select(BudgetClaim.request_id).join(
                        AnalysisSlot, AnalysisSlot.id == BudgetClaim.slot_id).where(
                        AnalysisSlot.game_id == program.game_id,
                        AnalysisSlot.game_revision == program.game_revision,
                        AnalysisSlot.protocol == program.protocol, AnalysisSlot.offset_minutes == offset))
                    if claimed is not None:
                        continue
                if not program.staged_at:
                    capture = protocol.capture(game, offset, now, snapshots)
                    if (offset == protocol.PRIMARY and capture['state'] == 'locked'
                            and _awaiting_report(snapshots, capture['evidence'], now, program.deadline, poll_seconds)):
                        continue
                    if learning and offset == protocol.PRIMARY and capture['state'] == 'locked':
                        from .learning import pregame as learning_pregame
                        from copy import deepcopy
                        trial = deepcopy(capture)
                        try:
                            learning_pregame.prepare(session, trial, game, now)
                            capture = trial
                        except Exception as exc:
                            learning_pregame.log.warning('learning skipped %s', type(exc).__name__)
                    end = archive._utc(clock())
                    if capture['state'] == 'missing' and end < program.deadline:
                        missing.append((program_id, capture['reason']))
                        continue
                    if (capture['state'] == 'locked' and offset == protocol.PRIMARY
                            and versions.get('collector') == 'forecast-daily-v1'):
                        pregame.add_comparison(session, capture['payload'], program.game_id, program.game_revision, now)
                        end = archive._utc(clock())
                    slots.stage(session, program_id, capture, at=end)
                if program.state == 'pending':
                    autonomous.finish(session, program_id, started_at=program.staged_at, ended_at=clock())
                    locked.append(program_id)
            model = slots._get(session, model_id)
            if model.state == 'pending' and model.staged_at and model.staged_at <= archive._utc(clock()) <= model.deadline:
                ready.append(model_id)
    return dict(expired=expired, registered=len(rows), completed=locked, model_ready=ready, incomplete=missing)


def _groups(rows):
    size = len(protocol.OFFSETS) * 2
    for index in range(0, len(rows), size):
        group = rows[index:index + size]
        yield zip(group[::2], group[1::2], strict=True)


def run_model(*, task_id: UUID, slot_id: UUID, request_id: UUID, provider: str, model: str,
              stage: int, max_cost: Decimal, invoke: Callable[..., Answer], clock=_clock) -> str:
    """Adapter must enforce the cost ceiling and disable transport retries.

    After a crash the reservation remains charged at its ceiling. A retry reads its
    state but never sends a second request, even with a new request ID.
    """
    key = dict(task_id=task_id, request_id=request_id)
    with transaction() as session:
        receipt = budget.reserve(session, **key, slot_id=slot_id, provider=provider, model=model,
                                 stage=stage, max_cost=max_cost, now=clock())
        if not receipt.dispatch:
            return receipt.state
        engine = session.get_bind()

    with slots.in_flight(engine, slot_id):
        return _dispatch(key, slot_id, provider, model, max_cost, invoke, clock, receipt)


def _dispatch(key, slot_id, provider, model, max_cost, invoke, clock, receipt):
    task_id, request_id = key['task_id'], key['request_id']
    with transaction() as session:
        slot = slots._get(session, slot_id)
        task = session.get(TaskBudget, task_id)
        grant = session.get(ProviderBudget, (provider, task.provider_start))
        claim = session.get(BudgetClaim, request_id)
        snapshot = slot.snapshot
        versions = slot.versions
        start = archive._utc(clock())
        reserved_at = claim.reserved_at
        authorization_end = min(grant.ends_at, task.ends_at)
        if (grant.stopped_at or task.stopped_at or claim.state != 'reserved' or slot.state != 'pending'
                or not reserved_at <= start <= receipt.deadline or start >= authorization_end
                or archive._digest(snapshot) != receipt.snapshot_hash
                or archive._digest(versions) != task.version_hash or not versions.get('prompt')):
            if claim.state == 'reserved' and start >= claim.reserved_at:
                budget.settle(session, **key, actual_cost=Decimal(0), outcome='failed', now=start)
            return 'stopped'

    start = archive._utc(clock())
    if start > receipt.deadline or start < reserved_at or start >= authorization_end:
        if start >= reserved_at:
            with transaction() as session:
                budget.settle(session, **key, actual_cost=Decimal(0), outcome='failed', now=start)
        return 'expired'
    reply, cost = '', None
    try:
        answer = invoke(provider=provider, model=model, request_id=request_id, snapshot=snapshot,
                        versions=versions, deadline=receipt.deadline, max_cost=max_cost)
        if not isinstance(answer, Answer) or not isinstance(answer.reply, str) or not answer.reply.strip():
            raise ValueError('invalid model response')
        reply, cost, outcome = answer.reply, answer.cost, 'success'
    except TimeoutError:
        outcome = 'timeout'
    except Exception:
        # The exception can include secrets, and an unknown debit cannot be released.
        outcome = 'failed'
    end = archive._utc(clock())
    with transaction() as session:
        budget.settle(session, **key, actual_cost=cost, outcome=outcome, now=end)
        slot = slots._get(session, slot_id)
        # Lock wait counts toward the deadline too.
        if end <= slot.deadline:
            end = max(end, archive._utc(clock()))
        if slot.state != 'pending':
            return slot.state
        autonomous.finish(session, slot_id, started_at=start, ended_at=end, reply=reply,
                          outcome='done' if outcome == 'success' else outcome)
        return slot.state
