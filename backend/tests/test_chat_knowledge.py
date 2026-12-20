"""日常聊天注入知识库赛前条目的回归，不调用模型或外部数据。"""
import _isolation  # noqa: F401
import unittest
import json
import tempfile
from pathlib import Path
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from pydantic import SecretStr

from app.core.config import get_settings
from app.integrations.llm import ModelError
from app.schemas.chat import ChatRequest, ChatResponse
from app.schemas.odds import OddsBoard
from app.services.chat import prediction, service
from app.services.forecast.conversation import public_decisions
from app.services.chat.knowledge import load_chat_knowledge


class ChatKnowledgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.request = ChatRequest(messages=[{"role": "user", "content": "怎么分析？"}])
        self.settings = get_settings().model_copy(update={
            "model_name": "mock", "model_base_url": "https://example.invalid/v1",
            "model_api_key": SecretStr("mock"), "memory_mode": "off"})
        self.enterContext(patch.object(service, "read_board", return_value=OddsBoard(status="unavailable", message="测试")))

    def test_route_contains_all_pregame_entries_but_no_review_or_case(self):
        block, meta = load_chat_knowledge()
        ids = meta["ids"]
        self.assertEqual(len(ids), 14)
        self.assertEqual(ids[-1], "DEC-02")
        self.assertEqual(ids[0], "BAS-01")
        for required in ("ANA-05", "ANA-06", "ANA-07", "ANA-08", "PRE-01", "PRE-02", "DEC-02"):
            self.assertIn(required, ids)
        for excluded in ("DEC-01", "REV-01", "CAS-01"):
            self.assertNotIn(excluded, ids)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("<knowledge_base ids=", block)
        self.assertIn("</knowledge_base>", block)
        self.assertIn("sha256=", block)
        self.assertIn("[BAS-01 · v", block)
        self.assertLess(block.index("[PRE-01 · v"), block.index("[DEC-02 · v"))
        self.assertLess(block.index("[PRE-02 · v"), block.index("[DEC-02 · v"))
        self.assertTrue(meta["versions"]["BAS-01"])
        body = block.split("\n", 2)[2].rsplit("\n</knowledge_base>", 1)[0]
        self.assertEqual(meta["chars"], len(body))
        self.assertGreater(meta["chars"], 8000)
        self.assertLessEqual(meta["chars"], 20000)
        self.assertIn("日常聊天的正式记录逐项核对最不利的已算情景", block)
        self.assertIn("两家独立原报", block)

    async def test_model_prompt_contains_route_while_archive_only_keeps_marker(self):
        block, meta = load_chat_knowledge()
        self.enterContext(patch.object(service.applog, "save_archive"))
        self.enterContext(patch.object(service.applog, "event"))
        reply = ChatResponse(reply="模拟回答", model="mock")
        with patch.object(service, "request_model", AsyncMock(return_value=reply)) as model:
            await service.chat(self.request, self.settings)
        prompt = model.call_args.args[2]
        self.assertIn(block, prompt)
        self.assertLess(prompt.index("</knowledge_base>"), prompt.index("<saved_odds_snapshot>"))
        archived = service.applog.save_archive.call_args.args[1]
        self.assertNotIn("要回答的问题", archived["instructions"])
        self.assertRegex(archived["instructions"], r'<knowledge_base ids="[^"]+" sha256="[0-9a-f]{12}"/>')
        self.assertEqual(archived["knowledge"], meta)
        self.assertEqual(archived["instructions"].count("<saved_odds_snapshot>"), 1)

    async def test_broken_knowledge_fails_before_calling_the_model(self):
        with patch.object(service, "load_chat_knowledge", side_effect=ValueError("条目损坏")), \
                patch.object(service, "request_model", AsyncMock()) as model:
            with self.assertRaises(ModelError) as caught:
                await service.chat(self.request, self.settings)
        self.assertEqual(caught.exception.status_code, 503)
        model.assert_not_awaited()

    async def test_agent_keeps_tool_addon_but_archives_knowledge_as_marker(self):
        async def answer(settings, messages, instructions, payload):
            self.assertIn("[DEC-02 · v", instructions)
            return service.agent.Outcome(ChatResponse(reply="模拟", model="mock"), instructions + "\n<tool_results/>")

        with patch.object(service.agent, "answer", answer), patch.object(service.applog, "save_archive") as save:
            await service.chat(self.request, self.settings.model_copy(update={"chat_agent_mode": True}))
        text = save.call_args.args[1]["instructions"]
        self.assertNotIn("[DEC-02 · v", text)
        self.assertIn("<knowledge_base ids=", text)
        self.assertIn("<tool_results/>", text)


class PredictionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 17, 0, 10, tzinfo=timezone.utc)
        stamp = self.now.isoformat()
        home, away = "Toronto Raptors", "San Antonio Spurs"
        markets = [
            dict(key=key, outcomes=[dict(selection=a, point=x), dict(selection=b, point=y)])
            for key, a, b, x, y in [("spreads", home, away, 1.5, -1.5), ("totals", "Over", "Under", 220, 220)]]
        event = dict(id="game", home_team=home, away_team=away, bookmakers=[dict(key="a", markets=markets)])
        self.card = dict(
            version="match_analysis_v2", home=home, away=away, commence_time="2026-12-17T00:40:00Z",
            sources=dict(odds=stamp, spread_quote=stamp, total_quote=stamp), checks=["lineups"],
            spread=dict(status="pass", side="Pass", estimate=-6, point=1.5, book="a",
                        scenarios=[dict(label="近况", value=-9), dict(label="交叉", value=-1.5)]),
            total=dict(status="pass", side="Pass", estimate=225, point=220, book="a",
                       scenarios=[dict(label="慢", value=221), dict(label="快", value=227)]))
        self.data = dict(selection=dict(event_id="game", bookmaker_key="a"), events=[event], analysis={"game": self.card})
        self.raw = "两队轮换还要核对。\n\n最终让分：观望，倾向马刺 -1.5\n最终大小分：观望，倾向大 220"

    def finish(self, text, now=None):
        return prediction.finalize(ChatResponse(reply=text, model="mock"), self.data, {}, now or self.now).reply

    def prepare_projection(self):
        self.data["fetched_at"] = self.now.isoformat()
        for row in self.data["events"][0]["bookmakers"][0]["markets"]:
            row["updated_at"] = self.now.isoformat()
            for pick in row["outcomes"]:
                pick["price"] = 1.91
        self.card["spread"]["scenarios"].append(dict(label="近况攻守交叉", value=3.2))
        self.card["total"]["scenarios"].append(dict(label="近况攻守交叉", value=214))
        return ("主队防守改善，仍有轮换风险。\n"
                "分差主判：+2.5｜低｜近期防守改善｜若主力缺阵改判\n"
                "总分主判：219.5｜中｜节奏放慢｜若提速改判\n"
                "最终让分：倾向猛龙 +1.5\n最终大小分：观望")

    def project(self, text, seconds=0):
        summary = {}
        response = prediction.finalize(ChatResponse(reply=text, model="mock"), self.data, summary,
                                       self.now + timedelta(seconds=seconds))
        return response, summary

    def _graded(self):
        self.prepare_projection()
        self.card["spread"].update(estimate=4, scenarios=[
            dict(label="近况攻守交叉", value=5), dict(label="攻防交叉 · 100 回合", value=4.5),
            dict(label="同档防守对手", value=-10)])
        self.data.update(
            recent_comparison=dict(method="rolling-fit-v2", home=dict(last10=dict(games=10)),
                                   away=dict(last10=dict(games=10)),
                                   errors=dict(spread=dict(games=100, season_mae=10, recent_mae=11,
                                                           season_median=8, season_q25=4)),
                                   split_estimates=dict(last5=dict(spread=3), previous5=dict(spread=4))),
            injuries=dict(events=dict(game=dict(provider="NBA", home=dict(submitted=True), away=dict(submitted=True)))),
            schedule_rest=dict(events=dict(game=dict(status="available", listed_in_schedule=True))))
        return "分差主判：4.5｜把握按数据｜近期仍占优｜若后场缺人改判｜两段表现接近\n最终让分：观望"

    def test_support_separate_from_program_quote_and_official_pick(self):
        text = self._graded()
        original = deepcopy(self.data)
        for age, state in ((0, "current"), (901, "saved_only")):
            result, summary = self.project(text, age)
            row = result.outlook["spread"]
            self.assertEqual((row["confidence"], row["comparison"]), ("高", state))
            self.assertIn("把握高", result.reply)
            self.assertNotIn("按数据", result.reply)
            self.assertEqual(row["confidence_reason"], "两段表现接近")
            self.assertEqual(public_decisions(self.data, result.reply)[0]["decision"], "pass")
        self.assertEqual(self.data, original)
        self.data["injuries"]["events"]["game"]["away"]["submitted"] = False
        self.assertEqual(self.project(text)[0].outlook["spread"]["confidence"], "中")

    def test_opposite_outlier_conflicting_halves_and_unexplained_override(self):
        text = self._graded()
        opposite = text.replace("4.5", "-10")
        for label in ("按数据", "高", "中"):
            result, _ = self.project(opposite.replace("按数据", label))
            self.assertEqual(result.outlook["spread"]["confidence"], "低")
            self.assertIn("把握低", result.reply)
            self.assertIn("主判", result.outlook["spread"]["confidence_reason"])
        explicit = text.replace("按数据", "低").replace("两段表现接近", "客队主控缺阵影响组织")
        self.assertEqual(self.project(explicit)[0].outlook["spread"]["confidence"], "低")
        self.assertEqual(self.project(explicit.replace("｜客队主控缺阵影响组织", ""))[0].outlook["spread"]["confidence"], "高")
        self.data["recent_comparison"]["split_estimates"]["previous5"]["spread"] = -2
        self.assertEqual(self.project(text)[0].outlook["spread"]["confidence"], "中")
        self.card["spread"]["scenarios"][0]["value"] = 10
        self.data["recent_comparison"]["split_estimates"]["previous5"]["spread"] = -10
        self.assertEqual(self.project(text)[0].outlook["spread"]["confidence"], "低")

    def test_efficiency_expiry_and_snapshot_validity(self):
        from types import SimpleNamespace
        from app.services.chat.pace import valid_snapshot
        self._graded()
        self.data["team_efficiency"] = {"stale": True}
        check = prediction.review(self.data, self.now)["game"]["spread"]
        self.assertNotIn("攻防效率", check["references"])
        self.assertEqual(check["support"]["level"], "中")
        event = SimpleNamespace(commence_time=self.card["commence_time"])
        stats = dict(season=2027, season_type="regular", fetched_at=self.now.isoformat())
        self.assertTrue(valid_snapshot(stats, [event], self.now))
        for change in (dict(season=2026), dict(season_type="postseason"),
                       dict(fetched_at=event.commence_time), dict(capture_completed_at=event.commence_time)):
            self.assertFalse(valid_snapshot(dict(stats, **change), [event], self.now))
        self.assertFalse(valid_snapshot(dict(stats, capture_completed_at=event.commence_time),
                                        [event], self.now+timedelta(hours=1)))

    def test_evidence_minutes_require_the_last_actual_fixture(self):
        from app.services.chat.evidence import _minutes
        team = dict(team="A", games_log=[dict(home=False, date="2026-12-15", opponent="B")])
        box = dict(team="A", home="B", away="A", status="matched", single_source=True, game_date="2026-12-15",
                   fetched_at=self.now.isoformat(), players=[dict(player="Player", played=True, minutes=30)])
        self.assertEqual(_minutes(team, [box], self.now), "Player 30 分钟")
        for change in (dict(status="http_404"), dict(away="C"), dict(home="C"), dict(team="B"),
                       dict(game_date="2026-12-14"), dict(fetched_at=self.card["commence_time"]), dict(players=[])):
            self.assertIsNone(_minutes(team, [dict(box, **change)], self.now))
        self.assertIsNone(_minutes(team, [box, box], self.now))

    def test_model_uses_rest_details_and_does_not_copy_program_level(self):
        from app.services.chat.evidence import model_card
        self.card.update(factors=[dict(key="rest", note="没有休息差")], evidence=["没有休息差", "攻防交叉"])
        self.card["spread"].update(confidence="低", confidence_reason="历史误差")
        reduced = model_card(self.card)
        self.assertNotIn("confidence", reduced["spread"])
        self.assertEqual(reduced["spread"]["confidence_reason"], "历史误差")
        self.assertEqual(reduced["evidence"], ["攻防交叉"])
        self.assertFalse(reduced["factors"])
        self.assertEqual(self.card["spread"]["confidence"], "低")

    def test_projection_can_disagree_with_program_and_pass_keeps_price_view(self):
        text = self.prepare_projection()
        original = deepcopy(self.data)
        result, summary = self.project(text)
        self.assertEqual(result.reply, text)
        self.assertEqual(result.model_dump()["outlook"], summary["outlook"])
        self.assertEqual(result.outlook["spread"]["side"], "home")
        self.assertEqual(result.outlook["total"]["side"], "under")
        self.assertEqual(summary["analysis_views"]["total"]["line"], 220)
        self.assertEqual([p["decision"] for p in public_decisions(self.data, result.reply)], ["lean", "pass"])
        self.assertEqual(self.data, original)
        away = text.replace("+2.5", "−4.5").replace("猛龙 +1.5", "马刺 -1.5")
        result, _ = self.project(away)
        self.assertEqual(result.outlook["spread"]["line"], -1.5)
        self.assertIn("倾向马刺", result.reply)

    def test_projection_validates_age_tip_and_legacy_view_conflicts(self):
        text = self.prepare_projection()
        result, summary = self.project(text, 901)
        self.assertEqual(result.outlook["spread"]["comparison"], "saved_only")
        self.assertEqual(result.outlook["spread"]["line"], 1.5)
        self.assertNotIn("analysis_views", summary)
        self.assertTrue(all(p["decision"] == "pass" for p in public_decisions(self.data, result.reply)))
        result, summary = self.project(text.replace("倾向猛龙 +1.5", "观望"), 1800)
        self.assertNotIn("outlook", summary)
        self.assertNotIn("主判", result.reply)
        self.assertIn("已开打", result.reply)
        result, summary = self.project("我的让分判断：马刺 -1.5\n" + text)
        self.assertNotIn("spread", summary["analysis_views"])
        self.assertIn("最终让分：观望", result.reply)
        result, _ = self.project("让分：倾向马刺 -1.5\n" + text)
        self.assertIn("最终让分：观望", result.reply)

    def test_saved_projection_keeps_estimate_and_brief_quote_limit(self):
        text = self.prepare_projection().replace("倾向猛龙 +1.5", "观望")
        for prefix in ("", "暂无可核实的当前报价。\n"):
            with self.subTest(existing_notice=bool(prefix)):
                result, _ = self.project(prefix + text, 901)
                self.assertEqual(result.reply.count("暂无可核实的当前报价"), 1)
                self.assertNotIn("存档线", result.reply)
                self.assertNotIn("比赛与盘口", result.reply)
                self.assertEqual(result.outlook["spread"]["estimate"], 2.5)
                self.assertEqual(result.outlook["total"]["estimate"], 219.5)
                self.assertIn("最终让分：观望\n最终大小分：观望", result.reply)

    def test_wrong_book_missing_price_and_wrong_sign_never_become_active_picks(self):
        text = self.prepare_projection()
        for bad in ("倾向马刺 -1.5", "倾向猛龙 +2", "推荐猛龙 +1.5"):
            self.assertIn("最终让分：观望", self.finish(text.replace("倾向猛龙 +1.5", bad)))
        for mutation in ("wrong_book", "missing_price", "wrong_sign"):
            payload = deepcopy(self.data)
            market = self.data["events"][0]["bookmakers"][0]["markets"][0]
            if mutation == "wrong_book":
                self.data["selection"]["bookmaker_key"] = "b"
            elif mutation == "missing_price":
                market["outcomes"][1]["price"] = None
            else:
                market["outcomes"][1]["point"] = 1.5
            result, summary = self.project(text)
            self.assertEqual(result.outlook["spread"]["comparison"], "unpriced")
            self.assertIsNone(result.outlook["spread"]["side"])
            self.assertNotIn("spread", summary.get("analysis_views", {}))
            self.assertIn("最终让分：观望", result.reply)
            self.data = payload

    def test_duplicate_outside_and_exact_threshold_projections(self):
        text = self.prepare_projection()
        for bad in (text.replace("+2.5", "100"), text.splitlines()[1] + "\n" + text):
            result, _ = self.project(bad)
            self.assertNotIn("spread", result.outlook)
            self.assertNotIn("分差主判", result.reply)
            self.assertIn("最终让分：观望", result.reply)
        result, _ = self.project(text.replace("+2.5", "-1.5"))
        self.assertIsNone(result.outlook["spread"]["side"])
        self.assertIn("最终让分：观望", result.reply)

    def test_projection_unpriced_and_one_market_only(self):
        self.prepare_projection()
        self.card["spread"] = None
        self.data["recent_comparison"] = dict(unpriced=dict(spread=3.2, total=214))
        result, summary = self.project("分差主判：3.2｜低｜近期防守改善｜若主力缺阵改判\n最终让分：观望")
        self.assertEqual(result.outlook["spread"]["estimate"], 3.2)
        self.assertIsNone(result.outlook["spread"]["line"])
        self.assertNotIn("total", result.outlook)
        self.assertNotIn("analysis_views", summary)

    def test_projection_buffer_all_splits_and_normal_text(self):
        text = self.prepare_projection()
        for split in range(len(text)):
            buf = prediction.RecordBuffer()
            visible = buf.feed(text[:split]) + buf.feed(text[split:])
            self.assertNotIn("主判", visible)
            self.assertEqual(visible + text[buf.sent:], text)
        buf = prediction.RecordBuffer()
        self.assertEqual(buf.feed("分") + buf.feed("析"), "分析")

    async def test_projection_stores_estimates_even_without_formal_side(self):
        from app.services.forecast import archive, conversation, evaluation
        from types import SimpleNamespace
        response, summary = self.project(self.prepare_projection())
        with patch.object(archive, "archive_chat") as store:
            await conversation.store_turn(request_id="round", payload=self.data, summary=summary,
                                          started_at=self.now, ended_at=self.now, outcome="done",
                                          model="mock", reply=response.reply, kind="analysis")
        args = store.call_args.kwargs.copy()
        args.pop("keep_conflicts")
        run = archive._run(**args)
        for decisions in (args["judgments"], []):
            record = archive._model(run, self.data["events"][0], "total", decisions)
            self.assertEqual(record["estimate"], 219.5)
            self.assertNotIn(record["decision"], ("lean", "recommend"))
        self.assertNotIn("analysis_estimates", evaluation._chat_version(run, SimpleNamespace(event_id="game"))[1])
        self.assertEqual(run.snapshot["analysis"]["game"]["total"]["estimate"], 225)

    def test_independent_view_is_separate_from_the_formal_pick(self):
        from types import SimpleNamespace
        from app.services.forecast.evaluation import _chat_version
        text = "我的让分判断：猛龙 +1.5\n我的大小分判断：小 220\n\n" + self.raw
        summary = {}
        result = prediction.finalize(ChatResponse(reply=text, model="mock"), self.data, summary, self.now)
        self.assertEqual(summary["analysis_views"]["spread"], dict(side="home", line=1.5, book="a"))
        self.assertEqual(summary["analysis_views"]["total"]["side"], "under")
        self.assertEqual([d["decision"] for d in public_decisions(self.data, result.reply)], ["pass", "pass"])
        run = SimpleNamespace(versions={"analysis_views": summary["analysis_views"]}, model="mock")
        pick = SimpleNamespace(event_id="game")
        version = _chat_version(run, pick)
        run.versions = {}
        self.assertEqual(_chat_version(run, pick), version)
        self.assertTrue(self.finish(text.replace("小 220", "大 220")).endswith("倾向大 220"))
        self.assertTrue(self.finish(text.replace("小 220", "暂不判断")).endswith("大小分：观望"))

    def test_archived_view_and_comparison_do_not_replace_program_card(self):
        from app.services.forecast.archive import _run
        payload = dict(self.data, recent_comparison={"before_et": "2026-12-16"})
        summary = {}
        text = "我的让分判断：猛龙 +1.5\n最终让分：观望"
        result = prediction.finalize(ChatResponse(reply=text, model="mock"), payload, summary, self.now)
        judgments = public_decisions(payload, result.reply)
        run = _run(request_id="view", payload=payload, reply=result.reply, outcome="done", started_at=self.now,
                   ended_at=self.now, model="mock", summary=summary, kind="analysis", judgments=judgments)
        self.assertEqual(run.versions["analysis_views"]["spread"]["side"], "home")
        self.assertEqual(run.snapshot["analysis"]["game"]["spread"]["side"], "Pass")
        self.assertEqual(run.snapshot["recent_comparison"], payload["recent_comparison"])
        self.assertEqual(judgments[0]["decision"], "pass")

    def test_views_reject_invalid_quotes_duplicates_and_do_not_bypass_review(self):
        for view in ("我的大小分判断:小 220", "我的大小分判断：大 221",
                     "我的大小分判断：大 220\n我的大小分判断：小 220"):
            text = view + "\n最终大小分：观望，倾向大 220\n最终让分：不判断"
            self.assertTrue(all(d["decision"] == "pass" for d in public_decisions(self.data, self.finish(text))))
        summary = {}
        result = ChatResponse(reply="我的让分判断：马刺 -1.5\n最终让分：观望", model="mock")
        prediction.finalize(result, self.data, summary, self.now + timedelta(minutes=16))
        self.assertNotIn("analysis_views", summary)

    def test_reply_requires_traceable_score_and_matchup_in_the_body(self):
        prompt = service.static_prompt().text
        for phrase in ("美东日期、对手和比分", "球队数据与逐场比分", "跨过盘口", "不能用单场"):
            self.assertTrue(phrase in prompt, phrase)

    def test_single_game_output_cannot_substitute_recent_scores_for_style_and_players(self):
        output = service.static_prompt().text.split("# chat_output_")[-1]
        for rule in ("两队各自的打法", "三分出手占比", "关键球员", "上场分钟不能证明",
                     "不能只换统计窗口", "分差和总分选用不同窗口"):
            self.assertTrue(rule in output, rule)

    def test_blind_analyst_checks_style_and_rotation_before_prices(self):
        instructions = service.analyst_prompt().text
        for rule in ("【打法对位】", "three_rate", "opp_efg_pct", "【关键球员】", "替代者", "不能凭名气"):
            self.assertTrue(rule in instructions, rule)
        payload = dict(self.data, team_efficiency=dict(events={"game": {
            "home": {"three_rate": 49.1}, "away": {"opp_efg_pct": 53.7}, "projection": 222.2,
        }}), injuries={"previous_boxes": [{"players": [{"player": "A", "minutes": 37}]}]})
        blind = service._independent_input("", payload)
        facts = json.loads(blind.split("<saved_odds_snapshot>")[1].split("</saved_odds_snapshot>")[0])
        self.assertEqual(facts["team_efficiency"]["events"]["game"], {
            "home": {"three_rate": 49.1}, "away": {"opp_efg_pct": 53.7}})
        self.assertEqual(facts["injuries"]["previous_boxes"][0]["players"][0]["minutes"], 37)
        self.assertNotIn("bookmakers", facts["events"][0])

    def test_nets_wizards_score_windows_and_adjusted_rows(self):
        from app.services.chat.evidence import panel
        home, away = "Brooklyn Nets", "Washington Wizards"
        event = dict(id="game", home_team=home, away_team=away, commence_time="2026-12-20T20:10:00Z")
        data = dict(events=[event], analysis={"game": dict(home=home, away=away)})
        games = []
        for team, scores in [(home, [(97,101),(118,124),(108,106),(105,115),(121,116),
                                     (118,91),(119,111),(101,109),(118,116),(100,124)]),
                             (away, [(108,105),(114,119),(103,134),(90,96),(106,105),
                                     (115,112),(121,125),(103,115),(91,116),(116,131)])]:
            for i, (x, y) in enumerate(scores):
                games.append(dict(home=team, away=team + ' opponent', date=f'2026-12-{18-i:02d}',
                                  home_score=x, away_score=y, status='Final'))
        now = datetime(2026, 12, 20, 3, tzinfo=timezone.utc)
        season = dict(season=2026, fetched_at=now.isoformat(), games=games)
        facts = data['recent_comparison'] = prediction.recent_comparison(data, season, now)
        self.assertEqual(facts['unpriced'], dict(spread=4.2, total=222.2))
        self.assertEqual(facts['split_estimates'], dict(last5=dict(spread=2.5, total=219.1),
                                                       previous5=dict(spread=5.8, total=225.2)))
        # 校正样本不等于原始场数，失分负偏差代表少丢分。
        facts['home']['last10'].update(allowed_vs_expected=-4.5, adjusted_games=2)
        facts['away']['last5'].update(scored_vs_expected=-2.7, adjusted_games=1)
        rows = {label: (h, a) for label, h, a in panel(data, 'game', now)['rows']}
        self.assertEqual(rows.get('近十场校正失分偏差', [None])[0], '-4.5 · 2场')
        self.assertEqual(rows['近五场校正得分偏差'][1], '-2.7 · 1场')
        data['analysis']['game']['home'] = away
        self.assertIsNone(panel(data, 'game', now))

    def test_rolling_comparison_is_pregame_and_uses_earlier_days_only(self):
        from app.services.chat.prediction import recent_comparison
        event = self.data["events"][0]
        event["commence_time"] = self.card["commence_time"]
        games = [dict(home=self.card["home"], away=self.card["away"], date=f"2026-12-{day:02d}",
                      status="Final/2OT" if day == 15 else "Final", home_score=100+day, away_score=99)
                 for day in range(1, 17)]
        season = dict(fetched_at=self.now.isoformat(), games=games, season=2026)
        result = recent_comparison(self.data, season, self.now)
        self.assertEqual(result["home"]["last10"]["adjusted_games"], 7)
        self.assertEqual(result["away"]["last5"]["margin"], -14)
        self.assertEqual(result["home"]["same_venue"]["games"], 15)
        self.assertIn("trimmed_vs_expected", result["home"]["last5"])
        self.assertEqual(result["league_games"], 15)
        self.assertEqual(result["errors"]["total"]["games"], 5)
        self.assertEqual(result["errors"]["spread"]["recent_mae"], 5.5)
        self.assertEqual(result["home"]["no_ot"]["games"], 9)
        self.assertEqual(result["home"]["head_to_head"]["games"], 15)
        self.assertEqual(result["away"]["back_to_back"]["games"], 14)
        self.assertEqual(result["home"]["previous5"]["scored"], 108)
        self.assertEqual(result["home"]["last5"]["scored"], 113)
        self.assertEqual(len(result["away"]["games_log"]), 10)
        self.assertEqual(result["away"]["games_log"][0]["date"], "2026-12-15")
        self.assertEqual(result["away"]["games_log"][0]["scored"], 99)
        self.assertTrue(result["home"]["games_log"][0]["overtime"])
        text = self.prepare_projection().replace("｜低｜", "｜按数据｜")
        self.data["recent_comparison"] = result
        out, _ = self.project(text)
        self.assertEqual(out.outlook["evidence"]["games"], 15)
        self.assertEqual(out.outlook["evidence"]["away"], result["away"]["games_log"])
        self.assertEqual(out.outlook["spread"]["confidence"], "低")
        self.assertNotIn("按数据", out.reply)
        games[-1]["home_score"] = 200
        games.append(games[0])
        self.assertEqual(result, recent_comparison(self.data, season, self.now))
        season["capture_completed_at"] = event["commence_time"]
        self.assertIsNone(recent_comparison(self.data, season, self.now + timedelta(days=1)))

    def test_keep_only_supported_market_and_do_not_edit_card(self):
        before = deepcopy(self.data)
        review = prediction.review(self.data, self.now)["game"]
        self.assertEqual(review["date_et"], "2026-12-16")
        self.assertEqual(review["spread"]["threshold"], -1.5)
        self.assertIn("交叉", review["spread"]["hold"])
        self.assertEqual(review["total"]["stress"]["value"], 221)
        self.assertEqual(review["total"]["candidate"], "over")
        text = self.finish(self.raw)
        self.assertIn("先不选边", text)
        self.assertEqual([d["decision"] for d in public_decisions(self.data, text)], ["pass", "lean"])
        self.assertEqual(self.data, before)

    def test_selected_away_sign_and_no_promotion_or_wrong_book(self):
        self.card["spread"].update(status="lean", side=self.card["away"], point=-1.5,
                                   scenarios=[dict(label="近况", value=-2)])
        text = "最终让分：倾向马刺 -1.5"
        self.assertEqual(self.finish(text), text)
        self.assertEqual(prediction.review(self.data, self.now)["game"]["spread"]["threshold"], -1.5)
        for bad in ("最终让分：倾向猛龙 +1.5", "最终大小分：倾向大 220", "最终大小分：推荐大 220",
                    "最终大小分：观望，倾向大 221", "最终大小分：观望，倾向小 220"):
            self.assertTrue(self.finish(bad).endswith("：观望"))
        self.data["selection"]["bookmaker_key"] = "b"
        self.assertTrue(self.finish(text).endswith("：观望"))

    def test_quote_and_tip_rechecked_on_delivery(self):
        line = "最终大小分：观望，倾向大 220"
        self.assertEqual(self.finish(line, self.now + timedelta(minutes=15)), line)
        self.assertIn("过期", self.finish(line, self.now + timedelta(seconds=901)))
        self.assertIn("开打", self.finish(line, self.now + timedelta(minutes=30)))
        self.card["sources"]["total_quote"] = None
        self.assertIn("核实", self.finish(line))

    def test_price_expires_even_if_personal_view_already_had_a_formal_pass(self):
        text = "我的大小分判断：大 220\n\n最终大小分：观望"
        self.assertEqual(self.finish(text), text)
        self.assertIn("只适用于存档线", self.finish(text, self.now + timedelta(seconds=901)))
        self.assertIn("仅作赛前回顾", self.finish(text, self.now + timedelta(minutes=31)))
        self.data["injuries"] = {"previous_boxes": [dict(status="matched", single_source=True,
                                                         players=[dict(played=True, minutes=20)])]}
        self.assertEqual(self.finish(text), text)

    def test_saved_quotation_is_a_comparison_only_and_other_market_stays_current(self):
        self.card["sources"]["spread_quote"] = None
        self.card["spread"].update(status="lean", side=self.card["away"], point=-1.5)
        check = prediction.review(self.data, self.now)["game"]
        self.assertEqual(check["spread"]["comparison"], "saved_only")
        self.assertEqual(check["spread"]["threshold"], -1.5)
        self.assertEqual(check["spread"]["gap"], -4.5)
        self.assertFalse(check["spread"]["view_allowed"])
        self.assertNotIn("candidate", check["spread"])
        self.assertEqual(check["total"]["comparison"], "current")
        self.assertTrue(check["total"]["view_allowed"])
        self.assertEqual(public_decisions(self.data, self.finish(self.raw))[1]["decision"], "lean")
        self.data["stale"] = True
        text = "假如仍是存档线，基准超过让分门槛。\n" + self.raw
        answer = self.finish(text)
        self.assertTrue(answer.startswith("假如仍是存档线"))
        self.assertEqual(answer.count("报价已过期"), 1)
        self.assertEqual([d["decision"] for d in public_decisions(self.data, answer)], ["pass", "pass"])
        self.card["spread"] = None
        self.assertEqual(prediction.review(self.data, self.now)["game"]["spread"]["comparison"], "unpriced")
        self.assertEqual(prediction.review(self.data, self.now + timedelta(hours=1))["game"]["total"]["comparison"],
                         "archive")

    def test_saved_total_pace_sensitivity_does_not_change_the_estimate(self):
        self.data.update(stale=True, team_efficiency=dict(events=dict(
            game=dict(home=dict(pace=97.0), away=dict(pace=102.1)))))
        self.card["total"].update(estimate=214.2, point=212.5,
                                  scenarios=[dict(label="攻防交叉 · 99.5 回合", value=214.7)])
        self.data["recent_comparison"] = dict(
            home=dict(pace_window=dict(possessions=566, games=6, overtime_games=0)),
            away=dict(pace_window=dict(possessions=503.9, games=5, overtime_games=0)))
        before = deepcopy(self.data)
        review = prediction.review(self.data, self.now)["game"]["total"]
        self.assertEqual(review["fixed_efficiency"], dict(cross_total=214.7, break_even_pace=98.5,
                                                        recent_mean_pace=97.6, at_recent_pace=210.4))
        self.assertFalse(review["view_allowed"])
        self.assertEqual(review["gap"], 1.7)
        self.assertEqual(self.data, before)
        self.data["recent_comparison"]["home"]["pace_window"]["overtime_games"] = 1
        item = prediction.review(self.data, self.now)["game"]["total"]
        self.assertNotIn("at_recent_pace", item["fixed_efficiency"])
        self.data["team_efficiency"]["stale"] = True
        self.assertNotIn("fixed_efficiency", prediction.review(self.data, self.now)["game"]["total"])

    def test_differencing_uses_verified_totals_and_no_future_or_incompatible_baseline(self):
        home, away = self.card["home"], self.card["away"]
        self.data["events"][0]["commence_time"] = self.card["commence_time"]
        games = [dict(home=home, away=away, date=f"2026-12-{day:02d}", status="Final",
                      home_score=110 if day <= 10 else 95, away_score=100) for day in range(1, 16)]
        season = dict(fetched_at=self.now.isoformat(), games=games, season=2026)
        header = dict(provider="DunkAPI", season_type="regular", season=2027, method="same formula")
        now = dict(header, fetched_at=self.now.isoformat(), teams={
            home: dict(games=15, wins=10, losses=5, pace=99, pts=105, opp_pts=100)})
        old = dict(header, fetched_at="2026-12-11T13:00:00Z", teams={
            home: dict(games=10, wins=10, losses=0, pace=100, pts=110, opp_pts=100)})
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch("app.services.chat.pace.TEAM_STATS_ROOT", folder))
        (folder/"old").mkdir()
        path = folder/"old"/"team_stats.json"
        path.write_text(json.dumps(old))
        result = prediction.recent_comparison(self.data, season, self.now, now)
        window = result["home"]["pace_window"]
        self.assertEqual((window["games"], window["prior_games"], window["pace"]), (5, 10, 97))
        self.assertEqual(window["scoring_change"], dict(pace=-3.3, efficiency=-11.7))
        self.assertNotIn("pace_window", result["away"])
        self.assertIn("pace_window", service._independent_input("<saved_odds_snapshot>", dict(
            self.data, recent_comparison=result)))
        for change in (dict(teams=None), dict(capture_completed_at="2026-12-18T01:00:00Z"),
                       dict(fetched_at="2026-12-13T12:00:00Z"), dict(provider="other"),
                       dict(method="changed"), dict(season=2025),
                       dict(teams={home: dict(old["teams"][home], pts=111)})):
            with self.subTest(change=change):
                path.write_text(json.dumps(dict(old, **change)))
                revised = prediction.recent_comparison(self.data, season, self.now, now)
                self.assertNotIn("pace_window", revised["home"])
                self.assertEqual(revised["home"]["last5"], result["home"]["last5"])
        path.write_text(json.dumps(old))
        for change in (dict(teams=None), dict(fetched_at="2026-12-10T11:00:00Z"),
                       dict(capture_completed_at=self.card["commence_time"])):
            revised = prediction.recent_comparison(self.data, season, self.now, dict(now, **change))
            self.assertNotIn("pace_window", revised["home"])

    def test_missing_touch_and_contrary_scenarios_and_prose(self):
        for override in (dict(estimate=220), dict(estimate=None), dict(scenarios=[]),
                         dict(scenarios=[dict(label="慢", value=219)]), dict(point=None)):
            self.card["total"] = dict(self.card["total"], estimate=225, scenarios=[dict(label="快", value=227)])
            self.card["total"].update(override)
            self.assertIn("hold", prediction.review(self.data, self.now)["game"]["total"])
        text = "最终让分：倾向马刺 -1.5\n是记录格式示例。"
        self.assertEqual(self.finish(text), text)
        self.data["events"] *= 2
        self.assertEqual(self.finish(self.raw), self.raw)

    def test_duplicate_picks_and_split_crlf_leave_one_pass(self):
        text = "正文。\r\n\r\n最终大小分：观望，倾向大 220\r\n最终大小分：观望，倾向小 220"
        final = self.finish(text)
        self.assertEqual(final.count("最终大小分"), 1)
        self.assertEqual(public_decisions(self.data, final)[0]["decision"], "pass")
        for split in range(len(text)):
            tail = prediction.RecordBuffer()
            visible = tail.feed(text[:split]) + tail.feed(text[split:])
            self.assertNotIn("倾向", visible)
            self.assertEqual(visible + final[tail.sent:], final)

    def test_terminal_formatting_preserves_prose_and_normalizes_only_decisions(self):
        body = "让分：**轮换**还没定。\r\n"
        text = body + "**最终让分：观望。**\r\n**最终大小分**：观望，倾向大 220。"
        final = self.finish(text)
        self.assertEqual(final, body + "最终让分：观望\r\n最终大小分：观望，倾向大 220")
        self.assertEqual(self.finish(text.replace("观望。", "倾向马刺 -1.5")).splitlines()[0], body.rstrip())
        text = "**最终大小分**：观望，倾向大 220。"
        tail = prediction.RecordBuffer()
        self.assertEqual("".join(tail.feed(ch) for ch in text), "")
        self.assertEqual(self.finish(text), "最终大小分：观望，倾向大 220")
        self.assertEqual(public_decisions(self.data, self.finish(text))[0]["decision"], "lean")

    def test_extra_line_at_same_book_does_not_change_the_analyzed_line(self):
        book = self.data["events"][0]["bookmakers"][0]
        book["markets"].append(dict(key="totals", outcomes=[dict(selection="Over", point=221)]))
        self.assertTrue(self.finish("最终大小分：观望，倾向大 221").endswith("：观望"))

    async def test_stream_and_post_publish_and_archive_same_withdrawal(self):
        self.raw = "上一场打了 20 分钟。\n" + self.raw
        self.data["injuries"] = {"previous_boxes": [dict(status="matched", single_source=True,
                                                         players=[dict(played=True, minutes=20)])]}
        request = ChatRequest(messages=[dict(role="user", content="分析这场")])
        cfg = get_settings().model_copy(update=dict(model_name="mock", model_base_url="https://example.invalid",
            model_api_key=SecretStr("mock"), chat_agent_mode=False, chat_analyst_pass=False, memory_mode="off"))
        result = ChatResponse(reply=self.raw, model="mock")

        async def stream(*args):
            for ch in self.raw:
                yield service.TextDelta(ch)
            yield result

        self.enterContext(patch.object(service, "read_board", return_value=OddsBoard(status="unavailable", message="测试")))
        self.enterContext(patch.object(service, "build_payload", return_value=self.data))
        self.enterContext(patch.object(service, "request_model", AsyncMock(return_value=result)))
        self.enterContext(patch.object(service, "stream_model", stream))
        self.enterContext(patch.object(service, "applog", wraps=service.applog))
        self.enterContext(patch.object(service.applog, "save_archive"))
        saved = self.enterContext(patch.object(service, "_archive_forecast", AsyncMock()))
        clock = self.enterContext(patch.object(service, "datetime", wraps=datetime))
        clock.now.return_value = self.now
        posted = await service.chat(request, cfg)
        frames = [s async for s in await service.prepare_stream(request, cfg)]
        deltas = "".join(json.loads(s.split("data: ")[1])["text"] for s in frames if s.startswith("event: delta"))
        self.assertEqual(deltas, posted.reply)
        self.assertEqual(deltas.count("仅单源"), 1)
        self.assertNotIn("倾向马刺", deltas)
        self.assertIn("倾向大", deltas)
        self.assertEqual(json.loads(frames[-1].split("data: ")[1])["reply"], posted.reply)
        self.assertIn("<prediction_review>", service.request_model.call_args.args[2])
        self.assertEqual(saved.await_count, 2)
        self.assertEqual(saved.call_args.args[-1].reply, posted.reply)
        self.assertEqual(service.applog.save_archive.call_args.args[1]["reply"], posted.reply)
        # 推演已完成、文末结果已复核但 done 尚未交付时断开，不能保留为成功预测。
        service.request_model.return_value = ChatResponse(reply="内部摘要", model="mock")
        with patch.object(service, "_web_ready", return_value=False):
            stream = await service.prepare_stream(request, cfg.model_copy(update={"chat_analyst_pass": True}))
            async for frame in stream:
                if "最终大小分" in frame:
                    break
            await stream.aclose()
        self.assertEqual(saved.call_args.args[-2:], ("disconnected", None))
