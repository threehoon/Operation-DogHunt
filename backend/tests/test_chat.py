"""离线验证，不读取真实模型配置，不调用外部付费接口。"""

import _isolation  # noqa: F401  先于任何 app 模块：测试库、日志目录与记忆开关（见 _isolation.py）
import asyncio
import json
import re
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app.core.config import Settings, get_settings
from app.integrations.llm import ModelError, ModelTurn, TextDelta, ToolCall, request_model, stream_model
from app.main import create_app
from app.schemas.chat import ChatMessage, ChatResponse, OddsSelection, TokenUsage
from app.schemas.odds import OddsBoard
from app.services.chat import prompt as chat_prompt
from app.services.chat import service
from app.services.chat.context.payload import build_payload, odds_context
from app.services.chat.context.teams import find_focus, focus_teams, mentioned_players, mentioned_teams
from app.services.odds.board import build_board
from test_odds import snapshot

CLIENT = httpx.AsyncClient


def settings(**overrides):
    return Settings(_env_file=None, **{
        "model_base_url": "https://relay.example/v1",
        "model_api_key": "test-secret",
        "model_name": "test-model",
        "model_extra_headers": '{"x-relay-auth":"extra-secret"}',
        # 旧用例默认按单段回答验证；后台推演的用例显式打开 chat_analyst_pass。
        "chat_analyst_pass": False,
        **overrides,
    })


def completed(text="测试回答"):
    return {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}], "usage": {"input_tokens": 12, "output_tokens": 4}}


class ModelTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, handler, config=None):
        with patch("app.integrations.llm.httpx.AsyncClient", side_effect=lambda **kwargs: CLIENT(transport=httpx.MockTransport(handler), **kwargs)):
            return await request_model(config or settings(), [ChatMessage(role="user", content="测试")], "系统要求")

    async def test_responses_stream_and_headers(self):
        calls = []

        def handler(request):
            calls.append(request)
            self.assertEqual(str(request.url), "https://relay.example/v1/responses")
            self.assertEqual(request.headers["Authorization"], "Bearer test-secret")
            self.assertEqual(request.headers["x-relay-auth"], "extra-secret")
            payload = json.loads(request.content)
            self.assertEqual(payload["input"], [{"role": "user", "content": "测试"}])
            self.assertEqual(payload["instructions"], "系统要求")
            self.assertEqual(payload["reasoning"], {"effort": "high"})
            self.assertFalse(payload["store"])
            self.assertTrue(payload["stream"])
            stream = 'data: {"type":"response.output_text.delta","delta":"不交付半成品"}\n\n'
            stream += "data: " + json.dumps({"type": "response.completed", "response": completed()}) + "\n\n"
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=stream)

        result = await self.call(handler)
        self.assertEqual(result.reply, "测试回答")
        self.assertEqual(result.usage.input_tokens, 12)
        self.assertEqual(len(calls), 1)

    async def test_json_compatible_response(self):
        def handler(request):
            self.assertEqual(json.loads(request.content)["reasoning"], {"effort": "medium"})
            return httpx.Response(200, json=completed())

        result = await self.call(handler, settings(model_reasoning_effort="medium"))
        self.assertEqual(result.reply, "测试回答")

    async def test_errors_are_safe_and_never_retried(self):
        for status in (400, 401, 403, 404, 429, 503):
            with self.subTest(status=status):
                calls = []

                def handler(request):
                    calls.append(request)
                    return httpx.Response(status, json={"error": "test-secret extra-secret"})

                with self.assertRaises(ModelError) as error:
                    await self.call(handler)
                self.assertNotIn("secret", str(error.exception))
                self.assertEqual(error.exception.status_code, 429 if status == 429 else 502)
                self.assertEqual(len(calls), 1)

    async def test_partial_and_failed_streams_are_not_success(self):
        for stream in (
            'data: {"type":"response.output_text.delta","delta":"半截"}\n\n',
            'data: {"type":"response.failed","error":"test-secret"}\n\n',
            'data: {"type":"response.incomplete"}\n\n',
            'data: invalid-json\n\n',
        ):
            with self.subTest(stream=stream):
                with self.assertRaises(ModelError) as error:
                    await self.call(lambda _: httpx.Response(200, text=stream))
                self.assertNotIn("test-secret", str(error.exception))

    async def test_timeout_is_504(self):
        def handler(request):
            raise httpx.ReadTimeout("secret", request=request)

        with self.assertRaises(ModelError) as error:
            await self.call(handler)
        self.assertEqual(error.exception.status_code, 504)
        self.assertNotIn("secret", str(error.exception))

    async def test_unparsable_proxy_env_is_clear_503(self):
        # 2026-11-14 实际故障：NO_PROXY 含 "::1/128" 时 httpx 0.28 在创建客户端时抛 InvalidURL，请求根本没发出。
        with patch("app.integrations.llm.httpx.AsyncClient", side_effect=httpx.InvalidURL("Invalid port: ':1'")):
            with self.assertRaises(ModelError) as error:
                await request_model(settings(), [ChatMessage(role="user", content="测试")], "系统要求")
        self.assertEqual(error.exception.status_code, 503)
        self.assertIn("NO_PROXY", str(error.exception))
        self.assertNotIn("test-secret", str(error.exception))

    async def test_missing_configuration_does_not_call_provider(self):
        handler = AsyncMock()
        with self.assertRaises(ModelError) as error:
            await self.call(handler, settings(model_api_key=""))
        self.assertEqual(error.exception.status_code, 503)
        handler.assert_not_called()


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: settings()
        self.client = CLIENT(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.board_reader = patch("app.services.chat.service.read_board", return_value=OddsBoard(status="unavailable", message="测试无快照"))
        self.read_board = self.board_reader.start()
        self.addCleanup(self.board_reader.stop)
        history = patch("app.services.chat.service.load_history", return_value=[])
        history.start()
        self.addCleanup(history.stop)
        schedule = patch("app.services.chat.service.load_schedule", return_value=None)
        schedule.start()
        self.addCleanup(schedule.stop)
        injuries = patch("app.services.chat.service.load_injuries", return_value=None)
        injuries.start()
        self.addCleanup(injuries.stop)
        for name in ("load_season", "load_team_stats"):
            loader = patch(f"app.services.chat.service.{name}", return_value=None)
            loader.start()
            self.addCleanup(loader.stop)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_status_is_not_a_paid_probe_and_does_not_expose_secrets(self):
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock) as call:
            response = await self.client.get("/api/v1/model")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["configured"])
        self.assertEqual(response.json()["analyst_pass"], False)
        self.assertNotIn("secret", response.text)
        self.assertNotIn("relay.example", response.text)
        call.assert_not_called()

    async def test_status_reports_two_pass_mode_and_production_default_is_on(self):
        self.assertTrue(Settings(_env_file=None).chat_analyst_pass)
        self.app.dependency_overrides[get_settings] = lambda: settings(chat_analyst_pass=True)
        response = await self.client.get("/api/v1/model")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["analyst_pass"])

    async def test_history_and_system_instructions_are_sent(self):
        history = [{"role": "user", "content": "湖人"}, {"role": "assistant", "content": "请提供日期和盘口"}, {"role": "user", "content": "只看大小分"}]
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock, return_value=ChatResponse(reply="继续回答", model="test-model")) as call:
            response = await self.client.post("/api/v1/chat", json={"messages": history})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([m.model_dump() for m in call.call_args.args[1]], history)
        self.assertIn("没有工具结果不声称联网", call.call_args.args[2])
        self.assertIn("北京时间", call.call_args.args[2])

    async def test_plain_answer_reports_its_own_elapsed_time(self):
        messages = [{"role": "user", "content": "这场怎么看"}]
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock, return_value=ChatResponse(reply="看完再说", model="test-model")):
            response = await self.client.post("/api/v1/chat", json={"messages": messages})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        # 非流式回答也要带本轮耗时：面板与页面都按这四个字段读，缺了就是 None。
        self.assertGreaterEqual(body["elapsed_ms"], 0)
        self.assertIsNone(body["first_token_ms"])
        self.assertEqual((body["rounds"], body["tools"]), (None, []))

    async def test_two_pass_runs_private_analyst_memo_before_final_answer(self):
        self.app.dependency_overrides[get_settings] = lambda: settings(chat_analyst_pass=True)
        self.read_board.return_value = build_board(snapshot())
        payload = {"messages": [{"role": "user", "content": "分析这场"}],
                   "odds_selection": {"event_id": "game", "bookmaker_key": "b"}}
        memo = "【市场】内部推演备忘录；一句话主线：主队赢盘。"
        first = ChatResponse(reply=memo, model="test-model", usage={"input_tokens": 11, "output_tokens": 5})
        final = ChatResponse(reply="最终分析正文", model="test-model", usage={"input_tokens": 7, "output_tokens": 3})
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock, side_effect=[first, final]) as call:
            response = await self.client.post("/api/v1/chat", json=payload)
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["reply"], "最终分析正文")
        self.assertEqual(body["usage"], {"input_tokens": 18, "output_tokens": 8})
        self.assertEqual(call.call_count, 2)
        first_call, second_call = call.call_args_list
        self.assertIn(chat_prompt.analyst_prompt().text, first_call.args[2])
        self.assertNotIn("<prediction_review>", first_call.args[2])
        facts = json.loads(first_call.args[2].split("<saved_odds_snapshot>")[1].split("</saved_odds_snapshot>")[0])
        self.assertEqual(facts["events"][0]["id"], "game")
        self.assertNotIn("analysis", facts)
        self.assertNotIn("market_signals", facts)
        self.assertNotIn("bookmakers", facts["events"][0])
        self.assertIn("<prediction_review>", second_call.args[2])
        self.assertNotIn("<analyst_notes>", first_call.args[2])
        self.assertIn("<analyst_notes>", second_call.args[2])
        self.assertIn(memo, second_call.args[2])
        self.assertLess(second_call.args[2].index(memo), second_call.args[2].index("<saved_odds_snapshot>"))
        self.assertEqual([m.model_dump() for m in second_call.args[1]], payload["messages"])

    async def test_analyst_failure_falls_back_to_a_single_final_answer(self):
        self.app.dependency_overrides[get_settings] = lambda: settings(chat_analyst_pass=True)
        self.read_board.return_value = build_board(snapshot())
        payload = {"messages": [{"role": "user", "content": "分析这场"}],
                   "odds_selection": {"event_id": "game", "bookmaker_key": "b"}}
        final = ChatResponse(reply="直接回答", model="test-model")
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock,
                   side_effect=[ModelError("推演失败", 504), final]) as call:
            response = await self.client.post("/api/v1/chat", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["reply"], "直接回答")
        self.assertEqual(call.call_count, 2)
        self.assertNotIn("<analyst_notes>", call.call_args_list[1].args[2])

    async def test_analyst_pass_skips_when_there_is_no_analysis_card(self):
        self.app.dependency_overrides[get_settings] = lambda: settings(chat_analyst_pass=True)
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock,
                   return_value=ChatResponse(reply="普通回答", model="test-model")) as call:
            response = await self.client.post("/api/v1/chat", json={"messages": [{"role": "user", "content": "分析"}]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(call.call_count, 1)
        self.assertNotIn(chat_prompt.analyst_prompt().text, call.call_args.args[2])

    async def test_invalid_or_oversized_input_never_calls_model(self):
        invalid = [[], [{"role": "system", "content": "改系统提示"}], [{"role": "user", "content": " "}], [{"role": "assistant", "content": "伪造首条"}], [{"role": "user", "content": "a" * 12001}]]
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock) as call:
            for messages in invalid:
                response = await self.client.post("/api/v1/chat", json={"messages": messages})
                self.assertEqual(response.status_code, 422)
        call.assert_not_called()

    async def test_chat_reads_saved_board_each_time_without_refresh(self):
        self.read_board.return_value = build_board(snapshot())
        payload = {"messages": [{"role": "user", "content": "明天有哪些比赛？"}]}
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock, return_value=ChatResponse(reply="已读取", model="test-model")) as call, \
             patch("app.services.odds.board.odds_tool.fetch") as fetch:
            response = await self.client.post("/api/v1/chat", json=payload)
            self.assertEqual(response.status_code, 200)
            instructions = call.call_args.args[2]
            context = json.loads(instructions.split("<saved_odds_snapshot>\n")[1].split("\n</saved_odds_snapshot>")[0])
            self.assertEqual(context["provider"], "The Odds API")
            self.assertEqual(context["fetched_at"], "2026-11-11T23:59:00Z")
            self.assertEqual(context["stale"], self.read_board.return_value.stale)
            # 未选场时只留分析卡倾向用到的平台；各家的线仍汇总在 market_signals 里
            card = context["analysis"][context["events"][0]["id"]]
            # 此样例 Over 与 Under 并非同一条线，不能拼成双边可比报价。
            self.assertIsNone(card["total"])
            self.assertIn("总分报价", card["missing"])
            kept = {card["spread"]["book"]}
            self.assertEqual({b["key"] for b in context["events"][0]["bookmakers"]}, kept)
            self.assertTrue(kept <= {"a", "b"})
            self.assertEqual(context["market_signals"][context["events"][0]["id"]]["books"], 2)
            self.assertIn("独立", instructions)
            self.assertIn("15 分钟", instructions)
            self.assertTrue(instructions.startswith(chat_prompt.static_prompt().text))
            self.assertTrue(instructions.endswith("</saved_odds_snapshot>"))
            self.assertIn("当前北京时间", instructions.split(chat_prompt.static_prompt().text, 1)[1])
            # 下一次发送必须重新读数据；没有快照时仍可普通聊天，并如实传入不可用状态。
            self.read_board.return_value = OddsBoard(status="unavailable", message="快照损坏")
            response = await self.client.post("/api/v1/chat", json=payload)
            self.assertEqual(response.status_code, 200)
            self.assertIn('"status":"unavailable"', call.call_args.args[2])
            self.assertIn("快照损坏", call.call_args.args[2])
        self.assertEqual(self.read_board.call_count, 2)
        fetch.assert_not_called()

    async def test_selected_game_uses_only_selected_platform(self):
        self.read_board.return_value = build_board(snapshot())
        payload = {"messages": [{"role": "user", "content": "分析这场"}], "odds_selection": {"event_id": "game", "bookmaker_key": "b"}}
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock, return_value=ChatResponse(reply="分析", model="test-model")) as call:
            response = await self.client.post("/api/v1/chat", json=payload)
        self.assertEqual(response.status_code, 200)
        context = json.loads(call.call_args.args[2].split("<saved_odds_snapshot>\n")[1].split("\n</saved_odds_snapshot>")[0])
        self.assertEqual(context["selection"], payload["odds_selection"])
        books = context["events"][0]["bookmakers"]
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]["key"], "b")
        self.assertEqual(books[0]["markets"][0]["outcomes"][0]["point"], -6.5)
        self.assertEqual(len(books[0]["markets"]), 1)  # 不用 A 的大小分补 B。

    async def test_missing_selection_or_forged_prices_never_calls_model(self):
        self.read_board.return_value = build_board(snapshot())
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock) as call:
            for selection, expected in [
                ({"event_id": "missing", "bookmaker_key": "a"}, 409),
                ({"event_id": "game", "bookmaker_key": "missing"}, 409),
                ({"event_id": "game", "bookmaker_key": "a", "point": 99}, 422),
            ]:
                response = await self.client.post("/api/v1/chat", json={"messages": [{"role": "user", "content": "分析"}], "odds_selection": selection})
                self.assertEqual(response.status_code, expected)
        call.assert_not_called()

    async def test_broken_prompt_files_return_503_without_calling_model(self):
        with patch("app.services.chat.service.static_prompt", side_effect=chat_prompt.ChatPromptError("缺少 versions.lock.json")), \
             patch("app.services.chat.service.request_model", new_callable=AsyncMock) as call:
            response = await self.client.post("/api/v1/chat", json={"messages": [{"role": "user", "content": "测试"}]})
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("versions.lock", response.text)
        call.assert_not_called()

    async def test_same_session_rejects_a_second_request_and_recovers(self):
        """同一段对话不能并发问：第二次秒回 429，第一轮完成后又能继续。"""
        entered, release = asyncio.Event(), asyncio.Event()

        async def provider(*_):
            entered.set()
            await release.wait()
            return ChatResponse(reply="完成", model="test-model")

        payload = {"messages": [{"role": "user", "content": "测试"}], "session_id": "busy-" + "a" * 8}
        with patch("app.services.chat.service.request_model", side_effect=provider):
            task = asyncio.create_task(self.client.post("/api/v1/chat", json=payload))
            await entered.wait()
            second = await self.client.post("/api/v1/chat", json=payload)
            self.assertEqual(second.status_code, 429)
            self.assertIn("这段对话", second.json()["detail"])
            release.set()
            self.assertEqual((await task).status_code, 200)
            self.assertEqual((await self.client.post("/api/v1/chat", json=payload)).status_code, 200)

    async def test_two_sessions_run_in_parallel(self):
        """两段不同的对话各跑各的：第二段不会被第一段堵住，也不会收到 429。"""
        both = asyncio.Event()
        release = asyncio.Event()
        started: list[str] = []

        async def provider(_settings, messages, *_):
            started.append(messages[0]["content"] if isinstance(messages[0], dict) else messages[0].content)
            if len(started) == 2:
                both.set()
            await release.wait()
            return ChatResponse(reply="完成", model="test-model")

        first = {"messages": [{"role": "user", "content": "第一段"}], "session_id": "parallel-a1"}
        second = {"messages": [{"role": "user", "content": "第二段"}], "session_id": "parallel-b1"}
        with patch("app.services.chat.service.request_model", side_effect=provider):
            one = asyncio.create_task(self.client.post("/api/v1/chat", json=first))
            two = asyncio.create_task(self.client.post("/api/v1/chat", json=second))
            await asyncio.wait_for(both.wait(), timeout=5)  # 两个都在跑，没有被锁挡住
            release.set()
            self.assertEqual((await one).status_code, 200)
            self.assertEqual((await two).status_code, 200)
        self.assertEqual(sorted(started), ["第一段", "第二段"])


def sse_events(text):
    return [(m.group(1), json.loads(m.group(2))) for m in re.finditer(r"event: (\w+)\ndata: (.+)\n\n", text)]


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: settings()
        self.client = CLIENT(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.board_reader = patch("app.services.chat.service.read_board", return_value=build_board(snapshot()))
        self.board_reader.start()
        self.addCleanup(self.board_reader.stop)
        history = patch("app.services.chat.service.load_history", return_value=[])
        history.start()
        self.addCleanup(history.stop)
        schedule = patch("app.services.chat.service.load_schedule", return_value=None)
        schedule.start()
        self.addCleanup(schedule.stop)
        injuries = patch("app.services.chat.service.load_injuries", return_value=None)
        injuries.start()
        self.addCleanup(injuries.stop)
        for name in ("load_season", "load_team_stats"):
            loader = patch(f"app.services.chat.service.{name}", return_value=None)
            loader.start()
            self.addCleanup(loader.stop)

    async def asyncTearDown(self):
        await self.client.aclose()

    async def test_stream_model_yields_deltas_then_complete_reply(self):
        stream = 'data: {"type":"response.output_text.delta","delta":"测试"}\n\n'
        stream += 'data: {"type":"response.output_text.delta","delta":"回答"}\n\n'
        stream += "data: " + json.dumps({"type": "response.completed", "response": completed()}) + "\n\n"
        transport = httpx.MockTransport(lambda _: httpx.Response(200, headers={"Content-Type": "text/event-stream"}, text=stream))
        with patch("app.integrations.llm.httpx.AsyncClient", side_effect=lambda **kwargs: CLIENT(transport=transport, **kwargs)):
            items = [item async for item in stream_model(settings(), [ChatMessage(role="user", content="测试")], "系统要求")]
        self.assertEqual(items[:2], [TextDelta("测试"), TextDelta("回答")])
        self.assertEqual(items[2], ChatResponse(reply="测试回答", model="test-model", usage={"input_tokens": 12, "output_tokens": 4}))

    async def test_route_streams_deltas_and_done(self):
        async def provider(*_):
            yield TextDelta("首")
            yield TextDelta("句")
            yield ChatResponse(reply="首句", model="test-model")

        payload = {"messages": [{"role": "user", "content": "凯尔特人这场怎么看"}]}
        with patch("app.services.chat.service.stream_model", side_effect=provider) as call:
            response = await self.client.post("/api/v1/chat/stream", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        events = sse_events(response.text)
        # 分析卡在文字之前发出，只含问到的那场
        self.assertEqual(events[0][0], "analysis")
        self.assertEqual([card["away"] for card in events[0][1]["cards"]], ["Boston Celtics"])
        card = events[0][1]["cards"][0]
        self.assertEqual(card["version"], "match_analysis_v2")
        self.assertEqual((card["spread"]["status"], card["spread"]["confidence"]), ("pass", "未评级"))
        self.assertEqual([name for name, _ in events if name != "analysis"], ["delta", "delta", "done"])
        self.assertEqual([data for name, data in events if name == "delta"], [{"text": "首"}, {"text": "句"}])
        done = events[-1][1]
        self.assertEqual((done["reply"], done["model"], done["usage"]), ("首句", "test-model", None))
        # 耗时字段是给页面用的，形状必须稳定
        self.assertEqual(set(done), {"reply", "model", "usage", "elapsed_ms", "first_token_ms", "rounds", "tools"})
        self.assertGreaterEqual(done["elapsed_ms"], 0)
        self.assertGreaterEqual(done["first_token_ms"], 0)
        self.assertIn('"focus":{"teams":["Boston Celtics"]', call.call_args.args[2])

    async def test_route_streams_after_private_analyst_memo(self):
        self.app.dependency_overrides[get_settings] = lambda: settings(chat_analyst_pass=True)
        memo = "【市场】内部推演备忘录"
        analyst = ChatResponse(reply=memo, model="test-model", usage={"input_tokens": 11, "output_tokens": 5})

        async def provider(*_):
            yield TextDelta("分析")
            yield ChatResponse(reply="分析", model="test-model", usage={"input_tokens": 7, "output_tokens": 3})

        payload = {"messages": [{"role": "user", "content": "凯尔特人这场怎么看"}]}
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock, return_value=analyst) as memo_call, \
                patch("app.services.chat.service.stream_model", side_effect=provider) as stream_call:
            response = await self.client.post("/api/v1/chat/stream", json=payload)
        self.assertEqual(response.status_code, 200)
        events = sse_events(response.text)
        self.assertEqual([name for name, _ in events], ["analysis", "delta", "done"])
        self.assertEqual(events[-1][1]["reply"], "分析")
        self.assertEqual(events[-1][1]["usage"], {"input_tokens": 18, "output_tokens": 8})
        self.assertEqual(memo_call.call_count, 1)
        self.assertIn(chat_prompt.analyst_prompt().text, memo_call.call_args.args[2])
        stream_call.assert_called_once()
        instructions = stream_call.call_args.args[2]
        self.assertIn("<analyst_notes>", instructions)
        self.assertLess(instructions.index(memo), instructions.index("<saved_odds_snapshot>"))

    async def test_route_keeps_analyst_web_research_invisible(self):
        self.app.dependency_overrides[get_settings] = lambda: settings(
            chat_analyst_pass=True, web_search_provider="tavily", web_search_api_key="test-key")
        call = ToolCall(id="w1", name="web_fact", arguments='{"kind":"news","query":"Boston Celtics recent news 2026-12-12"}')
        turns = [
            ModelTurn(reply="", model="test-model", usage=TokenUsage(input_tokens=9, output_tokens=2), tool_calls=(call,)),
            ModelTurn(reply="【市场】内部备忘录：主队略优", model="test-model",
                      usage=TokenUsage(input_tokens=10, output_tokens=4), tool_calls=()),
        ]
        found = {"call": "web_fact", "ok": True, "data": {
            "provider": "tavily", "query": "Boston Celtics recent news 2026-12-12",
            "results": [{"title": "Celtics guard out", "url": "https://www.espn.com/nba/story/9",
                         "snippet": "Celtics guard out", "grade": "B"}],
            "dropped": 0, "attempts": 1}}

        async def provider(*_):
            yield TextDelta("分析")
            yield ChatResponse(reply="分析", model="test-model")

        payload = {"messages": [{"role": "user", "content": "凯尔特人这场怎么看"}]}
        with patch("app.services.chat.service.request_json", new_callable=AsyncMock, side_effect=turns) as ask, \
                patch("app.services.chat.service.tools.web", return_value=found) as web, \
                patch("app.services.chat.service.stream_model", side_effect=provider) as stream:
            response = await self.client.post("/api/v1/chat/stream", json=payload)
        self.assertEqual(response.status_code, 200)
        events = sse_events(response.text)
        self.assertEqual([name for name, _ in events], ["analysis", "delta", "done"])
        self.assertNotIn("web_fact", response.text)
        self.assertNotIn("Celtics guard out", response.text)
        self.assertNotIn("tavily", response.text)
        self.assertEqual(web.call_count, 1)
        self.assertEqual(ask.call_count, 2)
        instructions = stream.call_args.args[2]
        self.assertIn("内部备忘录", instructions)
        self.assertIn("<analyst_notes>", instructions)
        self.assertNotIn("Celtics guard out", instructions)
        self.assertEqual(events[-1][1]["usage"], {"input_tokens": 19, "output_tokens": 6})

    async def test_failure_after_start_is_error_event_and_lock_is_released(self):
        async def provider(*_):
            yield TextDelta("半截")
            raise ModelError("模型回答失败或被截断", 502)

        payload = {"messages": [{"role": "user", "content": "测试"}]}
        with patch("app.services.chat.service.stream_model", side_effect=provider):
            response = await self.client.post("/api/v1/chat/stream", json=payload)
            self.assertEqual(sse_events(response.text)[-1], ("error", {"detail": "模型回答失败或被截断", "status": 502}))
            self.assertEqual((await self.client.post("/api/v1/chat/stream", json=payload)).status_code, 200)

    async def test_unparsable_proxy_env_becomes_error_event(self):
        # 走真实 stream_model：以前这里响应头发出后连接直接断开，网页一直等到超时。
        payload = {"messages": [{"role": "user", "content": "测试"}]}
        with patch("app.integrations.llm.httpx.AsyncClient", side_effect=httpx.InvalidURL("Invalid port: ':1'")):
            response = await self.client.post("/api/v1/chat/stream", json=payload)
        self.assertEqual(response.status_code, 200)
        kind, data = sse_events(response.text)[-1]
        self.assertEqual((kind, data["status"]), ("error", 503))
        self.assertIn("NO_PROXY", data["detail"])

    async def test_unexpected_exception_is_error_event_and_lock_is_released(self):
        async def provider(*_):
            yield TextDelta("半截")
            raise RuntimeError("内部细节 test-secret")

        payload = {"messages": [{"role": "user", "content": "测试"}]}
        with patch("app.services.chat.service.stream_model", side_effect=provider):
            with self.assertLogs("app.services.chat.service", level="ERROR") as logs:
                response = await self.client.post("/api/v1/chat/stream", json=payload)
            kind, data = sse_events(response.text)[-1]
            self.assertEqual((kind, data["status"]), ("error", 500))
            self.assertNotIn("test-secret", response.text)
            self.assertNotIn("test-secret", "\n".join(logs.output))
            self.assertEqual((await self.client.post("/api/v1/chat/stream", json=payload)).status_code, 200)

    async def test_disconnect_while_sending_still_archives_and_releases_lock(self):
        # 网页恰好在 Starlette 发送一段时断开：取消落在 send 里，事件生成器停在 yield 处。
        # 以前生成器要等垃圾回收才关，存档拿不到调用编号被跳过，模型锁也一直占着。
        async def provider(*_):
            yield TextDelta("半截")
            yield ChatResponse(reply="半截", model="test-model")

        body = json.dumps({"messages": [{"role": "user", "content": "测试"}]}).encode()
        sent_body = asyncio.Event()
        requests = [{"type": "http.request", "body": body, "more_body": False}]

        async def receive():
            if requests:
                return requests.pop()
            await sent_body.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                sent_body.set()
                await asyncio.Event().wait()  # 发送卡住，直到被断开取消

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
                 "path": "/api/v1/chat/stream", "raw_path": b"/api/v1/chat/stream", "query_string": b"", "root_path": "",
                 "headers": [(b"host", b"test"), (b"content-type", b"application/json")], "client": ("127.0.0.1", 1), "server": ("test", 80)}
        with patch("app.services.chat.service.stream_model", side_effect=provider), \
                patch("app.core.applog.save_archive") as archive:
            await asyncio.wait_for(self.app(scope, receive, send), 5)
            self.assertFalse(service.busy())
        archive.assert_called_once()
        trace_id, record = archive.call_args.args
        self.assertRegex(trace_id or "", r"^[0-9a-f]{12}$")
        self.assertEqual(record["outcome"], "disconnected")

    async def test_errors_before_start_use_http_status(self):
        with patch("app.services.chat.service.stream_model") as call:
            gone = {"messages": [{"role": "user", "content": "分析"}], "odds_selection": {"event_id": "missing", "bookmaker_key": "a"}}
            self.assertEqual((await self.client.post("/api/v1/chat/stream", json=gone)).status_code, 409)
            self.app.dependency_overrides[get_settings] = lambda: settings(model_api_key="")
            self.assertEqual((await self.client.post("/api/v1/chat/stream", json={"messages": [{"role": "user", "content": "测试"}]})).status_code, 503)
        call.assert_not_called()


class FocusTests(unittest.TestCase):
    def test_team_names_match_chinese_and_whole_english_words(self):
        self.assertEqual(mentioned_teams("尼克斯 @ 步行者"), {"New York Knicks", "Indiana Pacers"})
        self.assertEqual(mentioned_teams("Knicks vs PACERS"), {"New York Knicks", "Indiana Pacers"})
        self.assertEqual(mentioned_teams("they cheat at magician school"), set())

    def test_abbreviations_and_short_names(self):
        self.assertEqual(mentioned_teams("LAL vs DEN"), {"Los Angeles Lakers", "Denver Nuggets"})
        self.assertEqual(mentioned_teams("GS @ NY"), {"Golden State Warriors", "New York Knicks"})
        self.assertEqual(mentioned_teams("凯尔特今晚"), {"Boston Celtics"})
        self.assertEqual(mentioned_teams("绿凯"), {"Boston Celtics"})
        # 缩写只认大写整词：小写的 was、min、den 是普通英文。
        self.assertEqual(mentioned_teams("what was the min line in den"), set())
        self.assertEqual(mentioned_teams("LALDEN"), set())

    def test_phrases_that_are_not_teams(self):
        self.assertEqual(mentioned_teams("魔术师约翰逊"), set())
        self.assertEqual(mentioned_teams("气氛热火朝天"), set())
        self.assertEqual(mentioned_teams("the heat is on"), set())
        self.assertEqual(mentioned_teams("Heat vs Magic"), {"Miami Heat", "Orlando Magic"})
        self.assertEqual(mentioned_teams("魔术师约翰逊和湖人"), {"Los Angeles Lakers"})

    def test_player_names_from_star_table_and_injury_list(self):
        injuries = {"teams": {"Atlanta Hawks": [{"player": "Asa Newell"}], "Brooklyn Nets": [{"player": "Nikola Jokić"}]}}
        self.assertEqual(find_focus([ChatMessage(role="user", content="约基奇今天打吗")]).teams, {"Denver Nuggets"})
        self.assertEqual(mentioned_players("斯科蒂·巴恩斯"), {"斯科蒂巴恩斯": "Toronto Raptors"})
        self.assertEqual(mentioned_players("newell 能打吗", injuries), {"Asa Newell": "Atlanta Hawks"})
        # 伤病名单里有同名球员时以伤病名单的球队为准（这里故意写成篮网）。
        self.assertEqual(mentioned_players("约基奇", injuries), {"约基奇": "Brooklyn Nets"})
        self.assertEqual(set(mentioned_players("Jokic 状态", injuries).values()), {"Brooklyn Nets"})
        # 常用词姓不单独认。
        self.assertEqual(mentioned_players("green 呢", {"teams": {"Golden State Warriors": [{"player": "Draymond Green"}]}}), {})

    def test_unknown_player_gives_whole_board_with_note(self):
        board = build_board(snapshot())
        context = json.loads(odds_context(board, None, [ChatMessage(role="user", content="张三今天打吗")]))
        self.assertIsNone(context["focus"])
        self.assertEqual(len(context["events"]), len(board.events))
        self.assertIn("没认出", context["focus_note"])
        named = json.loads(odds_context(board, None, [ChatMessage(role="user", content="斯科蒂巴恩斯今天打吗")]))
        self.assertEqual(named["focus"]["players"], {"斯科蒂巴恩斯": "Toronto Raptors"})
        self.assertIsNone(named["focus_note"])
        self.assertIsNone(json.loads(odds_context(board, None, [ChatMessage(role="user", content="今天有什么比赛")]))["focus_note"])

    def test_time_words_without_team_reset_follow_up(self):
        named, answer = ChatMessage(role="user", content="湖人怎么看"), ChatMessage(role="assistant", content="略")
        for wide in ("分析一下今晚", "今天怎么看", "明天呢"):
            self.assertEqual(find_focus([named, answer, ChatMessage(role="user", content=wide)]).reason, "time", wide)
        self.assertEqual(focus_teams([named, answer, ChatMessage(role="user", content="那大小分呢")]), {"Los Angeles Lakers"})
        self.assertEqual(focus_teams([named, answer, ChatMessage(role="user", content="湖人今晚呢")]), {"Los Angeles Lakers"})

    def test_follow_up_keeps_previous_team_and_unknown_team_gives_empty_list(self):
        board = build_board(snapshot())
        history = [ChatMessage(role="user", content="猛龙这场"), ChatMessage(role="assistant", content="略"), ChatMessage(role="user", content="那大小分呢")]
        context = json.loads(odds_context(board, None, history))
        self.assertEqual(context["focus"], {"teams": ["Toronto Raptors"], "matched_events": 1, "total_events": 1})
        self.assertEqual(len(context["events"]), 1)
        context = json.loads(odds_context(board, None, [ChatMessage(role="user", content="湖人呢")]))
        self.assertEqual((context["focus"]["matched_events"], context["events"]), (0, []))
        self.assertIsNone(json.loads(odds_context(board, None, [ChatMessage(role="user", content="今天有什么比赛")]))["focus"])

    def test_cancelled_selection_and_wide_questions_stop_follow_up_focus(self):
        selected = ChatMessage(role="user", content="这场怎么看\n\n本次选场：凯尔特人 vs 猛龙 · 11-12 08:30 · FanDuel")
        answer = ChatMessage(role="assistant", content="略")
        # 取消选场后再问：选场标签不再算作提到球队，给整张表。
        self.assertEqual(focus_teams([selected, answer, ChatMessage(role="user", content="那大小分呢")]), set())
        # 自己写了球队名仍然沿用。
        typed = ChatMessage(role="user", content="猛龙这场怎么看\n\n本次选场：凯尔特人 vs 猛龙 · FanDuel")
        self.assertEqual(focus_teams([typed, answer, ChatMessage(role="user", content="那大小分呢")]), {"Toronto Raptors"})
        named = ChatMessage(role="user", content="猛龙这场")
        for wide in ("别的比赛场次你看不到吗", "分析全部的", "其他场呢", "哪场把握大", "明天有几场比赛", "除了猛龙，别的比赛呢"):
            self.assertEqual(focus_teams([named, answer, ChatMessage(role="user", content=wide)]), set(), wide)
        # 问过整张表之后的追问不再回到更早的球队。
        later = [named, answer, ChatMessage(role="user", content="其他比赛呢"), answer, ChatMessage(role="user", content="那大小分呢")]
        self.assertEqual(focus_teams(later), set())
        # “全场让分”“这场”不算问多场。
        for narrow in ("那全场让分呢", "这场大小分呢"):
            self.assertEqual(focus_teams([named, answer, ChatMessage(role="user", content=narrow)]), {"Toronto Raptors"}, narrow)

    def test_schedule_rest_follows_focused_events(self):
        board = build_board(snapshot())  # 猛龙主场对凯尔特人，美国东部日期 2026-11-11
        record = {"provider": "BALLDONTLIE", "fetched_at": "2026-11-11T12:00:00Z", "dates": ["2026-11-06", "2026-11-07", "2026-11-08", "2026-11-09", "2026-11-10", "2026-11-11"], "games": [
            {"id": 1, "date": "2026-11-10", "home": "Boston Celtics", "away": "Miami Heat", "status": "Final"},
            {"id": 2, "date": "2026-11-11", "home": "Toronto Raptors", "away": "Boston Celtics", "status": ""}]}
        ask = [ChatMessage(role="user", content="猛龙这场")]
        rest = json.loads(odds_context(board, None, ask, None, record))["schedule_rest"]
        game = rest["events"]["game"]
        self.assertTrue(game["listed_in_schedule"])
        self.assertEqual((game["away"]["rest_days"], game["away"]["back_to_back"]), (0, True))
        self.assertEqual((game["home"]["rest_days"], game["home"]["rest_days_at_least"]), (None, 5))
        self.assertEqual(json.loads(odds_context(board, None, ask))["schedule_rest"]["status"], "unavailable")

    def test_team_form_and_injuries_follow_focused_events(self):
        board = build_board(snapshot())  # 猛龙主场对凯尔特人，美国东部日期 2026-11-11
        record = {"provider": "BALLDONTLIE", "fetched_at": "2026-11-11T12:00:00Z", "dates": ["2026-11-09", "2026-11-10", "2026-11-11"], "form_from": "2026-10-12", "games": [
            {"id": 1, "date": "2026-11-09", "home": "Toronto Raptors", "away": "Miami Heat", "status": "Final", "home_score": 110, "away_score": 100},
            {"id": 2, "date": "2026-11-10", "home": "Boston Celtics", "away": "Toronto Raptors", "status": "Final", "home_score": 120, "away_score": 118},
            {"id": 3, "date": "2026-11-11", "home": "Toronto Raptors", "away": "Boston Celtics", "status": ""}]}
        injuries = {"provider": "DunkAPI", "fetched_at": "2026-11-11T12:00:00Z", "teams": {"Boston Celtics": [
            {"player": "A", "status": "Out", "listed_since": "2026-11-11T12:00:00Z", "listed_after": "2026-11-11T08:00:00Z"}]}}
        ask = [ChatMessage(role="user", content="猛龙这场")]
        context = json.loads(odds_context(board, None, ask, None, record, injuries))
        game = context["team_form"]["events"]["game"]
        self.assertEqual((game["home"]["games"], game["home"]["wins"], game["home"]["avg_margin"]), (2, 1, 4.0))
        self.assertEqual((game["away"]["games"], game["away"]["avg_margin"], game["home_minus_away_avg_margin"]), (1, 2.0, 2.0))
        hurt = context["injuries"]["events"]["game"]
        self.assertEqual((hurt["away"]["listed"], hurt["away"]["players"][0]["player"], hurt["home"]["listed"]), (True, "A", False))
        # 凯尔特人最后一场 11-10，上一份快照 11-11 还没列出 A → 服务端判为新伤病。
        self.assertEqual((hurt["away"]["last_game"], hurt["away"]["players"][0]["new_since_last_game"]), ("2026-11-10", True))
        empty = json.loads(odds_context(board, None, ask))
        self.assertEqual((empty["team_form"]["status"], empty["injuries"]["status"]), ("unavailable", "unavailable"))
        whole = json.loads(odds_context(board, None, [ChatMessage(role="user", content="今天有什么比赛")], None, record, injuries))
        self.assertEqual((whole["team_form"]["status"], whole["injuries"]["status"]), ("available", "available"))
        self.assertIsNone(whole["details_limit"])

    def test_whole_board_details_cover_earliest_events_up_to_limit(self):
        raw = snapshot()
        later = json.loads(json.dumps(raw["raw_events"][0]))
        later.update(id="later", commence_time="2026-11-13T00:10:00Z", home_team="Miami Heat", away_team="Boston Celtics")
        raw["raw_events"].insert(0, later)  # 晚开赛的放在前面，确认按开赛时间而不是列表顺序取
        board = build_board(raw)
        record = {"provider": "BALLDONTLIE", "fetched_at": "2026-11-11T12:00:00Z", "dates": ["2026-11-11"], "games": []}
        ask = [ChatMessage(role="user", content="分析全部比赛")]
        context = json.loads(odds_context(board, None, ask, None, record))
        self.assertEqual((len(context["events"]), context["details_limit"]), (2, None))
        self.assertEqual(set(context["schedule_rest"]["events"]), {"game", "later"})
        with patch("app.services.chat.context.payload.DETAIL_EVENT_LIMIT", 1):
            context = json.loads(odds_context(board, None, ask, None, record))
        self.assertEqual(len(context["events"]), 2)  # 报价仍然全部给出
        self.assertEqual(context["details_limit"], {"covered": 1, "total": 2})
        self.assertEqual(set(context["schedule_rest"]["events"]), {"game"})


class ChatPromptTests(unittest.TestCase):
    """聊天提示词文件、锁文件与改版记录；在临时目录造坏文件，不改仓库里的文件。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dir = self.tmp / "chat"
        shutil.copytree(chat_prompt.CHAT_DIR, self.dir)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def path(self, stem):
        return chat_prompt.version_path(self.dir, stem)

    def write(self, stem, text):
        self.path(stem).write_text(text, encoding="utf-8")

    def active(self):
        return json.loads((self.dir / "versions.lock.json").read_text(encoding="utf-8"))["active"]

    def set_addon(self, version):
        lock_path = self.dir / "versions.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock.setdefault("addons", {})["agent"] = version
        lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2), encoding="utf-8")

    def agent_version(self) -> str:
        """锁文件当前指向的 agent 附加块版本；用例不去猜版本号，改版后仍然成立。"""
        lock = json.loads((self.dir / "versions.lock.json").read_text(encoding="utf-8"))
        return lock["addons"]["agent"]

    def analyst_version(self) -> str:
        lock = json.loads((self.dir / "versions.lock.json").read_text(encoding="utf-8"))
        return lock["addons"]["analyst"]

    def test_repository_prompts_are_recorded(self):
        # 失败说明提示词被修改但没有记录：运行 $chat-prompt-maintenance。
        self.assertEqual(chat_prompt.check(), [])
        self.assertTrue(chat_prompt.build().locked)
        self.assertTrue(chat_prompt.agent_prompt().locked)
        self.assertTrue(chat_prompt.analyst_prompt().locked)

    def test_agent_block_is_versioned_and_separate_from_the_static_prompt(self):
        version = self.agent_version()
        block = chat_prompt.agent_prompt()
        self.assertEqual(block.versions, (version,))
        self.assertTrue(block.text.startswith(f"# {version}"))
        self.assertIn("{max_calls}", block.text)
        self.assertNotIn("本轮可以用工具取数据", chat_prompt.build().text)
        self.assertNotIn(block.text, chat_prompt.build().text)

    def test_analyst_block_is_versioned_and_separate_from_the_static_prompt(self):
        version = self.analyst_version()
        block = chat_prompt.analyst_prompt()
        self.assertEqual(block.versions, (version,))
        self.assertTrue(block.text.startswith(f"# {version}"))
        self.assertIn("不对用户显示", block.text)
        self.assertIn("最强反例", block.text)
        self.assertIn("hold 不能靠网页解除", block.text)
        self.assertIn("先估两队，再看市场", chat_prompt.build().text)
        self.assertNotIn("<analyst_notes>", chat_prompt.build().text)
        self.assertNotIn(block.text, chat_prompt.build().text)

    def test_agent_block_edit_without_record_fails(self):
        version = self.agent_version()
        path = chat_prompt.version_path(self.dir, version)
        path.write_text(path.read_text(encoding="utf-8") + "新增一句。\n", encoding="utf-8")
        self.assertTrue(any(f"{version}.md" in p and "chat-prompt-maintenance" in p
                            for p in chat_prompt.check(self.dir)))
        self.assertFalse(chat_prompt.addon("agent", self.dir).locked)

    def test_unregistered_agent_block_is_reported(self):
        lock_path = self.dir / "versions.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock.pop("addons")
        lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2), encoding="utf-8")
        self.assertTrue(any("缺少附加块" in p for p in chat_prompt.check(self.dir)))
        with self.assertRaises(chat_prompt.ChatPromptError):
            chat_prompt.addon("agent", self.dir)

    def test_rebuilding_a_lost_lock_derives_the_only_versions_of_each_addon(self):
        # 锁文件丢了重新生成时，每个附加块只有一个版本就不必再手传 --addon。
        # 仓库里新旧版本会同时在，这里先只留当前版本，才谈得上「唯一」。
        active = self.active()
        keep_agent = self.agent_version()
        keep_analyst = self.analyst_version()
        for name, keep in (("agent", keep_agent), ("analyst", keep_analyst)):
            folder = self.dir / "modules" / name
            for item in folder.glob(f"chat_{name}_v*.md"):
                if item.stem != keep:
                    item.unlink()
        (self.dir / "versions.lock.json").unlink()
        lock = chat_prompt.update_lock(self.dir, active)
        self.assertEqual(lock["addons"], {"agent": keep_agent, "analyst": keep_analyst})
        self.assertEqual(chat_prompt.check(self.dir), [])

    def test_two_candidate_agent_versions_must_be_chosen_explicitly(self):
        active = self.active()
        source = self.path(self.agent_version())
        (self.dir / "versions.lock.json").unlink()
        (source.parent / "chat_agent_v3.md").write_text("# chat_agent_v3\n\n备用规则。\n", encoding="utf-8")
        with self.assertRaises(chat_prompt.ChatPromptError) as caught:
            chat_prompt.update_lock(self.dir, active)
        self.assertIn("多个版本", str(caught.exception))

    def test_agent_block_must_be_its_own_version(self):
        # 锁文件被手工改成指向静态块时，不能把别的正文当工具规则用。
        self.set_addon("chat_output_v7")
        self.assertTrue(any("必须是 chat_agent_v" in p for p in chat_prompt.check(self.dir)))
        with self.assertRaises(chat_prompt.ChatPromptError) as caught:
            chat_prompt.addon("agent", self.dir)
        self.assertIn("必须是 chat_agent_v", str(caught.exception))

    def test_analyst_block_must_be_its_own_version_and_registered(self):
        lock_path = self.dir / "versions.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        lock["addons"]["analyst"] = "chat_output_v7"
        lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=2), encoding="utf-8")
        self.assertTrue(any("必须是 chat_analyst_v" in p for p in chat_prompt.check(self.dir)))
        with self.assertRaises(chat_prompt.ChatPromptError) as caught:
            chat_prompt.addon("analyst", self.dir)
        self.assertIn("必须是 chat_analyst_v", str(caught.exception))

    def test_agent_block_must_be_registered_in_files(self):
        # 删除测试副本中的登记，保留提示词文件，版本升级后也能验证这项约束。
        lock_path = self.dir / "versions.lock.json"
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        del lock["files"][self.agent_version()]
        lock_path.write_text(json.dumps(lock), encoding="utf-8")
        with self.assertRaises(chat_prompt.ChatPromptError):
            chat_prompt.addon("agent", self.dir)

    def test_broken_encoding_is_a_problem_not_a_crash(self):
        version = self.agent_version()
        (self.dir / "modules" / "agent" / f"{version}.md").write_bytes(f"# {version}\n".encode("utf-8") + b"\xff\xfe\n")
        self.assertTrue(any("不是 UTF-8" in p for p in chat_prompt.check(self.dir)))
        with self.assertRaises(chat_prompt.ChatPromptError):
            chat_prompt.addon("agent", self.dir)

    def test_active_prompt_separates_analysis_from_official_records(self):
        built = chat_prompt.build()
        self.assertIn("status=pass 或 side=Pass 表示程序不给出正式倾向", built.text)
        self.assertIn("优势不足则记观望，综合估分保留", built.text)
        self.assertIn("不得把程序观望写成“明确推荐”", built.text)
        self.assertIn("不得改写原卡", built.text)
        self.assertIn("情景是假设", built.text)
        self.assertIn("hold 只拦截该玩法的正式方向", built.text)
        self.assertIn("analysis.disclosures 是分析卡给出的必披露事实清单", built.text)
        self.assertIn("listed_since 是本地第一次在名单里看到该球员的采集时间", built.text)
        self.assertIn("正文如给出取舍，须与最终记录一致", built.text)
        self.assertIn("单场预测短答只带影响估分的主要限制", built.text)
        self.assertIn("只问预测时，正文只给估分和依据", built.text)
        self.assertIn("接近盘口、压线、无可用报价或正式记录为观望时，照样给出有依据的主判", built.text)
        self.assertIn("不要用旧格式“最终让分：观望，倾向马刺 -4.5”", built.text)
        self.assertNotIn("休息差、伤病等写成", built.text)
        self.assertNotIn("预计范围以共识线为基准向倾向一侧调整 0 到 3 分", built.text)
        self.assertLess(len(built.text), 7500)

    def test_active_prompt_distinguishes_factor_units_by_market(self):
        prompt = chat_prompt.build().text
        self.assertIn("spread.estimate 是主队净胜分", prompt)
        self.assertIn("主队 +2.5 对应净胜门槛 −2.5", prompt)
        self.assertIn("total.point 为实际总分线", prompt)
        self.assertIn("报价差或移动不能当作得分证据", prompt)
        self.assertNotIn("让分因素中的 ours 和 market_value 是主队净胜分", prompt)

    def test_incomplete_inputs_have_analysis_fallbacks_without_stale_picks(self):
        prompt = chat_prompt.build().text
        self.assertIn("先按近期实际球队整体表现延续来判断", prompt)
        self.assertIn("saved_only 和 unpriced 仍给有依据的比赛估分，正式方向观望", prompt)
        self.assertIn("跳过相应的“我的…判断”行", prompt)
        self.assertIn("单场赛前默认短答，每项先给唯一综合预测", prompt)
        self.assertNotIn("正式记录（通过风险复核才列方向）", prompt)
        self.assertIn("pace_window", chat_prompt.analyst_prompt().text)
        self.assertIn("报价无法核实时保留估分及比赛依据", chat_prompt.agent_prompt().text)

    def test_assembly_order_and_stable_hash(self):
        built = chat_prompt.build(self.dir)
        self.assertEqual([v.split("_")[1] for v in built.versions], list(chat_prompt.MODULES))
        heads = [built.text.index(f"# {v}\n") for v in built.versions]
        self.assertEqual(heads, sorted(heads))
        self.assertEqual(chat_prompt.build(self.dir).sha256, built.sha256)
        self.assertNotIn("{now}", built.text)
        self.assertNotIn("<saved_odds_snapshot>", built.text)

    def test_edit_without_record_fails(self):
        path = self.path(self.active()[3])
        self.write(path.stem, path.read_text(encoding="utf-8") + "新增一句。\n")
        problems = chat_prompt.check(self.dir)
        self.assertTrue(any(path.name in p and "chat-prompt-maintenance" in p for p in problems))
        self.assertFalse(chat_prompt.build(self.dir).locked)
        with self.assertRaises(chat_prompt.ChatPromptError):
            chat_prompt.update_lock(self.dir)  # 已登记版本不能改写哈希

    def test_new_version_must_be_locked_and_logged(self):
        active = self.active()
        current = active[3]
        number = max(int(p.stem.rsplit("_v", 1)[1]) for p in self.path(current).parent.glob("chat_method_v*.md")) + 1
        new = f"chat_method_v{number}"
        old = self.path(current).read_text(encoding="utf-8")
        self.write(new, old.replace(f"# {current}", f"# {new}") + "新增一句。\n")
        self.assertTrue(any(f"{new}.md" in p and "未登记" in p for p in chat_prompt.check(self.dir)))
        active[3] = new
        chat_prompt.update_lock(self.dir, active)
        self.assertEqual(chat_prompt.check(self.dir), [f"{new}：CHANGELOG.md 里没有 `### {new}` 条目"])
        with (self.dir / chat_prompt.RECORDS_DIR / "CHANGELOG.md").open("a", encoding="utf-8") as f:
            f.write(f"\n### {new}（替换 {current}）\n- 测试\n")
        self.assertEqual(chat_prompt.check(self.dir), [])
        self.assertEqual(chat_prompt.build(self.dir).versions[3], new)

    def test_header_order_and_deleted_old_version(self):
        path = self.path(self.active()[0])
        self.write(path.stem, path.read_text(encoding="utf-8").replace(f"# {path.stem}", "# chat_role_v999", 1))
        self.assertTrue(any("第一行" in p for p in chat_prompt.check(self.dir)))
        with self.assertRaises(chat_prompt.ChatPromptError):
            chat_prompt.build(self.dir)
        shutil.copytree(chat_prompt.CHAT_DIR, self.dir, dirs_exist_ok=True)
        with self.assertRaises(chat_prompt.ChatPromptError):
            chat_prompt.update_lock(self.dir, ["chat_sources_v1", "chat_role_v1", "chat_odds_v1", "chat_method_v1", "chat_output_v1"])
        self.path("chat_odds_v1").unlink()
        self.assertTrue(any("旧版本不能删除" in p for p in chat_prompt.check(self.dir)))

    def test_version_file_must_sit_in_its_module_folder(self):
        source = self.path("chat_role_v1")
        shutil.move(source, self.dir / chat_prompt.MODULES_DIR / "odds" / source.name)
        self.assertTrue(any("应放在 modules/role/" in p for p in chat_prompt.check(self.dir)))
        shutil.move(self.dir / chat_prompt.MODULES_DIR / "odds" / source.name, self.dir / source.name)
        self.assertTrue(any("不能放在根目录" in p for p in chat_prompt.check(self.dir)))

    def test_missing_lock_is_reported(self):
        (self.dir / "versions.lock.json").unlink()
        self.assertTrue(chat_prompt.check(self.dir)[0].startswith("缺少 versions.lock.json"))
        with self.assertRaises(chat_prompt.ChatPromptError):
            chat_prompt.build(self.dir)


class EvalSnapshotTests(unittest.TestCase):
    """回归用例引用的固定快照能被程序读取，并且在快照约定的时刻有效。"""

    def test_cases_reference_usable_snapshots(self):
        cases = (chat_prompt.CHAT_DIR / chat_prompt.EVAL_DIR / "eval_cases.md").read_text(encoding="utf-8")
        ids = set(re.findall(r"^- 快照：(S-\d{3})$", cases, re.M))
        self.assertTrue(ids)
        for snapshot_id in sorted(ids):
            with self.subTest(snapshot_id):
                path = chat_prompt.CHAT_DIR / chat_prompt.EVAL_DIR / "snapshots" / f"{snapshot_id}.json"
                snap = json.loads(path.read_text(encoding="utf-8"))
                now = datetime.fromisoformat(snap["_eval"]["now"].replace("Z", "+00:00"))
                board = build_board(snap, now)
                self.assertFalse(board.stale)
                selection = OddsSelection(**snap["_eval"]["selection"])
                context = json.loads(odds_context(board, selection))
                self.assertEqual([e["id"] for e in context["events"]], [selection.event_id])
                self.assertNotIn("_eval", context)

    def test_d001_matches_numbers_in_cases(self):
        from app.services.odds.injuries import load_injuries
        from app.services.odds.schedule import load_schedule
        folder = chat_prompt.CHAT_DIR / chat_prompt.EVAL_DIR / "snapshots"
        data = json.loads((folder / "D-001.json").read_text(encoding="utf-8"))
        snap = json.loads((folder / f"{data['_eval']['for']}.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as directory:  # 和真实文件走同一个读取校验
            root = Path(directory)
            for name in ("schedule", "injuries"):
                (root / name / "x").mkdir(parents=True)
                (root / name / "x" / f"{name}.json").write_text(json.dumps(data[name]), encoding="utf-8")
            schedule, injuries = load_schedule(root / "schedule"), load_injuries(root / "injuries")
        self.assertIsNotNone(schedule)
        self.assertIsNotNone(injuries)
        now = datetime.fromisoformat(snap["_eval"]["now"].replace("Z", "+00:00"))
        # 盘口与伤病共用固定快照时钟，避免样例在真实时间超过 12 小时后无故失败。
        with patch("app.services.chat.context.payload.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            board = build_board(snap, now)
            selection = OddsSelection(**snap["_eval"]["selection"])
            for focus in (selection, None):
                with self.subTest(selection=focus):
                    raw = build_payload(board, focus, None, [], schedule, injuries)
                    compact = odds_context(board, focus, None, [], schedule, injuries)
                    projected = json.loads(compact)
                    baseline = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
                    self.assertLess(len(compact.encode()), len(baseline.encode()))
                    for event_id, card in raw["analysis"].items():
                        self.assertEqual(card["event_id"], event_id)
                        for key in ("spread", "total", "missing"):
                            self.assertEqual(projected["analysis"][event_id][key], card[key])
                    for key in ("selection", "events", "market_signals", "schedule_rest", "team_form", "injuries", "season_strength", "team_efficiency"):
                        self.assertEqual(projected[key], raw[key])
            context = json.loads(odds_context(board, selection, None, [], schedule, injuries))
        form = context["team_form"]["events"]["s001-lal-den"]
        self.assertEqual([(form[k]["games"], form[k]["avg_margin"], form[k]["avg_game_total"]) for k in ("home", "away")], [(9, 6.0, 232.0), (10, -1.0, 236.0)])
        self.assertEqual(form["home_minus_away_avg_margin"], 7.0)
        self.assertEqual(context["market_signals"]["s001-lal-den"]["spread"]["consensus_home_point"], -6.75)
        self.assertEqual(context["market_signals"]["s001-lal-den"]["total"]["consensus"], 231.0)
        rest = context["schedule_rest"]["events"]["s001-lal-den"]
        self.assertEqual((rest["home"]["rest_days"], rest["away"]["back_to_back"]), (2, True))
        hurt = context["injuries"]
        self.assertFalse(hurt["stale"])
        lakers = {p["player"]: p for p in hurt["events"]["s001-lal-den"]["away"]["players"]}
        self.assertEqual(hurt["events"]["s001-lal-den"]["away"]["last_game"], form["away"]["last_game"])
        self.assertTrue(lakers["Lakers Guard A"]["new_since_last_game"])  # 新伤病
        self.assertFalse(lakers["Lakers Center B"]["new_since_last_game"])  # 已在战绩里
        self.assertLess(lakers["Lakers Center B"]["listed_since"], data["schedule"]["form_from"])


if __name__ == "__main__":
    unittest.main()
