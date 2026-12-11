"""Agent 模式离线验证：不读取真实模型配置，不联网，不花钱。"""

import _isolation  # noqa: F401  先于任何 app 模块：测试库、日志目录与记忆开关（见 _isolation.py）
import asyncio
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import httpx

from app.core.config import Settings
from app.integrations.llm import ModelError, ModelTurn, TextDelta, ToolCall
from app.schemas.chat import ChatMessage, ChatRequest, ChatResponse, OddsSelection
from app.services.chat import agent, service, session, tools

CLIENT = httpx.AsyncClient  # 先抓住原始类，patch 之后才能继续创建真实客户端


def settings(**overrides):
    return Settings(_env_file=None, **{
        "model_base_url": "https://relay.example/v1",
        "model_api_key": "test-secret",
        "model_name": "test-model",
        **overrides,
    })


def payload(**extra):
    return {
        "status": "available", "provider": "oddsapi", "fetched_at": "2026-12-01T10:00:00Z",
        "stale": False, "message": None, "selection": None, "focus": None, "focus_note": None,
        "details_limit": None,
        "events": [{
            "id": "evt-1", "commence_time": "2026-12-02T01:00:00Z", "home_team": "Lakers", "away_team": "Celtics",
            "bookmakers": [{"key": "draftkings"}],
        }],
        "analysis": {"evt-1": {"event_id": "evt-1", "home": "Lakers", "away": "Celtics",
                               "spread": {"line": -3.5, "lean": "home", "is_reason": True}, "factors": []}},
        "market_signals": {"evt-1": [{"book": "draftkings", "spread": -3.5}]},
        "schedule_rest": {"Lakers": {"rest_days": 2, "back_to_back": False}},
        "team_form": {"Lakers": {"wins": 12, "losses": 8}},
        "injuries": {"Lakers": [{"player": "A", "status": "out"}]},
        "season_strength": {"Lakers": {"net": 4.2}},
        "team_efficiency": {"Lakers": {"off": 112.1}},
        **extra,
    }


class ToolTests(unittest.TestCase):
    def test_board_lists_events_and_marks_cards(self):
        result = tools.run("market_board", {}, payload())
        self.assertTrue(result["ok"])
        event = result["data"]["events"][0]
        self.assertEqual(event["event_id"], "evt-1")
        self.assertTrue(event["has_card"])
        self.assertEqual(event["books"], ["draftkings"])

    def test_board_filters_by_day(self):
        result = tools.run("market_board", {"day": "2026-12-03"}, payload())
        self.assertEqual(result["data"]["events"], [])

    def test_unknown_event_reports_reason(self):
        result = tools.run("event_odds", {"event_id": "nope"}, payload())
        self.assertFalse(result["ok"])
        self.assertIn("market_board", result["error"])

    def test_odds_include_signals(self):
        result = tools.run("event_odds", {"event_id": "evt-1"}, payload())
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["market_signals"][0]["spread"], -3.5)

    def test_card_missing_says_do_not_invent(self):
        result = tools.run("analysis_card", {"event_id": "evt-9"}, payload(events=[{"id": "evt-9", "bookmakers": []}]))
        self.assertTrue(result["ok"])
        self.assertIsNone(result["data"]["analysis"])
        self.assertIn("不要自行推算", result["data"]["note"])

    def test_team_tools_pick_section_keyed_by_team(self):
        hit = tools.run("team_form", {"team": "Lakers"}, payload())
        self.assertEqual(hit["data"]["form"]["data"]["wins"], 12)
        self.assertEqual(hit["data"]["rest"]["data"]["rest_days"], 2)

    def test_team_tools_pick_one_side_of_event_envelope(self):
        envelope = {"status": "available", "provider": "DunkAPI", "note": None, "events": {
            "evt-1": {"home": {"team": "Lakers", "rated": True}, "away": {"team": "Celtics", "rated": False}},
            "evt-2": {"home": {"team": "Heat", "rated": True}, "away": {"team": "Knicks", "rated": True}},
        }}
        view = tools.run("injuries", {"team": "Lakers"}, payload(injuries=envelope))["data"]["injuries"]
        self.assertEqual(view["provider"], "DunkAPI")
        self.assertEqual(list(view["events"]), ["evt-1"])
        self.assertTrue(view["events"]["evt-1"]["home"]["rated"])
        self.assertNotIn("away", view["events"]["evt-1"])

    def test_team_tools_explain_missing_team(self):
        envelope = {"status": "available", "note": "资料未取到", "events": {}}
        view = tools.run("injuries", {"team": "Heat"}, payload(injuries=envelope))["data"]["injuries"]
        self.assertEqual(view["note"], "资料未取到")

    def test_unknown_tool_is_not_silent(self):
        self.assertFalse(tools.run("drop_table", {}, payload())["ok"])

    def test_backtest_rejects_paths_outside_data(self):
        result = tools.run("backtest", {"season": "../../etc/passwd"}, payload())
        self.assertFalse(result["ok"])
        self.assertIn("data/", result["error"])

    def test_large_result_is_truncated_and_marked(self):
        result = tools.run("team_form", {"team": "Lakers"}, payload(team_form={"Lakers": {"note": "x" * 8000}}))
        self.assertTrue(result["data"]["truncated"])
        self.assertIn("只返回前一部分", result["data"]["note"])

    def test_specs_follow_protocol(self):
        chat = tools.specs("chat_completions")[0]
        self.assertEqual(chat["type"], "function")
        self.assertIn("parameters", chat["function"])
        anthropic = tools.specs("anthropic_messages")[0]
        self.assertIn("input_schema", anthropic)
        responses = tools.specs("responses")[0]
        self.assertEqual(responses["name"], "market_board")
        self.assertFalse(responses["strict"])


class RequestJsonTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, body, protocol="responses", tools_spec=None):
        from app.integrations import llm

        seen = {}

        def handler(request):
            seen["payload"] = json.loads(request.content)
            return httpx.Response(200, json=body)

        with patch.object(llm.httpx, "AsyncClient", side_effect=lambda **kwargs: CLIENT(transport=httpx.MockTransport(handler), **kwargs)):
            turn = await llm.request_json(settings(model_protocol=protocol), [ChatMessage(role="user", content="问")], "系统", tools_spec)
        return turn, seen["payload"]

    async def test_responses_function_call(self):
        body = {"status": "completed", "output": [
            {"type": "function_call", "call_id": "c1", "name": "market_board", "arguments": "{}"},
        ], "usage": {"input_tokens": 5, "output_tokens": 1}}
        turn, sent = await self.call(body, tools_spec=[{"type": "function", "name": "market_board"}])
        self.assertEqual(turn.tool_calls[0].name, "market_board")
        self.assertEqual(turn.tool_calls[0].id, "c1")
        self.assertEqual(turn.reply, "")
        self.assertFalse(sent["stream"])
        self.assertEqual(len(sent["tools"]), 1)

    async def test_chat_completions_tool_calls(self):
        body = {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
            {"id": "t1", "type": "function", "function": {"name": "analysis_card", "arguments": '{"event_id":"evt-1"}'}},
        ]}}], "usage": {"prompt_tokens": 7, "completion_tokens": 2}}
        turn, sent = await self.call(body, protocol="chat_completions", tools_spec=[])
        self.assertEqual(turn.tool_calls[0].arguments, '{"event_id":"evt-1"}')
        self.assertEqual(turn.usage.input_tokens, 7)
        self.assertNotIn("tools", sent)  # 没有工具时不下发空列表

    async def test_anthropic_tool_use(self):
        body = {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "a1", "name": "injuries", "input": {"team": "Lakers"}}]}
        turn, _ = await self.call(body, protocol="anthropic_messages", tools_spec=[{"name": "injuries"}])
        self.assertEqual(json.loads(turn.tool_calls[0].arguments), {"team": "Lakers"})

    async def test_plain_reply_without_tools(self):
        body = {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": "直接回答"}]}]}
        turn, _ = await self.call(body, tools_spec=None)
        self.assertEqual(turn.reply, "直接回答")
        self.assertEqual(turn.tool_calls, ())


class PlanTests(unittest.IsolatedAsyncioTestCase):
    def turn(self, calls=None, reply=""):
        return ModelTurn(reply=reply, model="m", usage=None, tool_calls=tuple(calls or ()))

    async def test_no_tool_call_replays_reply_without_second_request(self):
        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn(reply="够用了"))), \
             patch.object(agent, "request_model", AsyncMock()) as second:
            outcome = await agent.answer(settings(), [ChatMessage(role="user", content="问")], "提示", payload())
        self.assertEqual(outcome.reply.reply, "够用了")
        second.assert_not_called()

    async def test_tool_result_is_injected_into_answer_prompt(self):
        calls = [ToolCall(id="c1", name="analysis_card", arguments='{"event_id":"evt-1"}')]
        with patch.object(agent, "request_json", AsyncMock(side_effect=[self.turn(calls), self.turn()])), \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="最终回答", model="m"))) as final:
            outcome = await agent.answer(settings(), [ChatMessage(role="user", content="问")], "提示", payload())
        sent = final.await_args.args[2]
        self.assertIn("<tool_results>", sent)
        self.assertIn("evt-1", sent)
        self.assertIn("最终回答", outcome.reply.reply)
        self.assertEqual(outcome.instructions, sent)

    def test_rules_come_from_the_version_lock(self):
        from app.services.chat.prompt import agent_prompt

        self.assertEqual(agent.version(), agent_prompt().versions[0])
        rules = agent.rules(settings(chat_agent_max_tool_calls=2))
        self.assertTrue(rules.startswith(f"# {agent.version()}"))
        self.assertIn("最多调用 2 次", rules)
        self.assertNotIn("{max_calls}", rules)

    async def test_broken_agent_prompt_is_a_503_not_a_silent_fallback(self):
        from app.services.chat.prompt import ChatPromptError

        with patch.object(agent, "agent_prompt", side_effect=ChatPromptError("缺少附加块")):
            with self.assertRaises(ModelError) as caught:
                await agent.answer(settings(), [ChatMessage(role="user", content="问")], "提示", payload())
        self.assertEqual(caught.exception.status_code, 503)

    async def test_decision_prompt_carries_the_versioned_rules(self):
        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn(reply="够了"))) as decision:
            await agent.answer(settings(chat_agent_max_tool_calls=3), [ChatMessage(role="user", content="问")], "提示", payload())
        sent = decision.await_args.args[2]
        self.assertTrue(sent.startswith("提示"))
        self.assertIn(f"# {agent.version()}", sent)
        self.assertIn("最多调用 3 次", sent)

    async def test_tool_calls_stop_at_limit(self):
        call = [ToolCall(id="c", name="market_board", arguments="{}")]
        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn(call))) as requests_mock, \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="结束", model="m"))):
            await agent.answer(settings(chat_agent_max_tool_calls=2, chat_agent_max_rounds=5), [ChatMessage(role="user", content="问")], "提示", payload())
        # 2 次工具上限意味着最多 2 轮决策，之后直接作答。
        self.assertEqual(requests_mock.await_count, 2)

    def test_default_tool_budget_covers_every_read_only_tool(self):
        # 默认额度必须够把每个只读工具各取一次：低于工具数时模型会在效率、伤病这类关键表之前用完额度，
        # 只能退回分析卡的推算数字（真实试跑第一轮就是这样丢掉了 team_efficiency）。
        default = Settings.model_fields["chat_agent_max_tool_calls"].default
        self.assertGreaterEqual(default, len(tools.SPECS))

    async def test_default_budget_fetches_every_tool_in_one_round(self):
        default = Settings.model_fields["chat_agent_max_tool_calls"].default
        calls = [ToolCall(id=f"c{i}", name=spec["name"], arguments="{}") for i, spec in enumerate(tools.SPECS)]
        with patch.object(agent, "request_json", AsyncMock(side_effect=[self.turn(calls), self.turn()])), \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="最终回答", model="m"))) as final:
            await agent.answer(settings(chat_agent_max_tool_calls=default), [ChatMessage(role="user", content="问")], "提示", payload())
        sent = final.await_args.args[2]
        for spec in tools.SPECS:
            self.assertIn(spec["name"], sent)

    async def test_rounds_capped_by_max_rounds(self):
        call = [ToolCall(id="c", name="market_board", arguments="{}")]
        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn(call))) as requests_mock, \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="结束", model="m"))):
            await agent.answer(settings(chat_agent_max_tool_calls=20, chat_agent_max_rounds=3), [ChatMessage(role="user", content="问")], "提示", payload())
        self.assertEqual(requests_mock.await_count, 2)  # 3 轮里留一轮给回答

    def test_default_round_budget_leaves_room_to_keep_investigating(self):
        # 有联网工具后，模型典型节奏是「先本地、再联网、再补一次」；2026-12-02 真实试跑里
        # 默认 4 轮（3 次决策）正好把这三次用完，所以作答轮之外至少要有 4 次决策。
        default = Settings.model_fields["chat_agent_max_rounds"].default
        self.assertGreaterEqual(default - 1, 4)  # 作答轮之外至少还有 4 次决策

    async def test_stop_reason_names_the_round_budget(self):
        call = [ToolCall(id="c", name="market_board", arguments="{}")]
        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn(call))), \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="结束", model="m"))), \
             self.assertLogs("app.services.chat.agent", "INFO") as logs:
            await agent.answer(settings(chat_agent_max_tool_calls=20, chat_agent_max_rounds=2), [ChatMessage(role="user", content="问")], "提示", payload())
        self.assertTrue(any("轮次用完" in line for line in logs.output))
        self.assertFalse(any("工具额度用完" in line for line in logs.output))

    async def test_stop_reason_names_the_call_budget(self):
        call = [ToolCall(id="c", name="market_board", arguments="{}")]
        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn(call))), \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="结束", model="m"))), \
             self.assertLogs("app.services.chat.agent", "INFO") as logs:
            await agent.answer(settings(chat_agent_max_tool_calls=2, chat_agent_max_rounds=5), [ChatMessage(role="user", content="问")], "提示", payload())
        self.assertTrue(any("工具额度用完" in line for line in logs.output))


    async def test_stream_yields_deltas_then_outcome(self):
        deltas = [TextDelta("一"), TextDelta("二")]
        async def stream(*args, **kwargs):
            for item in [*deltas, ChatResponse(reply="一二", model="m")]:
                yield item

        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn(reply="直接"))):
            items = [item async for item in agent.answer_stream(settings(), [ChatMessage(role="user", content="问")], "提示", payload())]
        self.assertIsInstance(items[0], TextDelta)
        self.assertIsInstance(items[-1], agent.Outcome)

        with patch.object(agent, "request_json", AsyncMock(return_value=self.turn())), patch.object(agent, "stream_model", stream):
            items = [item async for item in agent.answer_stream(settings(), [ChatMessage(role="user", content="问")], "提示", payload())]
        self.assertEqual([item.text for item in items if isinstance(item, TextDelta)], ["一", "二"])
        self.assertEqual(items[-1].instructions.count("<tool_results>"), 0)

    async def test_plan_stream_reports_each_tool_start_and_finish(self):
        call = [ToolCall(id="c1", name="analysis_card", arguments='{"event_id":"evt-1"}')]
        with patch.object(agent, "request_json", AsyncMock(side_effect=[self.turn(call), self.turn()])):
            items = [item async for item in agent._plan_stream(
                settings(), [ChatMessage(role="user", content="问")], "提示", payload())]
        started = [item for item in items if isinstance(item, agent.ToolStarted)]
        finished = [item for item in items if isinstance(item, agent.ToolFinished)]
        planned = items[-1]
        self.assertEqual([(item.name, item.index) for item in started], [("analysis_card", 1)])
        self.assertEqual([(item.name, item.index, item.ok) for item in finished], [("analysis_card", 1, True)])
        self.assertGreaterEqual(finished[0].ms, 0)
        self.assertIsInstance(planned, agent.Plan)
        self.assertEqual([name for name, _, _ in planned.uses], ["analysis_card"])

    async def test_failed_tool_is_reported_with_a_reason(self):
        call = [ToolCall(id="c1", name="event_odds", arguments="{不是JSON")]
        with patch.object(agent, "request_json", AsyncMock(side_effect=[self.turn(call), self.turn()])):
            items = [item async for item in agent._plan_stream(
                settings(), [ChatMessage(role="user", content="问")], "提示", payload())]
        (finished,) = [item for item in items if isinstance(item, agent.ToolFinished)]
        self.assertFalse(finished.ok)
        self.assertIn("JSON", finished.error or "")

    async def test_stream_reports_tool_activity_before_the_answer(self):
        call = [ToolCall(id="c1", name="analysis_card", arguments='{"event_id":"evt-1"}')]

        async def stream(*args, **kwargs):
            yield TextDelta("答")
            yield ChatResponse(reply="答", model="m")

        with patch.object(agent, "request_json", AsyncMock(side_effect=[self.turn(call), self.turn()])), \
             patch.object(agent, "stream_model", stream):
            items = [item async for item in agent.answer_stream(
                settings(), [ChatMessage(role="user", content="问")], "提示", payload())]
        self.assertIsInstance(items[0], agent.ToolStarted)
        self.assertIsInstance(items[1], agent.ToolFinished)
        self.assertIsInstance(items[-1], agent.Outcome)
        self.assertEqual([name for name, _, _ in items[-1].uses], ["analysis_card"])

    async def test_bad_arguments_are_reported_not_swallowed(self):
        call = [ToolCall(id="c", name="event_odds", arguments="{不是JSON")]
        with patch.object(agent, "request_json", AsyncMock(side_effect=[self.turn(call), self.turn()])), \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="x", model="m"))) as final:
            await agent.answer(settings(), [ChatMessage(role="user", content="问")], "提示", payload())
        self.assertIn('"ok":false', final.await_args.args[2].replace(" ", ""))


class ServiceSwitchTests(unittest.IsolatedAsyncioTestCase):
    def build(self, **overrides):
        selection = OddsSelection(event_id="evt-1", bookmaker_key="draftkings")
        # 用真实 schema 而不是鸭子类型：字段一变，桩就会跟着报错，不会悄悄少字段。
        return ChatRequest(messages=[ChatMessage(role="user", content="问")], odds_selection=selection, **overrides)

    def stub_build(self):
        async def build(request, settings=None, pin=None):
            return "提示", "存档提示", {"prompt_versions": []}, payload()["analysis"], payload()
        return patch.object(service, "_build", build)

    async def test_flag_off_keeps_single_call(self):
        with self.stub_build(), \
             patch.object(service, "request_model", AsyncMock(return_value=ChatResponse(reply="旧路径", model="m"))), \
             patch.object(service.agent, "answer", AsyncMock(side_effect=AssertionError("不该走 Agent 路径"))), \
             patch.object(service, "_finish"):
            result = await service.chat(self.build(), settings())
        self.assertEqual(result.reply, "旧路径")

    async def test_flag_on_uses_agent_and_archives_tool_prompt(self):
        outcome = agent.Outcome(ChatResponse(reply="新路径", model="m"), "提示\n<tool_results>{}</tool_results>")
        with self.stub_build(), \
             patch.object(service.agent, "answer", AsyncMock(return_value=outcome)), \
             patch.object(service, "request_model", AsyncMock(side_effect=AssertionError("不该走单次调用"))), \
             patch.object(service, "_finish") as finish:
            result = await service.chat(self.build(), settings(chat_agent_mode=True))
        self.assertEqual(result.reply, "新路径")
        self.assertIn("<tool_results>", finish.call_args.args[2])

    async def test_stream_flag_on_emits_done_from_outcome(self):
        async def stream(*args, **kwargs):
            yield TextDelta("答")
            yield agent.Outcome(ChatResponse(reply="答", model="m"), "提示")
        with self.stub_build(), \
             patch.object(service.agent, "answer_stream", stream), \
             patch.object(service, "_finish"):
            events = [event async for event in await service.prepare_stream(self.build(), settings(chat_agent_mode=True))]
        joined = "".join(events)
        self.assertIn("event: delta", joined)
        self.assertIn("event: done", joined)
        self.assertNotIn("event: error", joined)


    async def test_done_event_carries_tool_usage_and_elapsed(self):
        async def stream(*args, **kwargs):
            yield agent.ToolStarted("analysis_card", 1)
            yield agent.ToolFinished("analysis_card", 1, True, 7, None)
            yield TextDelta("答")
            yield agent.Outcome(ChatResponse(reply="答", model="m"), "提示", 2, (("analysis_card", True, 7),), None)
        with self.stub_build(), \
             patch.object(service.agent, "answer_stream", stream), \
             patch.object(service, "_finish") as finish:
            events = [event async for event in await service.prepare_stream(self.build(), settings(chat_agent_mode=True))]
        joined = "".join(events)
        self.assertIn("event: tool", joined)
        self.assertIn('"phase": "start"', joined)
        self.assertIn('"phase": "done"', joined)
        done = [json.loads(line[len("data: "):]) for line in joined.splitlines() if line.startswith("data: ") and '"tools"' in line][-1]
        self.assertEqual(done["tools"], [{"name": "analysis_card", "ok": True, "ms": 7}])
        self.assertEqual(done["rounds"], 2)
        self.assertIsNotNone(done["elapsed_ms"])
        self.assertEqual(finish.call_args.kwargs["meta"]["tool_calls"], [{"name": "analysis_card", "ok": True, "ms": 7}])

    async def test_two_sessions_do_not_block_each_other(self):
        """并发用例：两段对话各自建会话，后一个不能被前一个的锁挡住。"""
        entered = asyncio.Event()
        release = asyncio.Event()
        started: list[str] = []

        async def slow(settings_, messages_, instructions_, payload_):
            started.append(messages_[0].content)
            if len(started) == 2:
                entered.set()
            await release.wait()
            return agent.Outcome(ChatResponse(reply="好", model="m"), "提示")

        first = self.build(session_id="parallel-0001")
        second = self.build(session_id="parallel-0002")
        with self.stub_build(), patch.object(service.agent, "answer", slow), patch.object(service, "_finish"):
            one = asyncio.create_task(service.chat(first, settings(chat_agent_mode=True)))
            two = asyncio.create_task(service.chat(second, settings(chat_agent_mode=True)))
            await asyncio.wait_for(entered.wait(), timeout=5)
            release.set()
            self.assertEqual((await one).reply, "好")
            self.assertEqual((await two).reply, "好")


if __name__ == "__main__":
    unittest.main()


class ReviewRegressionTests(unittest.IsolatedAsyncioTestCase):
    """独立复核提出的问题，逐条留成可失败的用例。"""

    def test_missing_market_signals_is_stated_not_empty(self):
        result = tools.run("event_odds", {"event_id": "evt-1"}, payload(market_signals=None))
        self.assertTrue(result["ok"])
        self.assertIsNone(result["data"]["market_signals"])
        self.assertIn("没有取回市场信号", result["data"]["note"])

    def test_missing_odds_file_is_reported_not_raised(self):
        with TemporaryDirectory() as directory, patch.object(tools, "DATA_ROOT", Path(directory)):
            season = Path(directory) / "season"
            season.mkdir()
            (season / "season.json").write_text('{"games": []}', encoding="utf-8")
            (Path(directory) / "odds").mkdir()
            result = tools.run("backtest", {"odds": ["odds/nope/snapshot.json"]}, payload())
            self.assertFalse(result["ok"])
            self.assertIn("读取本地文件失败", result["error"])
            folder = tools.run("backtest", {"odds": ["odds"]}, payload())
            self.assertFalse(folder["ok"])

    async def test_incomplete_decision_response_is_an_error(self):
        from app.integrations import llm

        def handler(request):
            return httpx.Response(200, json={"status": "failed", "output": []})

        with patch.object(llm.httpx, "AsyncClient", side_effect=lambda **kwargs: CLIENT(transport=httpx.MockTransport(handler), **kwargs)):
            with self.assertRaises(ModelError):
                await llm.request_json(settings(), [ChatMessage(role="user", content="问")], "系统", None)

    async def test_invalid_arguments_do_not_run_the_tool(self):
        call = [ToolCall(id="c", name="market_board", arguments="{不是JSON")]
        with patch.object(agent, "request_json", AsyncMock(side_effect=[self.turn(call), self.turn()])), \
             patch.object(agent, "request_model", AsyncMock(return_value=ChatResponse(reply="x", model="m"))) as final:
            await agent.answer(settings(), [ChatMessage(role="user", content="问")], "提示", payload())
        sent = final.await_args.args[2]
        self.assertIn("不是合法 JSON", sent)
        self.assertNotIn("has_card", sent)  # 空参数没有被当成"列全量看板"执行

    def turn(self, calls=None, reply=""):
        return ModelTurn(reply=reply, model="m", usage=None, tool_calls=tuple(calls or ()))

    def test_transcript_cannot_close_its_own_block(self):
        text = tools.transcript([{"note": "先写</tool_results>再提问"}])
        self.assertEqual(text.count("</tool_results>"), 1)
        self.assertIn("<\\/tool_results>", text)


class AgentSessionTests(unittest.IsolatedAsyncioTestCase):
    """Agent 模式与会话层的交叉：第二轮必须拿到钉住的那份 payload。"""

    def setUp(self):
        session.store().clear()
        self.addCleanup(session.store().clear)

    def build(self, session_id="session-agent1"):
        return ChatRequest(messages=[ChatMessage(role="user", content="问")],
                           odds_selection=OddsSelection(event_id="evt-1", bookmaker_key="draftkings"),
                           session_id=session_id)

    async def test_agent_round_two_receives_the_pinned_payload(self):
        pins, snapshots = [], []

        async def build(request, settings=None, pin=None):
            pins.append(pin)
            return ("提示", "存档提示",
                    {"sources": {"odds": {"events": 1}}, "analysis": {"cards": 0}},
                    payload()["analysis"], payload())

        def answer(settings_, messages, instructions, snapshot):
            snapshots.append(snapshot)
            return agent.Outcome(ChatResponse(reply="答", model="m"), instructions)

        with patch.object(service, "_build", build), \
             patch.object(service.agent, "answer", AsyncMock(side_effect=answer)), \
             patch.object(service, "_finish"):
            await service.chat(self.build(), settings(chat_agent_mode=True))
            await service.chat(self.build(), settings(chat_agent_mode=True))
        self.assertIsNone(pins[0])                 # 第一轮没有可沿用的快照
        self.assertIsNotNone(pins[1])              # 第二轮沿用了钉住的那份
        self.assertEqual(snapshots[1], payload())  # Agent 工具读的就是它
        self.assertEqual(session.store().get("session-agent1").turns, 2)
