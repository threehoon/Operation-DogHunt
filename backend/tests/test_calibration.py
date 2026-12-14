import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from app.services import calibration

HOME, AWAY = "Boston Celtics", "New York Knicks"
DAY = "2026-11-21"
COMMENCE = "2026-11-22T01:00:00Z"


def lean(market, side, point, confidence="中", expected=None):
    return {"market": market, "side": side, "point": point, "book": "fanduel",
            "confidence": confidence, "confidence_reason": "测试用", "basis": ["price"],
            "weak": False, "adjust": 0.0, "expected": expected if expected is not None else [0.0, 0.0]}


def card(event="nba-event", home=HOME, away=AWAY, commence=COMMENCE, spread=None, total=None):
    row = {"event_id": event, "home": home, "away": away, "commence_time": commence,
           "book": "fanduel", "version": "test"}
    if spread is not None:
        row["spread"] = spread
    if total is not None:
        row["total"] = total
    return row


def v2_pick(market, side="Pass", point=None, estimate=None):
    status, confidence = ("pass", "未评级") if side == "Pass" else ("lean", "低")
    return dict(lean(market, side, point, confidence), status=status, estimate=estimate)


def v2_card(event="nba-event", spread=None, total=None, home_point=None, total_line=None):
    return dict(card(event, spread=spread, total=total), version="match_analysis_v2",
                consensus_home_point=home_point, consensus_total=total_line)


def game(home_score=None, away_score=None, day=DAY, home=HOME, away=AWAY, game_id=1):
    row = {"id": game_id, "date": day, "home": home, "away": away,
           "status": "Final" if home_score is not None else "Scheduled"}
    if home_score is not None:
        row.update(home_score=home_score, away_score=away_score)
    return row


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.traces = self.root / "traces"
        self.traces.mkdir()
        self.season_root = self.root / "season"

    def tearDown(self):
        self.tmp.cleanup()

    def season(self, *games, season=2026):
        directory = self.season_root / "20261201T000000Z-abc"
        directory.mkdir(parents=True, exist_ok=True)
        record = {"provider": "balldontlie", "fetched_at": "2026-12-01T00:00:00Z",
                  "capture_completed_at": "2026-12-01T00:05:00Z", "season": season,
                  "season_type": "regular", "through": "2026-11-30", "games": list(games)}
        (directory / "season.json").write_text(json.dumps(record), encoding="utf-8")

    def test_new_cards_need_completed_answer_before_scoring(self):
        self.season(game(110, 100))
        pick = v2_pick('total', 'Over', 201, 210)
        future = '2026-11-21T20:01:00Z'
        self.trace('late', dict(v2_card('late', total=pick), sources={'odds':future}))
        self.trace('factor', dict(v2_card('factor', total=pick), factors=[{'fetched_at':future}]))
        self.trace('end', v2_card('end', total=pick), complete=False)
        self.trace('valid', v2_card('valid', total=pick))
        self.assertEqual(self.report()['v2']['markets']['total']['samples'], 1)

    def trace(self, name, *cards, started="2026-11-21T20:00:00Z", complete=True, **metadata):
        if complete and any(c.get('version') == 'match_analysis_v2' for c in cards):
            metadata.setdefault('reply_complete', True)
            metadata.setdefault('ended_at', started)
        payload = {"trace_id": name, "started_at": started, "outcome": "ok",
                   "analysis_cards": {row["event_id"]: row for row in cards}, **metadata}
        (self.traces / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")

    def report(self):
        return calibration.report(self.traces, self.season_root)

    def test_home_favorite_that_covers_is_a_win_and_measures_the_gap(self):
        self.season(game(110, 100))
        self.trace("t1", card(spread=lean("spread", HOME, -5.5, "高", [5.0, 9.0])))
        market = self.report()["markets"]["spread"]
        self.assertEqual((market["samples"], market["wins"], market["losses"]), (1, 1, 0))
        self.assertEqual(market["hit_rate"], 1.0)
        self.assertEqual(market["mae"], 3.0)
        self.assertEqual(market["buckets"]["高"]["samples"], 1)

    def test_underdog_that_covers_loses_the_game_but_wins_the_bet(self):
        self.season(game(102, 100))
        self.trace("t1", card(spread=lean("spread", AWAY, 3.5, "低")))
        market = self.report()["markets"]["spread"]
        self.assertEqual((market["wins"], market["losses"]), (1, 0))
        self.assertEqual(market["buckets"]["低"]["wins"], 1)

    def test_home_favorite_that_fails_to_cover_is_a_loss(self):
        self.season(game(105, 100))
        self.trace("t1", card(spread=lean("spread", HOME, -8.5, "中")))
        market = self.report()["markets"]["spread"]
        self.assertEqual((market["wins"], market["losses"]), (0, 1))

    def test_away_favorite_that_covers_is_a_win(self):
        self.season(game(100, 110))
        self.trace("t1", card(spread=lean("spread", AWAY, -4.5, "高")))
        market = self.report()["markets"]["spread"]
        self.assertEqual((market["wins"], market["losses"]), (1, 0))

    def test_landing_exactly_on_the_number_is_a_push(self):
        self.season(game(103, 100))
        self.trace("t1", card(spread=lean("spread", HOME, -3.0, "中")))
        market = self.report()["markets"]["spread"]
        self.assertEqual((market["wins"], market["losses"], market["pushes"]), (0, 0, 1))
        self.assertIsNone(market["hit_rate"])
        self.assertEqual(market["samples"], 1)

    def test_total_reads_over_and_under_from_the_same_final_score(self):
        self.season(game(110, 105))
        self.trace("t1", card(total=lean("total", "Over", 210.5, "高", [212.0, 216.0])))
        self.trace("t2", card(event="nba-event-b", total=lean("total", "Under", 210.5, "低")))
        market = self.report()["markets"]["total"]
        self.assertEqual((market["samples"], market["wins"], market["losses"]), (2, 1, 1))
        self.assertEqual(market["buckets"]["高"]["wins"], 1)
        self.assertEqual(market["buckets"]["低"]["losses"], 1)

    def test_under_side_wins_when_the_total_stays_low(self):
        self.season(game(100, 95))
        self.trace("t1", card(total=lean("total", "Under", 210.5, "中")))
        market = self.report()["markets"]["total"]
        self.assertEqual(market["wins"], 1)
        self.assertEqual(market["buckets"]["中"]["samples"], 1)

    def test_unfinished_game_is_not_a_sample(self):
        self.season(game())
        self.trace("t1", card(spread=lean("spread", HOME, -3.0, "高")))
        report = self.report()
        self.assertEqual(report["counts"]["settled"], 0)
        self.assertEqual(report["markets"]["spread"]["samples"], 0)
        self.assertTrue(any("先别据此改提示词" in line for line in report["warnings"]))

    def test_in_progress_score_is_not_a_final(self):
        self.season(dict(game(56, 51), status="Halftime"))
        self.trace("t1", card(spread=lean("spread", HOME, -3.0)))
        self.assertEqual(self.report()["counts"]["settled"], 0)

    def test_latest_trace_for_the_same_event_replaces_the_earlier_one(self):
        self.season(game(110, 100))
        self.trace("old", card(spread=lean("spread", HOME, -5.5, "低")), started="2026-11-21T18:00:00Z")
        self.trace("new", card(spread=lean("spread", HOME, -5.5, "高")), started="2026-11-21T20:00:00Z")
        report = self.report()
        self.assertEqual(report["counts"]["settled"], 1)
        self.assertEqual(report["counts"]["duplicates"], 1)
        self.assertEqual(report["markets"]["spread"]["buckets"]["高"]["samples"], 1)
        self.assertEqual(report["markets"]["spread"]["buckets"]["低"]["samples"], 0)

    def test_only_complete_pregame_answers_can_replace_an_earlier_pick(self):
        self.season(game(110, 100))
        self.trace("valid", card(spread=lean("spread", HOME, -5.5)),
                   outcome="done", reply_complete=True, ended_at="2026-11-21T20:01:00Z")
        late = card(spread=lean("spread", AWAY, 5.5))
        self.trace("after", late, started="2026-11-22T01:01:00Z")
        self.trace("crosses", late, started="2026-11-22T00:59:00Z", ended_at="2026-11-22T09:00:00+08:00")
        self.trace("disconnected", late, started="2026-11-21T21:00:00Z", outcome="disconnected")
        self.trace("partial", late, started="2026-11-21T22:00:00Z", outcome="done", reply_complete=False)
        report = self.report()
        self.assertEqual(report["markets"]["spread"]["wins"], 1)
        self.assertEqual(report["counts"]["duplicates"], 0)

    def test_missing_or_malformed_times_do_not_fall_back_to_file_time(self):
        self.season(game(110, 100))
        for name, fields in [("missing", {"started": None}), ("invalid", {"started": "bad"}),
                             ("naive", {"started": "2026-11-21T20:00:00"}), ("end", {"ended_at": "bad"})]:
            self.trace(name, card(event=name, total=lean("total", "Over", 201)), **fields)
        self.assertEqual(self.report()["counts"]["settled"], 0)

    def test_latest_valid_answer_is_ordered_by_completion(self):
        self.season(game(110, 100))
        self.trace("first", card(spread=lean("spread", AWAY, 5.5)),
                   started="2026-11-21T20:01:00Z", ended_at="2026-11-21T20:02:00Z")
        self.trace("last", card(spread=lean("spread", HOME, -5.5)), ended_at="2026-11-21T20:03:00Z")
        self.assertEqual(self.report()["markets"]["spread"]["wins"], 1)

    def test_card_and_archive_sources_must_predate_each_game(self):
        self.season(game(110, 100))
        pick = lean("spread", HOME, -2.5)
        self.trace("board", card(event="board", spread=pick), sources={"odds": {"fetched_at": COMMENCE}})
        self.trace("mixed", dict(card(event="season", spread=pick), sources={"season": COMMENCE}),
                   dict(card(event="factor", spread=pick), factors=[{"fetched_at": COMMENCE}]),
                   dict(card(event="valid", spread=pick), sources={"injuries": None}),
                   sources={"odds": {"fetched_at": "2026-11-21T17:00:00Z"}, "history_files": 3, "carried": True})
        self.assertEqual(self.report()["markets"]["spread"]["samples"], 1)

    def test_latest_v2_pass_replaces_earlier_picks_only_for_its_own_market(self):
        self.season(game(110, 100))
        self.trace("old", card(spread=lean("spread", HOME, -5), total=lean("total", "Over", 200)))
        pick = v2_pick("spread", HOME, -5, 8)
        self.trace("lean", v2_card(spread=pick), started="2026-11-21T21:00:00Z")
        self.trace("pass", v2_card(spread=v2_pick("spread")), started="2026-11-21T22:00:00Z")
        self.trace("post", v2_card(spread=pick), started=COMMENCE)
        report = self.report()
        self.assertEqual(report["markets"]["spread"]["samples"], 0)
        self.assertEqual(report["markets"]["total"]["wins"], 1)
        self.assertEqual(report["counts"]["settled"], 1)
        self.assertEqual((report["counts"]["samples"], report["counts"]["duplicates"]), (2, 1))
        self.assertEqual(report["v2"]["version"], "match_analysis_v2")
        spread = report["v2"]["markets"]["spread"]
        self.assertEqual((spread["samples"], spread["passes"], spread["leans"], spread["coverage"]), (1, 1, 0, 0))
        self.assertEqual((spread["wins"], spread["losses"], spread["pushes"], spread["hit_rate"]), (0, 0, 0, None))
        self.assertIsNone(report["v2"]["markets"]["total"]["coverage"])

    def test_equal_timestamps_do_not_let_filename_order_overrule_pass(self):
        self.season(game(110, 100))
        self.trace("a", v2_card(spread=v2_pick("spread", HOME, -5, 9)))
        self.trace("b", v2_card(spread=v2_pick("spread", point=-5)))
        self.assertEqual(self.report()["v2"]["markets"]["spread"]["passes"], 1)

    def test_v2_decisions_count_coverage_but_only_win_loss_count_towards_hit_rate(self):
        self.season(game(110, 100))
        self.trace("v2", v2_card("over", total=v2_pick("total", "Over", 205, 208)),
                   v2_card("under", total=v2_pick("total", "Under", 205, 204)),
                   v2_card("push", total=v2_pick("total", "Over", 210, 211)),
                   v2_card("pass", total=v2_pick("total")))
        report = self.report()
        self.assertEqual(report["markets"]["total"]["buckets"]["低"]["samples"], 0)
        total = report["v2"]["markets"]["total"]
        self.assertEqual((total["samples"], total["passes"], total["leans"], total["coverage"]), (4, 1, 3, 0.75))
        self.assertEqual((total["wins"], total["losses"], total["pushes"], total["hit_rate"]), (1, 1, 1, 0.5))

    def test_v2_mae_compares_only_paired_estimates_and_consensus_in_home_margin_units(self):
        self.season(game(110, 100))
        self.trace("v2",
                   v2_card("lean", v2_pick("spread", AWAY, 8.5, 8), v2_pick("total", "Over", 214, 215), -7, 212),
                   v2_card("pass", v2_pick("spread", estimate=13), v2_pick("total", estimate=209), -9, 206),
                   v2_card("no-line", v2_pick("spread", AWAY, 7, -20), v2_pick("total", "Under", 215, 210)),
                   v2_card("no-model", v2_pick("spread"), v2_pick("total"), 0, 250))
        markets = self.report()["v2"]["markets"]
        spread, total = markets["spread"], markets["total"]
        self.assertEqual(spread["mae"], 11.667)
        self.assertEqual(total["mae"], 2)
        self.assertEqual(spread["paired_mae"], {"games": 2, "estimate": 2.5, "consensus": 2})
        self.assertEqual(total["paired_mae"], {"games": 2, "estimate": 3, "consensus": 3})
        self.assertEqual((spread["passes"], spread["losses"]), (2, 2))

    def test_v2_no_paired_games_has_no_mae_and_does_not_use_expected_midpoint(self):
        self.season(game(110, 100))
        self.trace("v2", v2_card(spread=v2_pick("spread"), home_point=-4))
        spread = self.report()["v2"]["markets"]["spread"]
        self.assertIn("paired_mae", spread)
        self.assertEqual(spread["paired_mae"], {"games": 0, "estimate": None, "consensus": None})
        self.assertIsNone(spread["mae"])

    def test_unknown_confidence_and_missing_point_are_skipped(self):
        self.season(game(110, 100))
        self.trace("t1", card(spread=lean("spread", HOME, -3.0, "很高"), total=lean("total", "Over", None, "中")))
        report = self.report()
        self.assertEqual(report["counts"]["settled"], 0)

    def test_broken_trace_file_is_counted_not_raised(self):
        self.season(game(110, 100))
        (self.traces / "broken.json").write_text("{not json", encoding="utf-8")
        report = self.report()
        self.assertEqual(report["counts"]["unreadable"], 1)
        self.assertEqual(report["counts"]["settled"], 0)

    def test_empty_workspace_reports_zeros_without_failing(self):
        report = self.report()
        self.assertEqual(report["counts"]["traces"], 0)
        self.assertIsNone(report["markets"]["spread"]["hit_rate"])
        self.assertIsNone(report["season"])

    def test_high_confidence_that_does_not_beat_low_is_warned(self):
        self.season(game(101, 100))
        for index in range(3):
            self.trace(f"high{index}", card(event=f"high-{index}", spread=lean("spread", HOME, -5.5, "高")))
            self.trace(f"low{index}", card(event=f"low-{index}", spread=lean("spread", AWAY, 2.0, "低")))
        report = self.report()
        self.assertEqual(report["markets"]["spread"]["buckets"]["高"]["hit_rate"], 0.0)
        self.assertEqual(report["markets"]["spread"]["buckets"]["低"]["hit_rate"], 1.0)
        self.assertTrue(any("没有超过低把握" in line for line in report["warnings"]))

    def test_enough_samples_without_a_spread_gap_stay_quiet(self):
        self.season(game(101, 100))
        for index in range(4):
            self.trace(f"high{index}", card(event=f"high-{index}", spread=lean("spread", HOME, 2.0, "高")))
            self.trace(f"low{index}", card(event=f"low-{index}", spread=lean("spread", HOME, -2.0, "低")))
        report = self.report()
        self.assertEqual(report["counts"]["settled"], 8)
        self.assertFalse(any("没有超过低把握" in line for line in report["warnings"]))

    def test_cards_without_an_event_id_still_count_as_separate_games(self):
        self.season(game(110, 100), game(101, 100, home=AWAY, away=HOME, game_id=2))
        self.trace("t1", card(spread=lean("spread", HOME, -5.5, "高")))
        payload = {"trace_id": "t2", "started_at": "2026-11-21T20:00:00Z", "analysis_cards": {
            "nba-event-b": {"home": AWAY, "away": HOME, "commence_time": COMMENCE,
                            "spread": lean("spread", AWAY, -5.5, "高")}}}
        (self.traces / "t2.json").write_text(json.dumps(payload), encoding="utf-8")
        report = self.report()
        self.assertEqual((report["counts"]["settled"], report["counts"]["games"]), (2, 2))

    def test_counts_report_games_separately_from_rows(self):
        self.season(game(110, 100))
        self.trace("t1", card(spread=lean("spread", HOME, -5.5, "高"),
                              total=lean("total", "Over", 205.5, "高")))
        counts = self.report()["counts"]
        self.assertEqual((counts["settled"], counts["games"]), (2, 1))

    def test_samples_without_expected_range_are_counted(self):
        self.season(game(110, 100))
        broken = lean("spread", HOME, -5.5, "高")
        broken.pop("expected")
        self.trace("t1", card(spread=broken))
        report = self.report()
        self.assertEqual(report["counts"]["missing_expected"], 1)
        self.assertIsNone(report["markets"]["spread"]["mae"])

    def test_thin_high_confidence_bucket_is_named_in_the_warning(self):
        self.season(game(110, 100))
        for index in range(9):
            self.trace(f"low{index}", card(event=f"low-{index}", spread=lean("spread", HOME, -5.5, "低")))
        self.trace("high", card(event="high-1", spread=lean("spread", HOME, -5.5, "高")))
        report = self.report()
        self.assertTrue(any("高把握还只有 1 条" in line for line in report["warnings"]))

    def test_thin_high_bucket_is_quiet_while_the_whole_sample_is_small(self):
        self.season(game(110, 100))
        self.trace("t1", card(spread=lean("spread", HOME, -5.5, "高")))
        report = self.report()
        self.assertTrue(any("先别据此改提示词" in line for line in report["warnings"]))
        self.assertFalse(any("高把握还只有" in line for line in report["warnings"]))

    def test_route_returns_the_report_without_caching(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.router import api_router

        payload = {"cohort": "chat_traces", "counts": {"traces": 0}, "markets": {}, "warnings": []}
        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        with unittest.mock.patch.object(calibration, "report", lambda: payload):
            with TestClient(app) as client:
                response = client.get("/api/v1/predictions/calibration")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), payload)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_failing_report_is_a_503_that_is_not_cached(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.router import api_router

        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")

        def broken():
            raise OSError("归档目录读不了")

        with unittest.mock.patch.object(calibration, "report", broken):
            with TestClient(app) as client:
                response = client.get("/api/v1/predictions/calibration")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main()
