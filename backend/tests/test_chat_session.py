"""会话层离线验证：钉住快照、追问复用、换场作废、过期与上限。

只钉选场会话：没选场时快照按问题里的球队裁剪过，换队追问必须重新取数。
轮次只统计真正产出过回答的轮次，失败或断连的那一轮不推进。
"""

import _isolation  # noqa: F401  先于任何 app 模块：测试库、日志目录与记忆开关（见 _isolation.py）
import json
import unittest
from unittest.mock import AsyncMock, patch

from app.core.config import Settings
from app.integrations.llm import ModelError
from app.schemas.chat import ChatMessage, ChatRequest, ChatResponse, OddsSelection
from app.services.chat import agent, gate, service, session
from app.services.odds.board import build_board
from test_odds import snapshot

SESSION = "session-aaaaaaaa"
# 测试快照里只有一场比赛 id=game、两个平台 a/b。
SELECTION = OddsSelection(event_id="game", bookmaker_key="a")


def settings(**overrides):
    return Settings(_env_file=None, **{
        "model_base_url": "https://relay.example/v1",
        "model_api_key": "test-secret",
        "model_name": "test-model",
        "memory_mode": "off",
        "chat_analyst_pass": False,
        **overrides,
    })


def request(session_id: str | None = SESSION, selection: OddsSelection | None = SELECTION, **overrides):
    return ChatRequest(messages=[ChatMessage(role="user", content="这场怎么看？")],
                       session_id=session_id, odds_selection=selection, **overrides)


def snapshot_body(instructions: str) -> str:
    return instructions.split("<saved_odds_snapshot>\n")[1].split("\n</saved_odds_snapshot>")[0]


def events(text: str) -> list[dict]:
    return [json.loads(block.split("data: ", 1)[1]) for block in text.split("\n\n") if "event: " in block]


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        session.store().clear()
        self.addCleanup(session.store().clear)
        self.read_board = patch.object(service, "read_board", return_value=build_board(snapshot()))
        self.board = self.read_board.start()
        self.addCleanup(self.read_board.stop)
        for name in ("load_history", "load_schedule", "load_injuries", "load_season", "load_team_stats"):
            loader = patch(f"app.services.chat.service.{name}", return_value=None)
            loader.start()
            self.addCleanup(loader.stop)

    def answer(self, reply: str = "答"):
        return patch("app.services.chat.service.request_model", new_callable=AsyncMock,
                     return_value=ChatResponse(reply=reply, model="test-model"))

    async def test_same_session_reuses_the_pinned_snapshot(self):
        with self.answer() as call:
            await service.chat(request(), settings())
            await service.chat(request(), settings())
        self.assertEqual(self.board.call_count, 1)  # 第二轮没有重新取数
        first, second = (item.args[2] for item in call.call_args_list)
        self.assertNotIn("<session>", first)  # 第一轮不需要交代
        self.assertIn("<session>", second)  # 第二轮起交代快照被钉住
        self.assertIn("改的是哪一条", second)
        self.assertEqual(snapshot_body(first), snapshot_body(second))

    async def test_new_session_reads_data_again(self):
        with self.answer():
            await service.chat(request("session-bbbbbbbb"), settings())
            await service.chat(request("session-cccccccc"), settings())
        self.assertEqual(self.board.call_count, 2)

    async def test_without_session_id_every_turn_reads_data(self):
        with self.answer():
            await service.chat(request(session_id=None), settings())
            await service.chat(request(session_id=None), settings())
        self.assertEqual(self.board.call_count, 2)
        self.assertEqual(len(session.store()), 0)

    async def test_summary_records_the_agent_prompt_version_only_when_agent_mode_is_on(self):
        *_, on, _, _ = await service._build(request(), settings(chat_agent_mode=True))
        *_, off, _, _ = await service._build(request(), settings())
        self.assertEqual(on["agent_prompt"], agent.version())
        self.assertTrue(on["agent_prompt_locked"])
        self.assertNotIn("agent_prompt", off)
        self.assertNotIn("agent_prompt_locked", off)

    async def test_unselected_session_is_not_pinned(self):
        # 没选场时快照被裁剪过：换队追问必须重新取数，否则会拿上一队的比赛回答这一队。
        with self.answer():
            await service.chat(request(selection=None), settings())
            await service.chat(request(selection=None), settings())
        self.assertEqual(self.board.call_count, 2)
        self.assertEqual(len(session.store()), 0)

    async def test_unselecting_drops_the_old_session(self):
        # 取消选场那一轮不钉快照，旧会话要一起作废：重新选回同一场不能复活几轮前那份快照。
        with self.answer():
            await service.chat(request(), settings())
            await service.chat(request(selection=None), settings())
            self.assertEqual(len(session.store()), 0)
            await service.chat(request(), settings())
        self.assertEqual(self.board.call_count, 3)

    async def test_turn_counter_advances_with_the_session(self):
        with self.answer():
            await service.chat(request(), settings())
            self.assertEqual(session.store().get(SESSION).turns, 1)
            await service.chat(request(), settings())
            self.assertEqual(session.store().get(SESSION).turns, 2)

    async def test_failed_turn_does_not_advance_the_round(self):
        with patch("app.services.chat.service.request_model", new_callable=AsyncMock,
                   side_effect=ModelError("上游挂了", 502)):
            with self.assertRaises(ModelError):
                await service.chat(request(), settings())
        self.assertEqual(session.store().get(SESSION).turns, 0)  # 没交付回答，不算一轮
        with self.answer() as call:
            await service.chat(request(), settings())  # 重试
        self.assertNotIn("<session>", call.call_args.args[2])  # 重试仍是第 1 轮

    async def test_busy_stream_does_not_leave_a_session(self):
        stream = await service.prepare_stream(request(), settings())
        # 模拟「检查通过后、占到会话锁前」被同一段对话的另一个请求抢先
        with gate.gates().hold(gate.key_of(SESSION)):
            chunks = [chunk async for chunk in stream]
        (error,) = events("".join(chunks))
        self.assertEqual(error["status"], 429)
        self.assertEqual(len(session.store()), 0)

    async def test_rejected_stream_keeps_the_other_session_pin(self):
        # 同一段对话的第二个流式请求抢不到锁会被拒；它不许删会话，
        # 否则赢家那条回答的钉住快照与轮次会一起丢（复核实测的竞态）。
        session.store().put(session.pin_from(
            SESSION, {"events": [{"id": "evt-a"}], "fetched_at": None},
            {"event_id": "evt-a", "bookmaker_key": "draftkings"},
        ))
        session.store().answer(SESSION)
        session.store().answer(SESSION)
        # 最危险的一种：取消选场（会作废旧会话）的请求被 429，不许连累别人。
        stream = await service.prepare_stream(request(selection=None), settings())
        with gate.gates().hold(gate.key_of(SESSION)):
            chunks = [chunk async for chunk in stream]
        (error,) = events("".join(chunks))
        self.assertEqual(error["status"], 429)
        pin = session.store().get(SESSION)
        self.assertIsNotNone(pin)
        self.assertEqual(pin.turns, 2)
        self.assertEqual(pin.selection["event_id"], "evt-a")

    async def test_carried_round_keeps_the_first_round_sources(self):
        with self.answer():
            await service.chat(request(), settings())
        pin = session.store().get(SESSION)
        _, _, summary, _, _ = await service._build(request(), settings(), pin=pin)
        self.assertTrue(summary["sources"]["carried"])
        self.assertEqual(summary["sources"]["odds"]["events"], 1)  # 整张盘口表的场数
        self.assertEqual(summary["sources"]["odds"]["events_selected"], 1)
        self.assertEqual(summary["session"]["round"], 2)
        self.assertTrue(summary["analysis"]["reused"])  # 追问轮的统计是首轮重放，要标明
        _, _, fresh, _, _ = await service._build(request("session-eeeeeeee"), settings())
        self.assertEqual(fresh["session"]["round"], 1)  # 首轮也要有轮次，不能是 null
        self.assertFalse(fresh["analysis"]["reused"])

    async def test_events_counts_the_whole_board_not_the_selection(self):
        # 两场比赛里选一场：events 记整张盘口表（2），events_selected 记过滤后（1）。
        two = snapshot()
        second = json.loads(json.dumps(two["raw_events"][0]))
        second.update(id="game-2", home_team="Los Angeles Lakers", away_team="Denver Nuggets")
        two["raw_events"].append(second)
        with patch.object(service, "read_board", return_value=build_board(two)):
            _, _, summary, _, payload = await service._build(request(), settings())
        self.assertEqual(summary["sources"]["odds"]["events"], 2)
        self.assertEqual(summary["sources"]["odds"]["events_selected"], 1)
        self.assertEqual(len(payload["events"]), 1)

    def test_selection_change_drops_the_pin(self):
        session.store().put(session.pin_from(
            SESSION, {"events": [], "fetched_at": None},
            {"event_id": "evt-a", "bookmaker_key": "draftkings"},
        ))
        rebuilt, stale = service._pin_for(request(selection=OddsSelection(event_id="evt-b", bookmaker_key="draftkings")))
        self.assertIsNone(rebuilt)  # 换了比赛就是新问题
        self.assertTrue(stale)
        # 查的时候不删：删要等拿到锁再删（见 test_rejected_stream_keeps_the_other_session）。
        self.assertIsNotNone(session.store().get(SESSION))
        self.assertIsNone(service._claim(request(), rebuilt, stale))
        self.assertIsNone(session.store().get(SESSION))

    def test_same_selection_keeps_the_pin(self):
        selection = OddsSelection(event_id="evt-a", bookmaker_key="draftkings")
        session.store().put(session.pin_from(SESSION, {"events": [], "fetched_at": None}, selection.model_dump()))
        pin, stale = service._pin_for(request(selection=selection))
        self.assertIsNotNone(pin)
        self.assertFalse(stale)
        self.assertIs(service._claim(request(selection=selection), pin, stale), pin)

    def test_expired_session_is_dropped(self):
        ticks = iter([0.0, 0.0, session.TTL_SECONDS + 1])
        store = session.Sessions(clock=lambda: next(ticks))
        store.put(session.pin_from("s-11111111", {"events": []}, None))
        self.assertIsNotNone(store.get("s-11111111"))
        self.assertIsNone(store.get("s-11111111"))

    def test_kept_warm_session_still_expires(self):
        # 一直被追问也要过期：hit() 只刷 last_used，创建时间过了 TTL 仍然作废。
        now = [0.0]
        store = session.Sessions(clock=lambda: now[0])
        store.put(session.pin_from("s-11111111", {"events": []}, None))
        now[0] = session.TTL_SECONDS - 1
        self.assertIsNotNone(store.hit("s-11111111"))  # 刷新 last_used
        self.assertIsNotNone(store.get("s-11111111"))
        now[0] = session.TTL_SECONDS + 1  # 只按 last_used 算就会留活口
        self.assertIsNone(store.get("s-11111111"))

    def test_expiry_between_query_and_claim_drops_the_pin(self):
        # 查快照（_pin_for）与拿锁（_claim）之间隔着整段 _build；这段窗口里过期的会话不能再沿用。
        now = [0.0]
        store = session.Sessions(clock=lambda: now[0])
        store.put(session.pin_from(SESSION, {"events": []}, service._selection_key(request())))
        with patch.object(session, "store", return_value=store):
            pin, stale = service._pin_for(request())
            self.assertFalse(stale)
            self.assertIsNotNone(pin)
            now[0] = session.TTL_SECONDS + 1
            self.assertIsNone(service._claim(request(), pin, stale))
            self.assertEqual(len(store), 0)

    def test_store_keeps_only_the_most_recent_sessions(self):
        ticks = iter(range(10))
        store = session.Sessions(limit=2, clock=lambda: next(ticks))
        for name in ("s-11111111", "s-22222222", "s-33333333"):
            store.put(session.pin_from(name, {"events": []}, None))
        self.assertEqual(sorted(store._items), ["s-22222222", "s-33333333"])

    def test_session_id_is_validated(self):
        for bad in ("short", "bad id with space", "x" * 65):
            with self.assertRaises(ValueError):
                ChatRequest(messages=[ChatMessage(role="user", content="问")], session_id=bad)
        self.assertIsNone(ChatRequest(messages=[ChatMessage(role="user", content="问")]).session_id)

    def test_block_is_empty_on_the_first_turn(self):
        pin = session.pin_from(SESSION, {"events": [], "fetched_at": None}, None)
        self.assertEqual(session.block(pin), "")
        pin.turns = 1  # 已经交付过一轮，这次是第 2 轮
        self.assertIn("第 2 轮", session.block(pin))
