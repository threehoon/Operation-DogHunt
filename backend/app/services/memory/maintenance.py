"""Expire memories and reconcile the derived vector index with the SQL source of truth."""

import logging
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from threading import Lock

from sqlalchemy import select, text

from app.core import applog
from app.core.config import Settings
from app.db.session import session_scope
from app.integrations.embeddings import EmbeddingUnavailable, get_embedder
from app.integrations.pgvector_store import PgVectorStore
from app.integrations.vectorstore import ChildVector, ParentVector, VectorStoreError, get_vector_store
from app.models.memory import DEFAULT_OWNER, MemoryChild, MemoryParent, utcnow
from app.repositories import memory as repo
from app.services.memory.actions import refresh_parent
from app.services.memory.write import memory_transaction

logger = logging.getLogger(__name__)
_maintenance_lock = Lock()
_MAINTENANCE_KEY = 442221678


@dataclass
class MaintenanceResult:
    expired: int = 0
    archived: int = 0
    indexed: int = 0
    removed: int = 0
    failed: int = 0
    busy: bool = False


@contextmanager
def _exclusive_pass():
    # Keep a separate transaction-level lock for the pass, without blocking ordinary SQL writes during embedding.
    if not _maintenance_lock.acquire(blocking=False):
        yield False
        return
    try:
        with session_scope() as session:
            if session.get_bind().dialect.name == "postgresql":
                acquired = session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _MAINTENANCE_KEY})
                yield bool(acquired)
            else:
                yield True
    finally:
        _maintenance_lock.release()


def _active(row, now) -> bool:
    return row.status == "active" and row.forgotten_at is None and (row.expires_at is None or row.expires_at > now)


def _snapshot(result: MaintenanceResult, preserve_records: bool):
    now = utcnow()
    with memory_transaction() as session:
        children = list(session.scalars(select(MemoryChild).where(MemoryChild.owner_id == DEFAULT_OWNER)))
        if preserve_records:
            return now, children, repo.list_parents(session)
        for child in children:
            if child.status not in {"active", "candidate"}:
                continue
            due = child.expires_at
            if child.status == "candidate":
                due = min(due or now, child.created_at + timedelta(days=30)) if due else child.created_at + timedelta(days=30)
            if due is not None and due <= now:
                archive = child.status == "candidate" or child.scope_kind == "event"
                repo.update_child(session, child, status="archived" if archive else "expired")
                repo.add_event(session, "archive" if archive else "expire", "记忆已超过有效期限。", [child.id])
                result.archived += archive
                result.expired += not archive
        parents = repo.list_parents(session)
        for row in parents:
            refresh_parent(session, row, now)
    return now, children, parents


def _signature(row):
    if isinstance(row, MemoryParent):
        return row.content_hash, row.key
    return row.content_hash, row.status, row.forgotten_at, row.expires_at, row.event_id, row.kind


def _to_vector(row, vector, model_id):
    info = {"content_hash": row.content_hash, "embed_model": model_id, "updated_at": int(row.updated_at.timestamp())}
    if isinstance(row, MemoryParent):
        return ParentVector(row.id, vector, row.key, **info)
    return ChildVector(row.id, vector, row.parent_id, row.kind, row.scope_kind, row.event_id,
                       int(row.expires_at.timestamp()) if row.expires_at else None, **info)


def _mark_failed(batch, result):
    with memory_transaction() as session:
        for prior in batch:
            current = session.get(type(prior), prior.id)
            if current is not None and _signature(current) == _signature(prior):
                current.embed_state = "failed"
    result.failed += len(batch)


def _index_batch(batch, embedder, store, upsert, result):
    try:
        texts = [f"{row.title}\n{row.body if isinstance(row, MemoryChild) else row.summary}" for row in batch]
        vectors = embedder.embed_texts(texts)
        with memory_transaction() as session:
            valid = []
            for prior, vector in zip(batch, vectors, strict=True):
                current = session.get(type(prior), prior.id)
                if (current is not None and _signature(current) == _signature(prior)
                        and (isinstance(current, MemoryParent) or _active(current, utcnow()))):
                    valid.append((current, _to_vector(current, vector, embedder.model_id)))
            if valid:
                prepared = [vector for _, vector in valid]
                count = store.upsert_in_session(session, prepared) if isinstance(store, PgVectorStore) else upsert(prepared)
                if count != len(valid):
                    raise VectorStoreError("向量库只保存了部分条目。")
                for current, _ in valid:
                    current.embed_state, current.embed_model = "indexed", embedder.model_id
                    current.embed_updated_at = utcnow()
                result.indexed += len(valid)
    except (EmbeddingUnavailable, VectorStoreError, ValueError):
        _mark_failed(batch, result)
        return False
    return True


def reconcile(settings: Settings, *, full: bool = False, preserve_records: bool = False) -> MaintenanceResult:
    """Rebuild missing vectors or replace changed rows without deleting the source or dropping collections."""
    result = MaintenanceResult()
    with _exclusive_pass() as acquired:
        if not acquired:
            result.busy = True
            return result
        now, children, parents = _snapshot(result, preserve_records)
        live = {row.id: row for row in children if _active(row, now)}
        store = get_vector_store()
        try:
            child_ids, parent_ids = store.list_child_ids(), store.list_parent_ids()
            stale_children = child_ids - live.keys()
            stale_parents = parent_ids - {row.id for row in parents}
            if stale_children:
                store.delete_children(sorted(stale_children))
            if stale_parents:
                store.delete_parents(sorted(stale_parents))
            result.removed = len(stale_children) + len(stale_parents)
        except VectorStoreError:
            result.failed += 1
            return result
        embedder = get_embedder(settings)
        for rows, ids, upsert in ((list(live.values()), child_ids, store.upsert_children),
                                  (parents, parent_ids, store.upsert_parents)):
            todo = [row for row in rows if full or row.id not in ids or row.embed_state != "indexed"
                    or row.embed_model != embedder.model_id]
            for start in range(0, len(todo), settings.embedding_batch_size):
                batch = todo[start:start + settings.embedding_batch_size]
                if not _index_batch(batch, embedder, store, upsert, result):
                    # A second attempt is left to the next worker signal/periodic pass, not a tight loop.
                    break
        if full and not result.failed and not preserve_records:
            with memory_transaction() as session:
                repo.add_event(session, "rebuild", f"已从关系库重建 {result.indexed} 条向量。", [])
    return result


def run_periodic(settings: Settings) -> MaintenanceResult:
    result = reconcile(settings)
    applog.event(logger, "memory.maintenance", "记忆索引维护结束", **vars(result))
    return result
