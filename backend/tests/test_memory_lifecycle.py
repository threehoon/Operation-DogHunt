"""Memory actions, index reconciliation and asynchronous chat integration offline."""

import _isolation  # noqa: F401
import asyncio
import unittest
from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import applog
from app.core.config import get_settings
from app.db.session import session_scope
from app.integrations.vectorstore import FakeVectorStore, VectorStoreError
from app.main import create_app
from app.models.memory import MemoryExtraction, utcnow
from app.repositories import memory as repo
from app.schemas.chat import ChatMessage, ChatRequest, ChatResponse
from app.services.chat import service
from app.services.memory.actions import change_child
from app.services.memory.extract import MemoryTurn
from app.services.memory.maintenance import reconcile
from app.tasks.memory_jobs import MemoryJobs
from test_memory_store import MemoryTestCase, add_child
from test_memory_write import parse, payload


class MemoryLifecycleTests(MemoryTestCase):
    def setUp(self):
        super().setUp()
        with session_scope() as session:
            self.id = add_child(session, self.pid, title="验收结论顺序").id
        self.settings = get_settings()
        self.store = FakeVectorStore(self.settings)
        self.client = TestClient(create_app())
        self.path = f"/api/v1/memory/children/{self.id}"

    def action(self, action, **fields):
        return self.client.post(f"{self.path}/actions", json={"action": action, **fields})

    def test_api_edit_requires_matching_version(self):
        response = self.action("edit", title="验收结论顺序", body="先总结再展开。", version=1)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["version"], 2)
        self.assertEqual(self.action("edit", title="旧内容", body="测试", version=1).status_code, 409)
        invalid = self.action("edit", title="凭证", body="sk-" + "a" * 21, version=2)
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn("sk-", invalid.text)
        self.assertEqual(self.client.get(self.path).json()["body"], "先总结再展开。")

    def test_api_forget_is_immediate_and_undo_persists(self):
        self.assertEqual(self.action("disable").json()["status"], "disabled")
        self.assertEqual(self.client.get(self.path).json()["status"], "disabled")
        self.assertIsNotNone(self.action("forget").json()["forgottenAt"])
        self.assertEqual(self.client.get("/api/v1/memory").json()["children"], [])
        with session_scope() as session:
            self.assertEqual(repo.list_fixed_preferences(session, utcnow()), [])
        restored = self.action("restore").json()
        self.assertEqual(restored["status"], "active")
        self.assertIsNone(restored["forgottenAt"])
        self.assertEqual(self.action("restore").status_code, 409)

    def test_api_rejects_unexpected_payloads(self):
        url = f"{self.path}/actions"
        self.assertEqual(self.client.post(url, content='{"action":"forget"}', headers={"Content-Type": "text/plain"}).status_code, 415)
        self.assertEqual(self.action("edit", title="不完整").status_code, 422)
        self.assertEqual(self.action("disable", version=None).status_code, 422)
        self.assertEqual(self.client.post(url, content="x" * 4097, headers={"Content-Type": "application/json"}).status_code, 413)
        self.assertEqual(self.client.post("/api/v1/memory/children/missing/actions", json={"action": "disable"}).status_code, 404)

    def test_rebuild_restores_empty_index_and_forget_cleans_summary_and_vector(self):
        with patch("app.services.memory.maintenance.get_vector_store", return_value=self.store):
            initial = reconcile(self.settings, full=True)
            self.assertEqual((initial.indexed, initial.failed), (6, 0))
            self.assertEqual(self.store.list_child_ids(), {self.id})
            with session_scope() as session:
                self.assertIn("验收结论顺序", repo.get_parent_by_key(session, "output_pref").summary)
            self.store.delete_children([self.id])
            self.assertEqual(reconcile(self.settings).indexed, 1)
            change_child(self.id, "forget")
            with session_scope() as session:
                self.assertNotIn("验收结论顺序", repo.get_parent_by_key(session, "output_pref").summary)
            removed = reconcile(self.settings)
            self.assertEqual((removed.removed, removed.indexed, self.store.list_child_ids()), (1, 1, set()))

    def test_migration_rebuild_keeps_expired_rows_summaries_and_history(self):
        with session_scope() as session:
            expired = add_child(session, self.pid, title="已过期", expires_at=utcnow()-timedelta(days=1))
            parent = repo.get_parent_by_key(session, "output_pref")
            original = (parent.summary, parent.version, parent.updated_at)
        with patch("app.services.memory.maintenance.get_vector_store", return_value=self.store):
            result = reconcile(self.settings, full=True, preserve_records=True)
        self.assertEqual((result.indexed, result.expired, result.failed), (6, 0, 0))
        self.assertEqual(self.store.list_child_ids(), {self.id})
        with session_scope() as session:
            parent = repo.get_parent_by_key(session, "output_pref")
            self.assertEqual((parent.summary, parent.version, parent.updated_at), original)
            self.assertEqual(repo.get_child(session, expired.id).status, "active")
            self.assertFalse(repo.list_events(session))

    def test_incomplete_vector_write_remains_retryable(self):
        with patch("app.services.memory.maintenance.get_vector_store", return_value=self.store):
            with patch.object(self.store, "upsert_children", return_value=0):
                result = reconcile(self.settings)
            self.assertEqual(result.failed, 1)
            with session_scope() as session:
                row = repo.get_child(session, self.id)
                self.assertEqual(row.embed_state, "failed")
                self.assertEqual(row.status, "active")
            retried = reconcile(self.settings)
            self.assertEqual((retried.indexed, retried.failed), (1, 0))
            self.assertEqual(self.store.list_child_ids(), {self.id})
            with session_scope() as session:
                self.assertEqual(repo.get_child(session, self.id).embed_state, "indexed")

    def test_vector_outage_does_not_undo_sql_expiration(self):
        with session_scope() as session:
            repo.update_child(session, repo.get_child(session, self.id), expires_at=utcnow()-timedelta(days=1))
        with patch("app.services.memory.maintenance.get_vector_store", return_value=self.store), patch.object(
                self.store, "list_child_ids", side_effect=VectorStoreError("unavailable")):
            result = reconcile(self.settings)
        self.assertEqual((result.expired, result.failed), (1, 1))
        self.assertEqual(self.client.get(self.path).json()["status"], "expired")

    def test_explicit_preference_without_model_or_implicit_writes(self):
        async def scenario():
            settings = self.settings.model_copy(update={"memory_mode": "on", "memory_explicit_preferences": True,
                                                        "memory_write": False, "memory_maintenance_enabled": False})
            jobs = MemoryJobs(settings)
            with patch("app.tasks.memory_jobs.extract_turn", new_callable=AsyncMock) as extract:
                jobs.start()
                try:
                    for i, question in enumerate(["我喜欢短回答", "记住我的偏好：先写结论\n\n本次选场：甲队",
                                                  "记住我的偏好：先写结论", "记住我的偏好：这条\n还有第二行"]):
                        jobs.schedule(MemoryTurn(f"{i+1:012d}", question, "回答不会进入偏好"), ())
                    await asyncio.wait_for(jobs.pending.join(), timeout=3)
                    extract.assert_not_awaited()
                finally:
                    await jobs.close()
            with session_scope() as session:
                outcomes = dict(session.execute(select(MemoryExtraction.trace_id, MemoryExtraction.outcome)).all())
                self.assertEqual(outcomes, {"000000000002": "created", "000000000003": "none"})

        asyncio.run(scenario())

    def test_queue_does_not_hold_chat_lock(self):
        async def scenario():
            entered, release = asyncio.Event(), asyncio.Event()
            settings = self.settings.model_copy(update={"memory_write": True})
            jobs = MemoryJobs(settings)
            request = ChatRequest(messages=[ChatMessage(role="user", content="测试问题")])

            async def extractor(_, turn):
                entered.set()
                await release.wait()
                return parse(payload(), turn)

            with patch("app.tasks.memory_jobs.extract_turn", side_effect=extractor), patch.object(
                    service, "_build", AsyncMock(return_value=("instructions", "redacted", {}, None, {}))), patch.object(
                    service, "request_model", AsyncMock(return_value=ChatResponse(reply="测试回答", model="fake"))):
                jobs.start()
                try:
                    with applog.trace("000000000001"):
                        first = await service.chat(request, settings, jobs)
                    await asyncio.wait_for(entered.wait(), timeout=2)
                    with applog.trace("000000000002"):
                        second = await asyncio.wait_for(service.chat(request, settings, jobs), timeout=2)
                    self.assertEqual(first, second)
                    release.set()
                    await asyncio.wait_for(jobs.pending.join(), timeout=3)
                finally:
                    await jobs.close()
            with session_scope() as session:
                outcomes = dict(session.execute(select(MemoryExtraction.trace_id, MemoryExtraction.outcome)).all())
            self.assertEqual(outcomes, {"000000000001": "created", "000000000002": "none"})

        asyncio.run(scenario())

    def test_error_and_disconnected_chat_are_not_scheduled(self):
        settings = self.settings.model_copy(update={"memory_write": True})
        request = ChatRequest(messages=[ChatMessage(role="user", content="测试问题")])
        jobs = Mock(spec=MemoryJobs)
        with applog.trace("000000000001"):
            for outcome in ("error", "disconnected"):
                service._finish(request, settings, "", {}, None, "", outcome, partial="未完成", jobs=jobs)
        jobs.schedule.assert_not_called()
