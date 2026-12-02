"""聊天记忆灰度与存档回归，不调用模型或外部数据。"""

import _isolation  # noqa: F401
import unittest
from unittest.mock import AsyncMock, patch

from pydantic import SecretStr

from app.core.config import get_settings
from app.schemas.chat import ChatRequest, ChatResponse
from app.schemas.odds import OddsBoard
from app.services.chat import service
from app.services.memory.recall import RecallResult, RecalledNote


class ChatMemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.request = ChatRequest(messages=[{"role": "user", "content": "怎么分析？"}])
        self.settings = get_settings().model_copy(update={
            "model_name": "mock", "model_base_url": "https://example.invalid/v1", "model_api_key": SecretStr("mock")})
        self.enterContext(patch.object(service, "read_board", return_value=OddsBoard(status="unavailable", message="测试")))
        self.archive = self.enterContext(patch.object(service.applog, "save_archive"))
        self.events = self.enterContext(patch.object(service.applog, "event"))
        self.reply = ChatResponse(reply="模拟回答", model="mock")
        self.note = RecalledNote("memory-id", .6, "测试资料不应持久化到提示词存档")

    def recall_logs(self):
        return [call.kwargs for call in self.events.call_args_list if call.args[1] == "memory.recall"]

    async def test_off_matches_existing_prompt_and_does_not_retrieve(self):
        with patch.object(service, "datetime", wraps=service.datetime) as clock:
            clock.now.return_value = service.datetime.fromisoformat("2026-11-18T12:00:00+08:00")
            baseline = await service.build_instructions(self.request)
            with patch.object(service, "request_model", AsyncMock(return_value=self.reply)) as model:
                await service.chat(self.request, self.settings)
            self.assertEqual(model.call_args.args[2], baseline)
        self.assertEqual(self.recall_logs()[0]["reason"], "disabled")
        self.assertNotIn("memory_ids", self.archive.call_args.args[1])

    async def test_shadow_observes_matches_without_sending_or_archiving_them(self):
        cfg = self.settings.model_copy(update={"memory_mode": "shadow"})
        with patch.object(service, "recall_memory", AsyncMock(return_value=RecallResult((self.note,), 1))) as recall, \
                patch.object(service, "request_model", AsyncMock(return_value=self.reply)) as model:
            await service.chat(self.request, cfg)
        recall.assert_awaited_once_with(cfg, "怎么分析？", None)
        self.assertNotIn("<memory_notes", model.call_args.args[2])
        self.assertEqual(self.archive.call_args.args[1]["memory_ids"], [])
        log, = self.recall_logs()
        self.assertEqual(log["ids"], ["memory-id"])
        self.assertFalse(log["injected"])

    async def test_recall_query_truncates_previous_two_messages(self):
        cfg = self.settings.model_copy(update={"memory_mode": "shadow", "memory_query_context_chars": 3})
        request = ChatRequest(messages=[{"role": "user", "content": "上一个问题"},
                                        {"role": "assistant", "content": "它的回答"},
                                        {"role": "user", "content": "那之后呢？"}])
        with patch.object(service, "recall_memory", AsyncMock(return_value=RecallResult(reason="empty"))) as recall, \
                patch.object(service, "request_model", AsyncMock(return_value=self.reply)):
            await service.chat(request, cfg)
        recall.assert_awaited_once_with(cfg, "那之后呢？\n上一个\n它的回", None)

    async def test_on_stream_sends_notes_in_order_but_archives_only_the_reference(self):
        cfg = self.settings.model_copy(update={"memory_mode": "on"})
        prompts = []
        async def fake_stream(settings, messages, instructions):
            prompts.append(instructions)
            yield self.reply
        result = RecallResult((self.note,), 1, "milvus_down", 20)
        with patch.object(service, "recall_memory", AsyncMock(return_value=result)), \
                patch.object(service, "stream_model", fake_stream):
            stream = await service.prepare_stream(self.request, cfg)
            self.assertTrue(any(item.startswith("event: done") for item in [item async for item in stream]))
        prompt, = prompts
        self.assertLess(prompt.index("当前北京时间"), prompt.index("<memory_notes>"))
        self.assertLess(prompt.index("</memory_notes>"), prompt.index("<saved_odds_snapshot>"))
        self.assertIn(self.note.line, prompt)
        archived = self.archive.call_args.args[1]
        self.assertNotIn(self.note.line, archived["instructions"])
        self.assertRegex(archived["instructions"], r'<memory_notes ids="memory-id" sha256="[0-9a-f]{12}"/>')
        self.assertEqual(archived["memory_ids"], ["memory-id"])
        self.assertEqual(archived["memory_recall_ms"], 20)
        log, = self.recall_logs()
        self.assertTrue(log["partial"])
        self.assertNotIn(self.note.line, str(log))

    async def test_unexpected_recall_error_leaves_chat_running(self):
        cfg = self.settings.model_copy(update={"memory_mode": "on"})
        with patch.object(service, "recall_memory", AsyncMock(side_effect=RuntimeError("敏感错误内容"))), \
                patch.object(service, "request_model", AsyncMock(return_value=self.reply)) as model:
            answer = await service.chat(self.request, cfg)
            # 回答本身不变，只是多了本轮耗时这类展示字段。
            self.assertEqual((answer.reply, answer.model, answer.usage), (self.reply.reply, self.reply.model, self.reply.usage))
        self.assertNotIn("<memory_notes", model.call_args.args[2])
        log, = self.recall_logs()
        self.assertEqual(log["reason"], "error")
        self.assertNotIn("敏感错误内容", str(log))
