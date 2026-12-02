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

    def trace(self, name, *cards, started="2026-11-21T20:00:00Z"):
        payload = {"trace_id": name, "started_at": started, "outcome": "ok",
                   "analysis_cards": {row["event_id"]: row for row in cards}}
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

    def test_latest_trace_for_the_same_event_replaces_the_earlier_one(self):
        self.season(game(110, 100))
        self.trace("old", card(spread=lean("spread", HOME, -5.5, "低")), started="2026-11-21T18:00:00Z")
        self.trace("new", card(spread=lean("spread", HOME, -5.5, "高")), started="2026-11-21T20:00:00Z")
        report = self.report()
        self.assertEqual(report["counts"]["settled"], 1)
        self.assertEqual(report["counts"]["duplicates"], 1)
        self.assertEqual(report["markets"]["spread"]["buckets"]["高"]["samples"], 1)
        self.assertEqual(report["markets"]["spread"]["buckets"]["低"]["samples"], 0)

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
