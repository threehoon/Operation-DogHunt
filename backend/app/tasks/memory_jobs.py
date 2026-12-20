"""Process opt-in memory extraction after chat and reconcile vectors independently."""

import asyncio
import json
import logging
import os
import stat
from contextvars import Context
from datetime import timedelta

from sqlalchemy import select

from app.core import applog
from app.core.config import Settings
from app.models.memory import DEFAULT_OWNER, MemoryChild, MemoryExtraction, MemoryUsage, utcnow
from app.schemas.chat import ChatRequest
from app.services.memory.extract import MemoryTurn, explicit_preference, extract_turn
from app.services.memory.maintenance import run_periodic
from app.services.memory.write import MAX_ATTEMPTS, begin_attempt, fail_attempt, finish_attempt, mark_unstarted, memory_transaction

logger = logging.getLogger(__name__)
_MAX_RETRY_ARCHIVE = 2 * 1024 * 1024


def _record_usage(trace_id: str, ids: tuple[str, ...]) -> None:
    with memory_transaction() as session:
        for rank, child_id in enumerate(ids, start=1):
            child = session.get(MemoryChild, child_id)
            if child is None or child.owner_id != DEFAULT_OWNER or child.forgotten_at is not None:
                continue
            prior = session.scalar(select(MemoryUsage.id).where(MemoryUsage.child_id == child_id,
                                                                  MemoryUsage.trace_id == trace_id))
            if prior is None:
                session.add(MemoryUsage(child_id=child_id, trace_id=trace_id, rank=rank))
                child.recalls += 1


def _retry_ids(timeout_seconds: int, limit: int) -> list[str]:
    now = utcnow()
    cutoff = now - timedelta(seconds=timeout_seconds + 60)
    with memory_transaction() as session:
        for row in session.scalars(select(MemoryExtraction).where(MemoryExtraction.outcome == "pending",
                                                                   MemoryExtraction.updated_at < cutoff)):
            row.outcome, row.last_error = "failed", "interrupted"
        statement = (select(MemoryExtraction.trace_id).where(MemoryExtraction.outcome == "failed",
                     MemoryExtraction.attempts < MAX_ATTEMPTS, MemoryExtraction.created_at > now - timedelta(days=7))
                     .order_by(MemoryExtraction.updated_at.desc()).limit(limit))
        return list(session.scalars(statement))


def _archive_turn(trace_id: str) -> MemoryTurn | None:
    if not applog.TRACE_ID.fullmatch(trace_id) or trace_id.startswith("task-"):
        return None
    try:
        descriptor = os.open(applog.trace_dir() / f"{trace_id}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None
            raw = file.read(_MAX_RETRY_ARCHIVE + 1)
        if len(raw) > _MAX_RETRY_ARCHIVE:
            return None
        archive = json.loads(raw)
        if (not isinstance(archive, dict) or archive.get("trace_id") != trace_id or archive.get("outcome") != "done"
                or archive.get("reply_complete") is not True or not isinstance(archive.get("reply"), str)):
            return None
        request = ChatRequest.model_validate(archive.get("request"))
        event_id = request.odds_selection.event_id if request.odds_selection else None
        label = archive.get("memory_event_label")
        return MemoryTurn(trace_id, request.messages[-1].content, archive["reply"], event_id,
                          label if isinstance(label, str) else None)
    except (ValueError, OSError, RecursionError):
        return None


class MemoryJobs:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.pending: asyncio.Queue[tuple[MemoryTurn, tuple[str, ...]]] = asyncio.Queue(settings.memory_write_queue_size)
        self.wake_reconcile = asyncio.Event()
        self.worker: asyncio.Task | None = None
        self.maintenance: asyncio.Task | None = None
        self.dropped: set[asyncio.Task] = set()
        self.stopping = False
        self.reconciling: asyncio.Task | None = None

    def start(self) -> None:
        if self.settings.memory_write or self.settings.memory_mode == "on":
            self.worker = asyncio.create_task(self._work(), context=Context())
        if self.settings.memory_maintenance_enabled:
            self.maintenance = asyncio.create_task(self._maintain(), context=Context())

    def _preference(self, turn: MemoryTurn):
        if self.settings.memory_mode == "on" and self.settings.memory_explicit_preferences:
            return explicit_preference(turn)
        return None

    def schedule(self, turn: MemoryTurn, ids: tuple[str, ...]) -> None:
        if self.stopping or self.worker is None or not (self.settings.memory_write or ids or self._preference(turn)):
            return
        if self.pending.full():
            dropped, _ = self.pending.get_nowait()
            self.pending.task_done()
            if self.settings.memory_write:
                self._mark_dropped(dropped, "queue_full")
        self.pending.put_nowait((turn, ids))

    def _mark_dropped(self, turn: MemoryTurn, reason: str) -> None:
        with applog.trace(applog.new_trace_id(task=True), parent=turn.trace_id):
            applog.event(logger, "memory.write.dropped", "记忆抽取未开始", reason=reason)
        task = asyncio.create_task(self._persist_drop(turn, reason), context=Context())
        self.dropped.add(task)
        task.add_done_callback(self.dropped.discard)

    async def _persist_drop(self, turn: MemoryTurn, reason: str) -> None:
        try:
            await asyncio.to_thread(mark_unstarted, turn.trace_id, self.settings.model_name, reason)
        except Exception as exc:
            applog.event(logger, "memory.write.failed", "未能记录排队状态", level=logging.WARNING, error=exc)

    async def _work(self) -> None:
        while not self.stopping:
            turn, ids = await self.pending.get()
            try:
                if not self.stopping:
                    await self._process(turn, ids)
            finally:
                self.pending.task_done()

    async def _process(self, turn: MemoryTurn, ids: tuple[str, ...]) -> None:
        with applog.trace(applog.new_trace_id(task=True), parent=turn.trace_id):
            if ids:
                try:
                    await asyncio.to_thread(_record_usage, turn.trace_id, ids)
                except Exception as exc:
                    applog.event(logger, "memory.usage.failed", "记忆使用记录未保存", level=logging.WARNING, error=exc)
            local = self._preference(turn)
            if not self.settings.memory_write and local is None:
                return
            attempt = None
            try:
                source = "explicit-preference-v1" if local is not None else self.settings.model_name
                attempt = await asyncio.to_thread(begin_attempt, turn.trace_id, source)
                if attempt is None:
                    return
                extraction = local if local is not None else await extract_turn(self.settings, turn)
                result = await asyncio.to_thread(finish_attempt, turn.trace_id, attempt, extraction)
                self._usage_log(extraction.usage, outcome=result.outcome)
                if result.rejected or result.capacity:
                    applog.event(logger, "memory.write.rejected", "部分或全部候选未保存",
                                 validation=result.rejected, capacity=result.capacity)
                if result.ids:
                    self.wake_reconcile.set()
            except asyncio.CancelledError:
                if attempt is not None:
                    await self._fail(turn, attempt, "shutdown")
                raise
            except Exception as exc:
                self._usage_log(getattr(exc, "usage", None), outcome="failed")
                if attempt is not None:
                    await self._fail(turn, attempt, type(exc).__name__)
                applog.event(logger, "memory.write.failed", "本次抽取未保存", level=logging.WARNING, error=exc)

    @staticmethod
    def _usage_log(usage, *, outcome: str) -> None:
        applog.event(logger, "memory.write", "记忆抽取结果", outcome=outcome,
                     input_tokens=usage.input_tokens if usage else None, output_tokens=usage.output_tokens if usage else None)

    @staticmethod
    async def _fail(turn: MemoryTurn, attempt: int, reason: str) -> None:
        try:
            await asyncio.to_thread(fail_attempt, turn.trace_id, attempt, reason)
        except Exception as exc:
            applog.event(logger, "memory.write.failed", "未能更新抽取失败状态", level=logging.WARNING, error=exc)

    async def _maintain(self) -> None:
        retry = True
        while not self.stopping:
            self.wake_reconcile.clear()
            try:
                self.reconciling = asyncio.create_task(asyncio.to_thread(run_periodic, self.settings))
                await asyncio.shield(self.reconciling)
                if retry and self.settings.memory_write:
                    ids = await asyncio.to_thread(_retry_ids, self.settings.model_timeout_seconds, self.pending.maxsize)
                    for trace_id in ids:
                        if self.stopping or self.pending.full():
                            break
                        turn = await asyncio.to_thread(_archive_turn, trace_id)
                        if turn is not None and not self.pending.full():
                            self.schedule(turn, ())
            except Exception as exc:
                applog.event(logger, "memory.maintenance.failed", "记忆维护暂不可用", level=logging.WARNING, error=exc)
            try:
                await asyncio.wait_for(self.wake_reconcile.wait(), timeout=self.settings.memory_maintenance_hours * 3600)
                retry = False
            except TimeoutError:
                retry = True

    async def close(self) -> None:
        self.stopping = True
        self.wake_reconcile.set()
        while not self.pending.empty():
            turn, _ = self.pending.get_nowait()
            self.pending.task_done()
            if self.settings.memory_write:
                self._mark_dropped(turn, "shutdown")
        if self.maintenance is not None:
            self.maintenance.cancel()
        tasks = {task for task in (self.worker, self.maintenance, self.reconciling, *self.dropped) if task is not None}
        if not tasks:
            return
        if self.worker is not None and not self.worker.done():
            # A worker may just be blocked on an empty queue; enqueue a sentinel-like empty item to wake it.
            self.pending.put_nowait((MemoryTurn("", "", ""), ()))
        _, still_running = await asyncio.wait(tasks, timeout=self.settings.memory_shutdown_wait_seconds)
        for task in still_running:
            task.cancel()
        # A running to_thread cannot be cancelled. Never wait without a shutdown bound.
        if still_running:
            await asyncio.wait(still_running, timeout=0)
