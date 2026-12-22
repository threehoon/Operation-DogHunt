"""比赛分析层：门槛（含恰好等于门槛）、新伤病三种情况、小样本、理由优先顺序、把握分档和预计范围。"""

import _isolation  # noqa: F401  先于任何 app 模块：测试库、日志目录与记忆开关（见 _isolation.py）
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from app.schemas.chat import OddsSelection
from app.services.chat import prompt as chat_prompt
from app.services.chat.context.payload import build_payload
from app.services.match_analysis import factors
from app.services.match_analysis.card import OVER, RANK_GAP, RANK_NEWS, RANK_PRICE, RANK_REST, SPREAD, TOTAL, UNDER, Factor
from app.services.match_analysis.lean import build_lean, confidence, expected_range, margin_text, pick_side
from app.services.odds.board import build_board

HOME, AWAY = "Denver Nuggets", "Los Angeles Lakers"


def form(home_games=10, away_games=10, margin=0.0, home_total=230.0, away_total=230.0):
    return {"home": {"games": home_games, "avg_game_total": home_total},
            "away": {"games": away_games, "avg_game_total": away_total},
            "home_minus_away_avg_margin": margin}


def reason(key, side, rank, market=SPREAD, label=None):
    return Factor(market, key, label or key, "A", "test", points_to=side, is_reason=True, rank=rank)


class StrengthTests(unittest.TestCase):
    def strength(self, margin, market_margin, **kw):
        missing = []
        return factors.strength(HOME, AWAY, market_margin, form(margin=margin, **kw), None, {}, missing), missing

    def test_gap_exactly_three_is_a_reason(self):
        row, _ = self.strength(4.0, 3.0)  # 4 + 主场 2 = 6，市场 3
        self.assertEqual((row.diff, row.points_to, row.is_reason, row.rank), (3.0, HOME, True, RANK_GAP))

    def test_gap_below_three_is_not_a_reason(self):
        row, _ = self.strength(3.9, 3.0)
        self.assertEqual((row.diff, row.points_to, row.is_reason), (2.9, None, False))

    def test_away_side_when_market_rates_home_higher(self):
        row, _ = self.strength(0.0, 5.0)
        self.assertEqual((row.diff, row.points_to, row.is_reason), (-3.0, AWAY, True))

    def test_small_sample_is_reference_only(self):
        row, _ = self.strength(10.0, 3.0, away_games=4)
        self.assertEqual((row.points_to, row.is_reason, row.rank), (HOME, False, None))
        self.assertIn("不足 5 场", row.note)

    def test_season_rating_wins_and_opposite_form_is_noted(self):
        season = {"model_home_margin": 8.0, "home": {"games": 12}, "away": {"games": 12}}
        row = factors.strength(HOME, AWAY, 4.0, form(margin=-1.0), season, {"season": "t"}, [])
        self.assertEqual((row.ours, row.diff, row.points_to, row.fetched_at), (8.0, 4.0, HOME, "t"))
        self.assertIn("方向和整季相反", row.note)

    def test_season_source_names_ratings_and_home_edge(self):
        season = {"model_home_margin": 5.5, "home_edge": 2.5, "home": {"games": 12, "rating": 4.0}, "away": {"games": 12, "rating": 1.0}}
        row = factors.strength(HOME, AWAY, 4.0, None, season, {"season": "t"}, [])
        self.assertIn("主队实力分 4，客队 1，主场优势 2.5", row.source)

    def test_missing_form_and_season(self):
        missing = []
        self.assertIsNone(factors.strength(HOME, AWAY, 3.0, None, None, {}, missing))
        self.assertEqual(missing, ["实力与战绩（让分）"])


class PaceTests(unittest.TestCase):
    def test_gap_exactly_four_points_to_over(self):
        row = factors.pace(226.0, form(home_total=228.0, away_total=232.0), None, {}, [])
        self.assertEqual((row.ours, row.diff, row.points_to, row.is_reason), (230.0, 4.0, OVER, True))

    def test_gap_below_four(self):
        row = factors.pace(233.9, form(), None, {}, [])
        self.assertEqual((row.diff, row.points_to, row.is_reason), (-3.9, None, False))

    def test_efficiency_projection_first(self):
        row = factors.pace(230.0, form(), {"projection": {"total": 224.0}}, {"team_stats": "t"}, [])
        self.assertEqual((row.ours, row.points_to, row.is_reason, row.fetched_at), (224.0, UNDER, True, "t"))

    def test_small_sample_is_reference_only(self):
        row = factors.pace(220.0, form(home_games=3), None, {}, [])
        self.assertEqual((row.points_to, row.is_reason), (OVER, False))


class RestTests(unittest.TestCase):
    def rest(self, home, away, listed=True):
        event = {"status": "available", "listed_in_schedule": listed,
                 "home": {"team": HOME, **home}, "away": {"team": AWAY, **away}}
        return factors.rest(event, {}, [])

    def test_back_to_back_against_rested(self):
        row = self.rest({"rest_days": 2}, {"back_to_back": True, "rest_days": 0})
        self.assertEqual((row.points_to, row.is_reason, row.rank), (HOME, True, RANK_REST))

    def test_three_in_four_days_counts_as_tired(self):
        row = self.rest({"games_in_4_days": 3, "rest_days": 1}, {"rest_days_at_least": 5})
        self.assertEqual(row.points_to, AWAY)
        self.assertIn("至少休 5 天", row.note)

    def test_both_tired_or_no_rest_day_is_no_reason(self):
        self.assertIsNone(self.rest({"back_to_back": True}, {"back_to_back": True}).points_to)
        self.assertIsNone(self.rest({"back_to_back": True}, {"rest_days": 0}).points_to)

    def test_unmatched_schedule_is_reference_only(self):
        row = self.rest({"rest_days": 2}, {"back_to_back": True}, listed=False)
        self.assertEqual((row.points_to, row.is_reason), (HOME, False))
        self.assertIn("可能对不上", row.note)

    def test_missing_schedule(self):
        missing = []
        self.assertIsNone(factors.rest({"status": "unavailable"}, {}, missing))
        self.assertEqual(missing, ["赛程与体能（让分）"])

    def test_season_fallback_rest_is_conditional_reference(self):
        row = factors.rest({
            "status": "available", "source": "season", "listed_in_schedule": None,
            "home": {"team": HOME, "rest_days": 0, "back_to_back": True},
            "away": {"team": AWAY, "rest_days": 2, "back_to_back": False},
        }, {}, [])
        self.assertEqual((row.points_to, row.is_reason, row.rank), (AWAY, False, None))
        self.assertIn("整季比分", row.source)
        self.assertIn("赛程快照未覆盖本场", row.note)
        self.assertIn("只作参照", row.note)


class InjuryTests(unittest.TestCase):
    def injury(self, home_players, away_players, stale=False, listed=True):
        event = {"home": {"listed": listed, "players": home_players}, "away": {"listed": True, "players": away_players}}
        return factors.injury(HOME, AWAY, {"status": "available", "stale": stale}, event, {}, [])

    def out(self, name, new):
        return {"player": name, "status": "Out", "new_since_last_game": new}

    def test_new_out_points_to_opponent(self):
        row = self.injury([], [self.out("A", True)])
        self.assertEqual((row.points_to, row.is_reason, row.rank), (HOME, True, RANK_NEWS))
        self.assertIn("新伤病缺阵：A", row.note)

    def test_out_already_in_form_is_no_reason(self):
        row = self.injury([], [self.out("B", False)])
        self.assertEqual((row.points_to, row.is_reason), (None, False))
        self.assertIn("上一场前已列缺阵", row.note)
        self.assertIn("实际出场和历史影响未核实", row.note)

    def test_unknown_newness_is_no_reason(self):
        row = self.injury([self.out("C", None)], [])
        self.assertIsNone(row.points_to)
        self.assertIn("无法确定是否新伤病", row.note)

    def test_new_outs_on_both_sides_cancel(self):
        row = self.injury([self.out("C", True)], [self.out("A", True)])
        self.assertIsNone(row.points_to)
        self.assertIn("互相抵消", row.note)

    def test_unlisted_and_stale_notes(self):
        row = self.injury([], [{"player": "D", "status": "Day-To-Day"}], stale=True, listed=False)
        self.assertIn("未列出伤病，不等于确认全员可出场", row.note)
        self.assertIn("出场待定：D", row.note)
        self.assertIn("超过 12 小时", row.note)

    def test_missing_injuries(self):
        missing = []
        self.assertIsNone(factors.injury(HOME, AWAY, None, None, {}, missing))
        self.assertEqual(missing, ["伤病情况未知（让分、大小分）"])


class MarketFactorTests(unittest.TestCase):
    def signal(self, home_pair, total_pair):
        return {"movement": {"snapshots": 2, "consensus_home_point": home_pair, "consensus_total": total_pair}}

    def test_spread_move_of_exactly_one(self):
        row = factors.movement(SPREAD, self.signal([-5.0, -6.0], [230.0, 230.0]), HOME, AWAY)
        self.assertEqual((row.diff, row.points_to, row.is_reason, row.rank), (-1.0, HOME, True, RANK_NEWS))
        row = factors.movement(SPREAD, self.signal([-5.0, -4.0], [230.0, 230.0]), HOME, AWAY)
        self.assertEqual(row.points_to, AWAY)

    def test_small_move_and_single_snapshot(self):
        row = factors.movement(TOTAL, self.signal([-5.0, -5.0], [230.0, 230.5]), HOME, AWAY)
        self.assertEqual((row.points_to, row.is_reason), (None, False))
        row = factors.movement(TOTAL, {"movement": {"snapshots": 1}}, HOME, AWAY)
        self.assertIn("只有一份快照", row.note)

    def test_total_move_up_points_to_over(self):
        row = factors.movement(TOTAL, self.signal([-5.0, -5.0], [228.0, 229.0]), HOME, AWAY)
        self.assertEqual(row.points_to, OVER)

    def test_price_only_with_selected_book(self):
        signal = {"spread": {"consensus_home_point": -6.75, "selected": {"home_point": -6.5, "diff_vs_consensus": 0.25, "better_for": HOME}}}
        self.assertIsNone(factors.price(SPREAD, signal, None))
        row = factors.price(SPREAD, signal, "draftkings")
        self.assertEqual((row.points_to, row.is_reason, row.rank), (HOME, True, RANK_PRICE))
        signal["spread"]["selected"].update(better_for=None, diff_vs_consensus=0)
        self.assertFalse(factors.price(SPREAD, signal, "draftkings").is_reason)


class LeanTests(unittest.TestCase):
    def test_earlier_rank_wins(self):
        rows = [reason("injury", HOME, RANK_NEWS), reason("strength", AWAY, RANK_GAP), reason("rest", AWAY, RANK_REST)]
        self.assertEqual(pick_side(rows, SPREAD, HOME, AWAY), (HOME, False))

    def test_tie_in_rank_moves_to_next_rank(self):
        rows = [reason("injury", HOME, RANK_NEWS), reason("movement", AWAY, RANK_NEWS), reason("rest", AWAY, RANK_REST)]
        self.assertEqual(pick_side(rows, SPREAD, HOME, AWAY), (AWAY, False))

    def test_more_reasons_in_same_rank_wins(self):
        rows = [reason("injury", HOME, RANK_NEWS), reason("movement", HOME, RANK_NEWS), reason("x", AWAY, RANK_NEWS)]
        self.assertEqual(pick_side(rows, SPREAD, HOME, AWAY), (HOME, False))

    def test_fallback_uses_reference_then_gap_direction_then_default(self):
        ref = Factor(SPREAD, "rest", "r", "A", "t", points_to=AWAY)
        self.assertEqual(pick_side([ref], SPREAD, HOME, AWAY), (AWAY, True))
        gap = Factor(TOTAL, "pace", "p", "A", "t", diff=2.0)
        self.assertEqual(pick_side([gap], TOTAL, HOME, AWAY), (OVER, True))
        self.assertEqual(pick_side([], SPREAD, HOME, AWAY), (HOME, True))
        self.assertEqual(pick_side([], TOTAL, HOME, AWAY), (UNDER, True))

    def test_high_needs_two_medium_with_a_strong_one_and_known_injuries(self):
        rows = [reason("strength", HOME, RANK_GAP), reason("rest", HOME, RANK_REST)]
        self.assertEqual(confidence(rows, HOME, False, True)[0], "高")
        self.assertEqual(confidence(rows, HOME, False, False)[0], "中")
        self.assertEqual(confidence(rows + [reason("price", AWAY, RANK_PRICE)], HOME, False, True)[0], "中")

    def test_news_and_rest_only_caps_at_medium(self):
        rows = [reason("injury", HOME, RANK_NEWS), reason("rest", HOME, RANK_REST)]
        level, why, basis = confidence(rows, HOME, False, True)
        self.assertEqual((level, basis), ("中", ["injury", "rest"]))
        self.assertIn("最多到中", why)

    def test_price_alone_or_opposing_medium_is_low(self):
        self.assertEqual(confidence([reason("price", HOME, RANK_PRICE)], HOME, False, True)[0], "低")
        rows = [reason("injury", HOME, RANK_NEWS), reason("rest", AWAY, RANK_REST)]
        self.assertEqual(confidence(rows, HOME, False, True)[0], "低")
        self.assertEqual(confidence([], HOME, True, True)[0], "低")

    def test_expected_range_width_and_line_side(self):
        adjust, span, note = expected_range(6.75, 6.5, 1, 1.0)
        self.assertEqual((adjust, span, note), (1.25, [5.0, 11.0], ""))
        # 所选的线在共识更外侧：中点挪到线外半分
        adjust, span, note = expected_range(3.0, 4.0, 1, 0.5)
        self.assertEqual(span, [1.5, 7.5])
        self.assertIn("线外半分", note)
        self.assertLessEqual(span[1] - span[0], 6)

    def test_margin_text(self):
        self.assertEqual(margin_text(HOME, AWAY, 2, 8), f"{HOME} 赢 2–8 分")
        self.assertEqual(margin_text(HOME, AWAY, -8, -2), f"{AWAY} 赢 2–8 分")
        self.assertEqual(margin_text(HOME, AWAY, -2, 4), f"{AWAY} 赢 2 分到 {HOME} 赢 4 分")

    def test_build_lean_adjusts_by_half_the_gap(self):
        gap = Factor(SPREAD, "strength", "实力差距", "A", "t", diff=4.0, points_to=HOME, is_reason=True, rank=RANK_GAP)
        lean = build_lean(SPREAD, [gap], HOME, AWAY, 3.0, lambda side: (-3.0, "fanduel"), True)
        self.assertEqual((lean.side, lean.point, lean.book, lean.confidence, lean.adjust, lean.expected),
                         (HOME, -3.0, "fanduel", "中", 2.0, [2.0, 8.0]))
        self.assertIsNone(build_lean(TOTAL, [], HOME, AWAY, None, lambda side: (None, None), True))

    def test_build_lean_says_when_data_is_missing(self):
        lean = build_lean(TOTAL, [], HOME, AWAY, 224.5, lambda side: (224.5, "draftkings"), True)
        self.assertEqual((lean.side, lean.weak, lean.confidence), (UNDER, True, "低"))
        self.assertIn("缺少节奏与得分资料", lean.confidence_reason)


class SnapshotCardTests(unittest.TestCase):
    """用 S-001 + D-001 固定快照走完整的 payload，核对湖人对掘金那张卡。"""

    def payload(self, selected=True, stats=None, missing_market=None):
        from app.services.odds.injuries import load_injuries
        from app.services.odds.schedule import load_schedule
        folder = chat_prompt.CHAT_DIR / chat_prompt.EVAL_DIR / "snapshots"
        data = json.loads((folder / "D-001.json").read_text(encoding="utf-8"))
        snap = json.loads((folder / "S-001.json").read_text(encoding="utf-8"))
        if missing_market:
            event = next(e for e in snap["raw_events"] if e["id"] == snap["_eval"]["selection"]["event_id"])
            book = next(b for b in event["bookmakers"] if b["key"] == snap["_eval"]["selection"]["bookmaker_key"])
            book["markets"] = [m for m in book["markets"] if m["key"] != missing_market]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("schedule", "injuries"):
                (root / name / "x").mkdir(parents=True)
                (root / name / "x" / f"{name}.json").write_text(json.dumps(data[name]), encoding="utf-8")
            schedule, injuries = load_schedule(root / "schedule"), load_injuries(root / "injuries")
        now = datetime.fromisoformat(snap["_eval"]["now"].replace("Z", "+00:00"))
        selection = OddsSelection(**snap["_eval"]["selection"]) if selected else None
        with patch("app.services.chat.context.payload.datetime", wraps=datetime) as clock:
            clock.now.return_value = now
            return build_payload(build_board(snap, now), selection, None, [], schedule, injuries, stats=stats)

    def test_selected_card(self):
        card = self.payload()["analysis"]["s001-lal-den"]
        self.assertEqual((card["book"], card["consensus_home_point"], card["consensus_total"]), ("draftkings", -6.75, 231.0))
        spread = card["spread"]
        self.assertEqual((spread["side"], spread["point"], spread["book"], spread["confidence"]),
                         ("Pass", -6.5, "draftkings", "未评级"))
        self.assertEqual(spread["basis"], [])
        self.assertEqual(spread["expected"], [])
        self.assertEqual(card["total"]["status"], "pass")
        self.assertFalse(any(f["is_reason"] for f in card["factors"]))
        self.assertTrue(card["missing"])
        self.assertIsInstance(card["disclosures"], list)

    def test_whole_board_has_a_card_per_event_and_no_price_rows(self):
        analysis = self.payload(selected=False)["analysis"]
        self.assertEqual(len(analysis), 3)
        for card in analysis.values():
            self.assertIsNone(card["book"])
            self.assertFalse([f for f in card["factors"] if f["key"] == "price"])
            self.assertEqual(card["spread"]["expected"], [])

    def test_selected_missing_market_does_not_borrow_another_book(self):
        for market, lean, other, label in (("spreads", "spread", "total", "让分"), ("totals", "total", "spread", "总分")):
            with self.subTest(market=market):
                card = self.payload(missing_market=market)["analysis"]["s001-lal-den"]
                self.assertEqual(card["book"], "draftkings")
                self.assertIsNone(card[lean])
                self.assertIn(f"draftkings {label}报价", card["missing"])
                self.assertEqual(card[other]["book"], "draftkings")

    def test_unselected_missing_market_can_use_available_book(self):
        for market, lean in (("spreads", "spread"), ("totals", "total")):
            with self.subTest(market=market):
                card = self.payload(selected=False, missing_market=market)["analysis"]["s001-lal-den"]
                self.assertIsNone(card["book"])
                self.assertEqual(card[lean]["book"], "fanduel")

    def test_cache_hits_when_sources_unchanged(self):
        from app.services.match_analysis import cache
        cache.clear()
        first, second = {}, {}
        cards = self.payload(selected=False, stats=first)["analysis"]
        again = self.payload(selected=False, stats=second)["analysis"]
        self.assertEqual((first["cache_hits"], first["cache_misses"]), (0, 3))
        self.assertEqual((second["cache_hits"], second["cache_misses"]), (3, 0))
        self.assertEqual(cards, again)
        self.assertIn("analysis_ms", second)
        selected = {}
        self.payload(stats=selected)  # 换成选场（带平台）是另一张卡
        self.assertEqual(selected["cache_misses"], 1)


class DisclosuresTests(unittest.TestCase):
    def call(self, rest=None, injuries=None, injury=None, extras=None, now=None, tip=None):
        from datetime import timezone
        from types import SimpleNamespace
        from app.services.match_analysis import _disclosures
        event = SimpleNamespace(home_team=HOME, away_team=AWAY)
        card = SimpleNamespace(spread=SimpleNamespace(confidence_reason=""), total=SimpleNamespace(confidence_reason=""))
        now = now or datetime(2026, 11, 11, 12, tzinfo=timezone.utc)
        tip = tip or datetime(2026, 11, 12, 0, tzinfo=timezone.utc)
        return _disclosures(event, card, [], rest, injuries, injury, now, tip, extras)

    def test_failed_extras_are_disclosed_with_labels(self):
        items = self.call(extras={"steps": {"schedule": {"status": "failed"}, "injuries": {"status": "done"}}})
        self.assertTrue(any("后台资料刷新失败" in item and "赛程（schedule）未更新" in item for item in items))
        self.assertFalse(any("后台资料刷新失败" in item and "伤病（injuries）" in item for item in items))

    def test_season_rest_and_missing_injuries_are_disclosed(self):
        rest = {"status": "available", "source": "season", "listed_in_schedule": None,
                "home": {"team": HOME}, "away": {"team": AWAY}}
        items = self.call(rest=rest)
        self.assertTrue(any("整季比分" in item and "有条件的数据" in item for item in items))
        self.assertTrue(any("伤病名单缺失或已过期" in item for item in items))

    def test_new_out_and_unknown_out_are_named(self):
        injuries = {"status": "available"}
        injury = {
            "home": {"listed": True, "players": [{"player": "Nikola Jokic", "status": "Out", "new_since_last_game": True}]},
            "away": {"listed": True, "players": [{"player": "LeBron James", "status": "Out", "new_since_last_game": None}]},
        }
        items = self.call(rest=None, injuries=injuries, injury=injury)
        self.assertTrue(any("Nikola Jokic" in item and "新增缺阵" in item for item in items))
        self.assertTrue(any("LeBron James" in item and "无法确认是否新近" in item for item in items))


class DecisionGateTests(unittest.TestCase):
    """压力测试只披露、不参与否决；中心情景跨线仍然阻断。"""

    class Fit:
        def __init__(self, scores):
            self._scores = scores
            self.errors = {TOTAL: [0.0] * 100, SPREAD: [0.0] * 100}

        def predict(self, home, away):
            return self._scores

    def event(self):
        from app.schemas.odds import OddsBookmaker, OddsEvent, OddsMarket, OddsOutcome
        return OddsEvent(id="e1", commence_time="2026-12-21T00:00:00Z", home_team=HOME, away_team=AWAY,
                         bookmakers=[OddsBookmaker(key="alpha", title="Alpha", markets=[
                             OddsMarket(key="totals", updated_at="2026-12-20T23:00:00Z", outcomes=[
                                 OddsOutcome(selection=OVER, point=220.0, price=1.91),
                                 OddsOutcome(selection=UNDER, point=220.0, price=1.91)])])])

    def decide(self, scenarios, blockers=()):
        from app.services.match_analysis.decision import decide
        return decide(self.event(), None, TOTAL, 220.0, self.Fit((115.0, 112.0)), scenarios, list(blockers))

    def test_stress_crossing_does_not_veto_lean(self):
        scenarios = [{"label": "攻防交叉 · 100 回合", "value": 226.0, "stress": False},
                     {"label": "主队按对手限制命中率（每回合一投）", "value": 205.0, "stress": True}]
        result = self.decide(scenarios)
        self.assertEqual(result.status, "lean")
        self.assertEqual(result.side, OVER)
        self.assertIn("压力测试跨线（仅披露，不参与否决）", result.confidence_reason)
        self.assertNotIn("情景跨线：", result.confidence_reason)

    def test_core_crossing_still_vetoes_and_discloses_stress(self):
        scenarios = [{"label": "近况攻守交叉", "value": 210.0, "stress": False},
                     {"label": "主队按对手限制命中率（每回合一投）", "value": 205.0, "stress": True}]
        result = self.decide(scenarios)
        self.assertEqual(result.status, "pass")
        self.assertIn("情景跨线：近况攻守交叉 210，对照 220", result.confidence_reason)
        self.assertIn("压力测试跨线（仅披露，不参与否决）", result.confidence_reason)

    def test_stress_disclosure_is_kept_when_other_blocker_stops_decision(self):
        scenarios = [{"label": "主队按对手限制命中率（每回合一投）", "value": 205.0, "stress": True}]
        result = self.decide(scenarios, ["出场或轮换影响待核：Someone"])
        self.assertEqual(result.status, "pass")
        self.assertIn("出场或轮换影响待核：Someone", result.confidence_reason)
        self.assertIn("压力测试跨线（仅披露，不参与否决）", result.confidence_reason)


class RotationGateTests(unittest.TestCase):
    def make_db(self, directory, rows):
        import sqlite3
        path = Path(directory) / "player_history.sqlite3"
        conn = sqlite3.connect(path)
        conn.execute("create table player_games (player text, player_id text, minutes real, played integer)")
        conn.executemany("insert into player_games values (?,?,?,?)", rows)
        conn.commit()
        conn.close()
        return Path(directory)

    def test_unique_name_uses_average_minutes_and_guards(self):
        from app.services.match_analysis import rotation
        with tempfile.TemporaryDirectory() as directory:
            root = self.make_db(directory, [("Bench Wing", "1", 12.0, 1), ("Bench Wing", "1", 16.0, 1),
                                            ("Starter", "2", 32.0, 1), ("Same Name", "3", 10.0, 1),
                                            ("Same Name", "4", 22.0, 1), ("DNP Only", "5", 30.0, 0)])
            self.assertAlmostEqual(rotation.season_minutes("Bench  Wing", root), 14.0)
            self.assertAlmostEqual(rotation.is_minor({"player": "Bench Wing", "status": "Questionable"}, root=root), 14.0)
            self.assertIsNone(rotation.is_minor({"player": "Bench Wing", "status": "Out"}, root=root))
            self.assertIsNone(rotation.is_minor({"player": "Starter", "status": "Questionable"}, root=root))
            self.assertIsNone(rotation.is_minor({"player": "Same Name", "status": "Questionable"}, root=root))
            self.assertIsNone(rotation.is_minor({"player": "Unknown", "status": "Questionable"}, root=root))
            self.assertIsNone(rotation.is_minor({"player": "DNP Only", "status": "Questionable"}, root=root))
            # 批次快照只保存普通字典：数据库改动或消失都不影响已固定的判断。
            snapshot = rotation.build_index(root)
            self.assertAlmostEqual(rotation.is_minor({"player": "Bench Wing", "status": "Questionable"}, snapshot), 14.0)
            (root / "player_history.sqlite3").unlink()
            self.assertAlmostEqual(rotation.is_minor({"player": "Bench Wing", "status": "Questionable"}, snapshot), 14.0)
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(rotation.season_minutes("Bench Wing", Path(directory)))

    def test_minor_pending_player_no_longer_blocks_and_is_disclosed(self):
        from unittest.mock import patch
        from app.services.match_analysis import cache, rotation
        real = rotation.is_minor

        def fake(player, index=None, root=None):
            if player.get("player") == "Nuggets Wing C":
                return 12.0
            return real(player, index, root)

        cache.clear()
        with patch.object(rotation, "is_minor", fake):
            card = SnapshotCardTests.payload(self)["analysis"]["s001-lal-den"]
        self.assertNotIn("Nuggets Wing C", card["spread"]["confidence_reason"])
        self.assertIn("出场或轮换影响待核：Lakers Guard A", card["spread"]["confidence_reason"])
        self.assertTrue(any("按角色球员处理（不阻断）" in item and "Nuggets Wing C" in item
                            for item in card["disclosures"]))


class DiagnosticsStressRuleTests(unittest.TestCase):
    def test_stress_disclosure_maps_to_its_own_gate(self):
        from app.services.strategy_lab import diagnostics
        choice = {"status": "pass", "confidence_reason": "出场或轮换影响待核：X；压力测试跨线（仅披露，不参与否决）：主队按对手限制命中率（每回合一投） 205，对照 220"}
        gates = diagnostics.blockers(choice)
        self.assertEqual(set(gates), {"ROTATION", "STRESS"})


if __name__ == "__main__":
    unittest.main()
