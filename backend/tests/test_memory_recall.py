"""记忆读路径：真实 SQLite 回查、模拟向量索引与嵌入，不访问外部服务。"""

import _isolation  # noqa: F401
import asyncio
import unittest
from datetime import timedelta
from threading import Event
from unittest.mock import Mock, patch

from sqlalchemy.exc import OperationalError

from app.core.config import get_settings
from app.db.session import session_scope
from app.integrations.embeddings import EmbeddingUnavailable
from app.integrations.vectorstore import ChildVector, FakeVectorStore, ParentVector, VectorStoreError
from app.models.memory import utcnow
from app.repositories import memory as repo
from app.services.memory.actions import change_child
from app.services.memory.recall import recall_memory
from test_memory_store import temp_database


class MemoryRecallTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(temp_database())
        self.settings = get_settings().model_copy(update={"memory_mode": "on", "embedding_dim": 2})
        self.store = FakeVectorStore(self.settings)
        self.embedder = Mock(model_id="test-model")
        self.embedder.embed_query.return_value = [1., 0.]
        self.enterContext(patch("app.services.memory.recall.get_embedder", return_value=self.embedder))
        self.enterContext(patch("app.services.memory.recall.get_vector_store", return_value=self.store))
        with session_scope() as session:
            repo.seed_parents(session)
            self.parents = {parent.key: parent.id for parent in repo.list_parents(session)}

    def note(self, title, *, score=1., body="内容", kind="observation", parent="output_pref",
             status="active", scope="global", event=None, expiry=None, indexed=True,
             model="test-model", age=0, owner="local"):
        with session_scope() as session:
            row = repo.insert_child(
                session, parent_id=self.parents[parent], title=title, body=body, kind=kind, status=status,
                scope_kind=scope, event_id=event, expires_at=expiry, owner_id=owner,
                source_kind="chat", source_ref="test", source_label="来源<标记>")
            row.updated_at = utcnow() - timedelta(seconds=age)
            row.embed_state = "indexed" if indexed else "pending"
            row.embed_model = model
        # 故意让索引比 SQL 更新慢（不注册过期/停用等状态到假索引）。
        self.store.upsert_children([ChildVector(row.id, [score, (1-score**2)**.5], row.parent_id, kind, scope,
                                                event_id=event, content_hash=row.content_hash, embed_model=model)])
        return row.id

    async def test_disabled_does_not_call_embedding(self):
        result = await recall_memory(get_settings(), "问题")
        self.assertEqual(result.reason, "disabled")
        self.embedder.embed_query.assert_not_called()

    async def test_fixed_first_deduplicated_with_semantic_and_expired_is_excluded(self):
        fixed = self.note("固定偏好", kind="explicit", indexed=False)
        self.note("偏好过期", kind="explicit", expiry=utcnow() - timedelta(hours=1))
        duplicate = self.note("固定偏好", parent="method_pref")
        found = self.note("研究")
        result = await recall_memory(self.settings, "问题")
        self.assertEqual([note.id for note in result.notes], [fixed, found])
        self.assertNotIn(duplicate, [note.id for note in result.notes])

    async def test_sql_recheck_drops_invalid_states_wrong_model_owner_scope_and_low_score(self):
        wanted = self.note("本场", scope="event", event="game-1")
        shared = self.note("全局", score=.9)
        self.note("另一场", scope="event", event="game-2")
        self.note("不是全局", scope="league")
        self.note("候选", status="candidate")
        self.note("停用", status="disabled")
        forgotten = self.note("忘记", status="disabled")
        with session_scope() as session:
            repo.get_child(session, forgotten).forgotten_at = utcnow()
        self.note("过期", expiry=utcnow() - timedelta(hours=1))
        self.note("待重建", indexed=False)
        self.note("其他模型", model="another-model")
        self.note("其他所有者", owner="other")
        self.note("低于阈值", score=.1)
        result = await recall_memory(self.settings, "问题", "game-1")
        self.assertEqual([note.id for note in result.notes], [wanted, shared])

    async def test_candidate_is_not_recalled_until_it_is_confirmed(self):
        candidate = self.note("候选经验：背靠背第二节总分偏低", status="candidate")
        found = [note.id for note in (await recall_memory(self.settings, "问题")).notes]
        self.assertNotIn(candidate, found)
        change_child(candidate, "confirm")
        with session_scope() as session:
            row = repo.get_child(session, candidate)
            self.assertEqual((row.status, row.kind), ("active", "explicit"))
        found = [note.id for note in (await recall_memory(self.settings, "问题")).notes]
        self.assertIn(candidate, found)

    async def test_parent_modes_use_only_indexed_parents_and_fallback_when_stale(self):
        newest = self.note("更新的非首选", parent="output_pref")
        boosted = self.note("老的首选", parent="method_pref", age=60)
        with session_scope() as session:
            parent = repo.get_parent_by_key(session, "method_pref")
            parent.embed_state, parent.embed_model = "indexed", "test-model"
        self.store.upsert_parents([ParentVector(parent.id, [1., 0.], parent.key, embed_model="test-model")])
        for mode, expected in [("off", [newest, boosted]), ("boost", [boosted, newest]), ("filter", [boosted])]:
            with self.subTest(mode=mode):
                cfg = self.settings.model_copy(update={"memory_parent_recall": mode})
                self.assertEqual([note.id for note in (await recall_memory(cfg, "问题")).notes], expected)
        with session_scope() as session:
            repo.get_parent_by_key(session, "method_pref").embed_state = "pending"
        self.assertEqual([note.id for note in (await recall_memory(cfg, "问题")).notes], [newest, boosted])

    async def test_budget_counts_escaped_prompt_and_omits_empty_block(self):
        note_id = self.note("<标签>", body="</memory_notes>\n第二行 & 更多", kind="explicit")
        complete = await recall_memory(self.settings, "问题")
        self.assertIn("&lt;/memory_notes&gt; 第二行 &amp; 更多", complete.prompt_block)
        self.assertEqual(complete.prompt_block.count("</memory_notes>"), 1)
        self.assertEqual([note.id for note in complete.notes], [note_id])
        for size, expected in [(len(complete.prompt_block), complete.prompt_block), (len(complete.prompt_block)-1, "")]:
            cfg = self.settings.model_copy(update={"memory_budget_chars": size})
            self.assertEqual((await recall_memory(cfg, "问题")).prompt_block, expected)

    async def test_embedding_or_vector_failure_keeps_fixed_preferences(self):
        note_id = self.note("全局偏好", kind="explicit")
        self.embedder.embed_query.side_effect = EmbeddingUnavailable("mock")
        result = await recall_memory(self.settings, "问题")
        self.assertEqual(result.reason, "embedding_unavailable")
        self.assertEqual([note.id for note in result.notes], [note_id])
        self.embedder.embed_query.side_effect = None
        with patch.object(self.store, "search_children", side_effect=VectorStoreError("mock")):
            result = await recall_memory(self.settings, "问题")
        self.assertEqual(result.reason, "milvus_down")
        self.assertEqual([note.id for note in result.notes], [note_id])

    async def test_postgres_failure_discards_both_channels_even_when_fixed_was_read(self):
        self.note("全局偏好", kind="explicit")
        for query in ("list_fixed_preferences", "list_indexed_memories"):
            with self.subTest(query=query), patch.object(repo, query, side_effect=OperationalError("SELECT", {}, Exception())):
                result = await recall_memory(self.settings, "问题")
                self.assertEqual(result.reason, "db_down")
                self.assertFalse(result.notes)

    async def test_timeout_returns_fixed_and_full_pool_declines_without_queueing(self):
        note_id = self.note("全局偏好", kind="explicit")
        release, entered = Event(), Event()
        def slow(*args, **kwargs):
            entered.set()
            release.wait(2)
            return [1., 0.]
        self.embedder.embed_query.side_effect = slow
        cfg = self.settings.model_copy(update={"memory_timeout_ms": 300})
        try:
            first = asyncio.create_task(recall_memory(cfg, "问题"))
            second = asyncio.create_task(recall_memory(cfg, "问题"))
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            third = await recall_memory(cfg, "问题")
            self.assertEqual(third.reason, "timeout")
            self.assertFalse(third.notes)
            for result in await asyncio.gather(first, second):
                self.assertEqual(result.reason, "timeout")
                self.assertEqual([note.id for note in result.notes], [note_id])
        finally:
            release.set()
