"""Exact cosine search over embeddings derived from the current memory rows."""

import json
from contextlib import contextmanager
from math import ceil
from time import monotonic

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import safe_url, session_scope
from app.integrations.embeddings import get_embedder
from app.integrations.vectorstore import (
    ChildVector, VectorStoreError, VectorStoreStatus, _check_ids, _check_search,
)
from app.models.memory import DEFAULT_OWNER


class PgVectorStore:
    provider = "pgvector"
    child_table = "memory_child_vectors"
    parent_table = "memory_parent_vectors"

    def __init__(self, settings):
        self.dim = settings.embedding_dim
        self.model = get_embedder(settings).model_id
        self.uri = safe_url(settings.database_url.get_secret_value())
        self.statement_ms = settings.db_statement_timeout_ms

    @contextmanager
    def _session(self, timeout):
        try:
            with session_scope() as session:
                if timeout is not None:
                    ms = max(1, min(self.statement_ms, ceil(timeout * 1000)))
                    session.execute(text("SELECT set_config('statement_timeout', :ms, true)"), {"ms": str(ms)})
                yield session
        except SQLAlchemyError as exc:
            # SQLAlchemy exceptions can include a full vector and other bound values.
            raise VectorStoreError(f"pgvector 数据库操作失败（{type(exc.orig).__name__}）"
                                   if hasattr(exc, "orig") else "pgvector 数据库操作失败") from None

    def upsert_in_session(self, session, rows):
        if not rows:
            return 0
        table = self.child_table if isinstance(rows[0], ChildVector) else self.parent_table
        params = []
        for item in rows:
            row = item.to_row(self.dim)
            params.append({"id": row["id"], "embedding": json.dumps(row["vector"]),
                           "content_hash": row["content_hash"], "embed_model": row["embed_model"]})
        try:
            session.execute(text(f"""
                INSERT INTO {table} (id, embedding, content_hash, embed_model)
                VALUES (:id, CAST(:embedding AS vector), :content_hash, :embed_model)
                ON CONFLICT (id) DO UPDATE SET embedding = EXCLUDED.embedding,
                    content_hash = EXCLUDED.content_hash, embed_model = EXCLUDED.embed_model
            """), params)
        except SQLAlchemyError:
            raise VectorStoreError("pgvector 无法写入向量") from None
        return len(params)

    def upsert_children(self, rows, *, timeout=None):
        with self._session(timeout) as session:
            return self.upsert_in_session(session, rows)

    upsert_parents = upsert_children

    def _delete(self, table, ids, timeout):
        with self._session(timeout) as session:
            session.execute(text(f"DELETE FROM {table} WHERE id = ANY(:ids)"), {"ids": _check_ids(ids)})

    def delete_children(self, ids, *, timeout=None):
        self._delete(self.child_table, ids, timeout)

    def delete_parents(self, ids, *, timeout=None):
        self._delete(self.parent_table, ids, timeout)

    def _ids(self, table, timeout):
        with self._session(timeout) as session:
            return set(session.scalars(text(f"SELECT id FROM {table}")))

    def list_child_ids(self, *, timeout=None):
        return self._ids(self.child_table, timeout)

    def list_parent_ids(self, *, timeout=None):
        return self._ids(self.parent_table, timeout)

    def _search(self, table, source, vector, limit, conditions, params, timeout):
        params.update(query=json.dumps(_check_search(vector, limit, self.dim)), limit=limit,
                      owner=DEFAULT_OWNER, model=self.model)
        where = " AND ".join(["m.owner_id = :owner", "v.embed_model = :model",
                              "m.content_hash = v.content_hash", *conditions])
        with self._session(timeout) as session:
            return [(row.id, row.score) for row in session.execute(text(f"""
                SELECT v.id, 1 - (v.embedding <=> CAST(:query AS vector)) AS score
                FROM {table} v JOIN {source} m ON m.id = v.id WHERE {where}
                ORDER BY score DESC, v.id LIMIT :limit
            """), params)]

    def search_children(self, vector, limit, *, now_epoch, event_id=None, parent_ids=None, timeout=None):
        conditions = ["m.status = 'active'", "m.forgotten_at IS NULL",
                      "(m.expires_at IS NULL OR m.expires_at > to_timestamp(:now))"]
        params = {"now": now_epoch}
        if event_id is not None:
            conditions.append("((m.scope_kind = 'global' AND COALESCE(m.event_id, '') = '') "
                              "OR (m.event_id = :event AND :event <> ''))")
            params["event"] = event_id
        if parent_ids is not None:
            conditions.append("m.parent_id = ANY(:parents)")
            params["parents"] = list(parent_ids)
        return self._search(self.child_table, "memory_children", vector, limit, conditions, params, timeout)

    def search_parents(self, vector, limit, *, timeout=None):
        return self._search(self.parent_table, "memory_parents", vector, limit, [], {}, timeout)

    def check(self, *, timeout=None):
        start = monotonic()
        status, error = "ok", None
        try:
            with self._session(timeout) as session:
                dimensions = dict(session.execute(text("""
                    SELECT c.relname, format_type(a.atttypid, a.atttypmod)
                    FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
                    WHERE c.oid IN (to_regclass('memory_child_vectors'), to_regclass('memory_parent_vectors'))
                      AND a.attname = 'embedding' AND NOT a.attisdropped
                """)).all())
                if len(dimensions) != 2:
                    status, error = "not_initialized", "请执行 alembic upgrade head"
                elif set(dimensions.values()) != {f"vector({self.dim})"}:
                    status, error = "down", "向量维度与运行配置不符"
        except VectorStoreError as exc:
            status, error = "down", str(exc)
        return VectorStoreStatus(status, self.provider, self.uri, round((monotonic() - start) * 1000),
                                 dim=self.dim if status == "ok" else None, error=error)

    ensure_loaded = check

    def close(self):
        pass  # The application owns the shared SQLAlchemy engine.
