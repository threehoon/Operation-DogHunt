"""SQL-authoritative memory writes, with per-trace claims and immutable version history."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from threading import Lock

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import session_scope
from app.models.memory import DEFAULT_OWNER, LIVE_STATUSES, MemoryChild, MemoryExtraction, utcnow
from app.repositories import memory as repo
from app.services.memory.extract import PROMPT_VERSION, Candidate, Extraction

MAX_ATTEMPTS = 2
TERMINAL = frozenset({"none", "created", "rejected"})
_LOCK_KEY = 442221677  # Dedicated to memory mutations, not the chat request lock.
_sqlite_lock = Lock()


@contextmanager
def memory_transaction(*, wait: bool = True):
    """Serialize write decisions across API, CLI and workers; never span an LLM call."""
    with session_scope() as session:
        if session.get_bind().dialect.name == "postgresql":
            if wait:
                session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})
                yield session
            else:
                locked = session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _LOCK_KEY})
                yield session if locked else None
            return
    # Acquire the fallback lock before opening the SQLite transaction, and release after commit.
    acquired = _sqlite_lock.acquire(blocking=wait)
    if not acquired:
        yield None
        return
    try:
        with session_scope() as session:
            session.execute(text("BEGIN IMMEDIATE"))
            yield session
    finally:
        _sqlite_lock.release()


@dataclass(frozen=True)
class Capacity:
    per_parent: int = 50
    total: int = 500
    daily: int = 20


@dataclass(frozen=True)
class WriteResult:
    outcome: str
    ids: tuple[str, ...] = ()
    rejected: int = 0
    capacity: int = 0


def _extraction(session: Session, trace_id: str) -> MemoryExtraction | None:
    return session.scalar(select(MemoryExtraction).where(MemoryExtraction.trace_id == trace_id))


def begin_attempt(trace_id: str, model: str) -> int | None:
    """Persist the claim before spending tokens. Pending claims are not runnable twice."""
    with memory_transaction() as session:
        row = _extraction(session, trace_id)
        if row is None:
            row = MemoryExtraction(trace_id=trace_id, extractor_model=model[:100], prompt_version=PROMPT_VERSION,
                                   attempts=0)
            session.add(row)
        elif row.outcome != "failed" or row.attempts >= MAX_ATTEMPTS:
            return None
        row.outcome, row.last_error, row.updated_at = "pending", None, utcnow()
        row.extractor_model, row.prompt_version = model[:100], PROMPT_VERSION
        row.attempts += 1
        return row.attempts


def fail_attempt(trace_id: str, attempt: int, reason: str) -> None:
    """Record fixed error codes only, never the model response or exception message."""
    with memory_transaction() as session:
        row = _extraction(session, trace_id)
        if row is not None and row.outcome == "pending" and row.attempts == attempt:
            row.outcome, row.last_error, row.updated_at = "failed", reason, utcnow()


def mark_unstarted(trace_id: str, model: str, reason: str) -> None:
    with memory_transaction() as session:
        if _extraction(session, trace_id) is None:
            session.add(MemoryExtraction(trace_id=trace_id, extractor_model=model[:100],
                                         prompt_version=PROMPT_VERSION, outcome="failed", last_error=reason))


def _count(session: Session, *conditions) -> int:
    return session.scalar(select(func.count()).select_from(MemoryChild)
                          .where(MemoryChild.owner_id == DEFAULT_OWNER, *conditions)) or 0


def _room(session: Session, parent_id: str, now: datetime, cap: Capacity) -> bool:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return (_count(session, MemoryChild.parent_id == parent_id) < cap.per_parent
            and _count(session, MemoryChild.created_at >= midnight) < cap.daily
            and _count(session) < cap.total)


def _replaceable(session: Session, parent_id: str, item: Candidate, now: datetime) -> list[MemoryChild]:
    if item.kind != "explicit":
        return []
    rows = session.scalars(select(MemoryChild).where(
        MemoryChild.parent_id == parent_id, MemoryChild.owner_id == DEFAULT_OWNER,
        MemoryChild.status == "active", MemoryChild.forgotten_at.is_(None),
        MemoryChild.scope_kind == item.scope_kind, MemoryChild.scope_key == item.event_id,
        MemoryChild.kind == "explicit",
    ).order_by(MemoryChild.version.desc(), MemoryChild.id))
    title = repo.normalize(item.title)
    return [row for row in rows if repo.normalize(row.title) == title
            and (row.expires_at is None or row.expires_at > now)]


def _save_one(session: Session, item: Candidate, trace_id: str, now: datetime, cap: Capacity) -> tuple[str, str | None]:
    parent = repo.get_parent_by_key(session, item.parent_key)
    if parent is None:
        return "rejected", None
    content_hash = repo.child_content_hash(item.title, item.body, item.scope_kind, item.event_id)
    existing = [row for row in repo.find_by_content_hash(session, parent.id, content_hash)
                if row.owner_id == DEFAULT_OWNER]
    previous = next((row for row in existing if row.status in LIVE_STATUSES), existing[0] if existing else None)
    if previous is not None and previous.status in LIVE_STATUSES and previous.expires_at and previous.expires_at <= now:
        old_status = previous.status
        new_status = "expired" if old_status == "active" else "archived"
        repo.update_child(session, previous, status=new_status)
        repo.add_event(session, "expire" if old_status == "active" else "archive", "旧记忆已到期。", [previous.id])
    if previous is not None:
        state = previous.status
        if (state == "active" or (state == "candidate" and item.status == "candidate")
                or (state == "disabled" and item.kind != "explicit")
                or (state == "superseded" and item.kind != "explicit")):
            return "skipped", None
    else:
        state = None

    replaces = _replaceable(session, parent.id, item, now)
    reuse = state in {"candidate", "archived", "expired"} and not replaces
    if reuse:
        repo.update_child(session, previous, kind=item.kind, status=item.status, expires_at=item.expiry(now),
                          source_ref=trace_id, source_kind="chat", source_label="聊天提取")
        repo.add_event(session, "merge" if state == "candidate" else "restore", "重新启用已有记忆条目。", [previous.id])
        return "saved", previous.id
    if state != "candidate" and not _room(session, parent.id, now, cap):
        return "capacity", None

    # If a matching candidate/history exists alongside a different live version, reuse only a candidate
    # row after retiring the old version. Retired rows stay intact, including when reverting A → B → A.
    version = max((row.version for row in replaces + existing), default=0) + 1
    if state == "candidate":
        child = repo.update_child(session, previous, status=item.status, kind=item.kind, expires_at=item.expiry(now),
                                  version=version, source_ref=trace_id, source_kind="chat", source_label="聊天提取")
    else:
        child = repo.insert_child(session, parent_id=parent.id, title=item.title, body=item.body,
                                  status=item.status, kind=item.kind, scope_kind=item.scope_kind,
                                  scope_key=item.event_id, scope_label=item.scope_label, event_id=item.event_id,
                                  expires_at=item.expiry(now), version=version,
                                  source_kind="chat", source_ref=trace_id, source_label="聊天提取")
    for old in replaces:
        repo.update_child(session, old, status="superseded", superseded_by=child.id)
    if replaces or previous is not None:
        repo.add_event(session, "merge", "记忆版本已更新。", [*(row.id for row in replaces), child.id])
    return "saved", child.id


def finish_attempt(trace_id: str, attempt: int, extraction: Extraction, cap: Capacity = Capacity()) -> WriteResult:
    """Persist candidate changes and the terminal extraction outcome in one transaction."""
    with memory_transaction() as session:
        row = _extraction(session, trace_id)
        if row is None or row.outcome != "pending" or row.attempts != attempt:
            return WriteResult("skipped")
        now, ids = utcnow(), []
        rejected, capacity = extraction.rejected, 0
        for candidate in extraction.candidates:
            try:
                with session.begin_nested():
                    result, child_id = _save_one(session, candidate, trace_id, now, cap)
            except IntegrityError as exc:
                # Only the expected uniqueness race is safe to skip. Do not hide malformed rows.
                duplicate = (getattr(exc.orig, "sqlstate", None) == "23505"
                             and getattr(exc.orig.diag, "constraint_name", None) == "uq_memory_children_live_content")
                duplicate |= str(exc.orig) == "UNIQUE constraint failed: memory_children.parent_id, memory_children.content_hash"
                if not duplicate:
                    raise
                continue
            if child_id and child_id not in ids:
                ids.append(child_id)
            rejected += result == "rejected"
            capacity += result == "capacity"
        outcome = "created" if ids else "rejected" if rejected or capacity else "none"
        row.outcome, row.updated_at = outcome, now
        row.last_error = "capacity" if capacity else "validation" if rejected else None
        return WriteResult(outcome, tuple(ids), rejected, capacity)
