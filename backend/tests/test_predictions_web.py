import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from unittest import mock

from app.services.spread_pilot import ledger, web
from app.services.spread_pilot.method import VERSION
from app.services.spread_pilot.prediction import prepare, prospective_issues, prospective_record
from app.services.spread_pilot.snapshots import load_snapshot

HOME, AWAY = "Boston Celtics", "New York Knicks"
TIP = datetime(2026, 11, 22, 1, tzinfo=timezone.utc)
DAY = "2026-11-21"
CUTOFF = TIP - timedelta(hours=1)
CAPTURE = CUTOFF - timedelta(minutes=10)
AFTER = TIP + timedelta(hours=4)
BOOK = "fanduel"
EVENT = "nba-event"


def game(game_id=999, day=DAY, home=HOME, away=AWAY, scores=None, status=None):
    row = {"id": game_id, "date": day, "home": home, "away": away}
    if scores:
        row.update(home_score=scores[0], away_score=scores[1])
    if status:
        row["status"] = status
    return row


def history():
    return [game(i + 1, f"2026-11-{i // 2 + 1:02d}", HOME if i % 2 == 0 else AWAY,
                 AWAY if i % 2 == 0 else HOME, (106, 100)) for i in range(30)]


def season(at=CAPTURE, games=None, through=None):
    data = {"provider": "BALLDONTLIE", "season_type": "regular", "season": 2026,
            "fetched_at": at.isoformat(), "capture_completed_at": at.isoformat(),
            "games": history() + [game()] if games is None else games}
    if through is not None:
        data["through"] = through
    return data


def odds(at=CAPTURE, home_handicap=-3.5):
    market = {"key": "spreads", "last_update": (at - timedelta(minutes=1)).isoformat(),
              "outcomes": [{"name": HOME, "price": 1.91, "point": home_handicap},
                           {"name": AWAY, "price": 1.87, "point": -home_handicap}]}
    event = {"id": EVENT, "sport_key": "basketball_nba", "home_team": HOME, "away_team": AWAY,
             "commence_time": TIP.isoformat(), "bookmakers": [{"key": BOOK, "markets": [market]}]}
    return {"sport": "basketball_nba", "provider": "The Odds API", "odds_format": "decimal",
            "fetched_at": at.isoformat(), "capture_completed_at": at.isoformat(), "raw_events": [event]}


class PilotWebTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.odds_root = self.root / "odds"
        self.season_root = self.root / "season"
        self.db = self.root / "app" / "spread-pilot.sqlite3"

    def write(self, root, name, payload, filename):
        path = root / name / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        return load_snapshot(path)

    def save_odds(self, payload=None, name="20261122T0010Z-aaaa"):
        return self.write(self.odds_root, name, payload if payload is not None else odds(), "snapshot.json")

    def save_season(self, payload=None, name="20261122T0005Z-bbbb"):
        return self.write(self.season_root, name, payload if payload is not None else season(), "season.json")

    def prepared(self, now=CUTOFF):
        return prepare(self.save_odds(), self.save_season(), EVENT, BOOK, now)

    def save_pair(self):
        self.save_odds()
        self.save_season()

    def save_plan(self, now=CUTOFF - timedelta(minutes=20)):
        """存一份覆盖当日、带开赛时间的赛程快照，并把清单写进台账。"""
        self.save_season(season(at=CUTOFF - timedelta(minutes=30), through=DAY,
                                games=history() + [game(status=TIP.isoformat())]))
        return web.save_plan(self.db, BOOK, date(2026, 11, 21), lambda: now, season_root=self.season_root)

    def candidates(self, now=CUTOFF):
        return web.candidates(self.db, BOOK, now, odds_root=self.odds_root, season_root=self.season_root)


class IssueTests(PilotWebTests):
    def test_a_clean_window_has_no_blocking_reason(self):
        self.assertEqual(prospective_issues(self.prepared(), CUTOFF), [])

    def test_the_first_reason_still_is_the_cli_error_text(self):
        prepared = self.prepared()
        issues = prospective_issues(prepared, TIP)
        self.assertEqual(issues[0], ("outside_lock_window", "freeze only between 60 and 45 minutes before tipoff"))
        with self.assertRaises(ValueError) as caught:
            prospective_record(prepared, TIP)
        self.assertEqual(str(caught.exception), issues[0][1])

    def test_a_quote_captured_too_early_is_named_not_just_refused(self):
        prepared = prepare(self.save_odds(odds(at=CUTOFF - timedelta(minutes=40))),
                           self.save_season(), EVENT, BOOK, CUTOFF)
        codes = [code for code, _ in prospective_issues(prepared, CUTOFF)]
        self.assertEqual(codes, ["odds_capture_outside_window"])
        self.assertIn("75–60 分钟", web.explain(codes))

    def test_an_unconfirmed_game_is_named(self):
        prepared = prepare(self.save_odds(), self.save_season(season(games=history())), EVENT, BOOK, CUTOFF)
        codes = [code for code, _ in prospective_issues(prepared, CUTOFF)]
        self.assertEqual(codes, ["game_not_confirmed"])


class CandidateTests(PilotWebTests):
    def test_the_plan_preflight_distinguishes_old_schedule_and_missed_deadline(self):
        early = CUTOFF - timedelta(minutes=20)
        self.save_season(season(at=early, through="2026-11-20"), name="old-schedule")
        old = self.candidates(early)
        self.assertEqual(old["season_through"], "2026-11-20")
        self.assertEqual(old["plan_blocked"], "plan_schedule_missing")
        self.save_season(season(at=early + timedelta(minutes=1), through=DAY,
                                games=history() + [game(status=TIP.isoformat())]), name="today-schedule")
        before = self.candidates(early + timedelta(minutes=1))
        self.assertEqual(before["season_through"], DAY)
        self.assertIsNone(before["plan_blocked"])
        self.assertEqual(self.candidates(CUTOFF)["plan_blocked"], "plan_window_closed")

    def test_a_game_in_the_lock_window_is_ready(self):
        self.save_pair()
        self.save_plan()
        payload = self.candidates()
        self.assertEqual(payload["today"], DAY)
        self.assertEqual(payload["reasons"], [])
        self.assertEqual(len(payload["events"]), 1)
        event = payload["events"][0]
        self.assertEqual((event["event_id"], event["home"], event["away"]), (EVENT, HOME, AWAY))
        self.assertEqual(event["phase"], "ready")
        self.assertEqual(event["blocked"], [])
        self.assertEqual(event["cutoff_at"], CUTOFF.isoformat())
        self.assertEqual(event["decision"]["status"], "lean")
        self.assertIsInstance(event["estimate"]["home_margin"], float)
        self.assertTrue(payload["plan_saved"])

    def test_before_the_window_it_says_it_is_too_early(self):
        self.save_odds(odds(at=CUTOFF - timedelta(minutes=50)))
        self.save_season(season(at=CUTOFF - timedelta(minutes=55)))
        event = self.candidates(now=CUTOFF - timedelta(minutes=45))["events"][0]
        self.assertEqual(event["phase"], "waiting")
        self.assertIn("outside_lock_window", event["blocked"])

    def test_after_the_window_it_is_closed(self):
        self.save_pair()
        event = self.candidates(now=TIP)["events"][0]
        self.assertEqual(event["phase"], "closed")
        self.assertIn("outside_lock_window", event["blocked"])

    def test_no_snapshot_at_all_explains_the_next_step(self):
        payload = self.candidates()
        self.assertEqual(payload["events"], [])
        self.assertEqual(payload["reasons"], ["no_saved_odds_snapshot", "no_saved_season_snapshot"])
        self.assertIn("先去比赛页更新盘口", web.explain(payload["reasons"]))

    def test_a_game_from_yesterday_is_not_offered(self):
        self.save_pair()
        payload = self.candidates(now=TIP + timedelta(days=1))
        self.assertEqual(payload["events"], [])
        self.assertEqual(payload["odds_day"], DAY)

    def test_a_stale_odds_snapshot_is_not_silently_used(self):
        self.save_odds(odds(at=TIP))
        event = self.candidates(now=CUTOFF)["events"][0]
        self.assertEqual(event["phase"], "blocked")
        self.assertEqual(event["blocked"], ["sources_stale"])
        self.assertIn("更新盘口", web.explain(event["blocked"]))
        # 窗口已过就别再说「去更新盘口」，直接报已过期。
        self.assertEqual(self.candidates(now=TIP)["events"][0]["phase"], "closed")

    def test_a_ready_game_without_a_saved_plan_is_blocked(self):
        self.save_pair()
        event = self.candidates()["events"][0]
        self.assertEqual(event["blocked"], ["plan_missing"])
        self.assertFalse(self.candidates()["plan_saved"])
        self.assertIn("保存今日清单", web.explain(event["blocked"]))

    def test_a_frozen_game_is_no_longer_offered_for_freezing(self):
        self.save_pair()
        self.save_plan()
        web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        event = self.candidates()["events"][0]
        self.assertEqual(event["phase"], "frozen")
        self.assertEqual(event["blocked"], [])


class WriteTests(PilotWebTests):
    def assert_archive_freeze(self, now, original_odds, original_season):
        row, = self.candidates(now)["events"]
        self.assertEqual(row["phase"], "ready")
        self.assertEqual(row["quote"]["home_handicap"], -3.5)
        record = web.freeze(self.db, BOOK, EVENT, lambda: now, odds_root=self.odds_root, season_root=self.season_root,
                            expected_sources=(original_odds.sha256, original_season.sha256))
        self.assertEqual(record["score_game_id"], 999)
        stored, = ledger.dashboard(self.db, BOOK, VERSION)["records"]
        self.assertEqual(stored["sample_status"], "official")
        self.assertEqual(stored["prediction"]["quote"], row["quote"])

    def test_archive_ignores_late_id_change_without_moving_the_saved_cutoff(self):
        planned_tip = TIP - timedelta(minutes=10)
        original_season = self.save_season(season(at=CUTOFF - timedelta(minutes=35), through=DAY,
                                                  games=history() + [game(status=planned_tip.isoformat())]))
        web.save_plan(self.db, BOOK, date.fromisoformat(DAY), lambda: CUTOFF - timedelta(minutes=30),
                      season_root=self.season_root)
        original_odds = self.save_odds(odds(at=CUTOFF - timedelta(minutes=18)))
        self.save_season(season(at=CUTOFF - timedelta(minutes=6), games=history() + [game(game_id=1000)]),
                         name="late-id")
        self.save_odds(odds(at=CUTOFF - timedelta(minutes=2), home_handicap=-9.5), name="late-odds")
        self.assert_archive_freeze(CUTOFF + timedelta(minutes=1), original_odds, original_season)

    def test_archive_skips_incomplete_or_wrong_season_snapshot(self):
        self.save_plan()
        original_odds = self.save_odds()
        original_season = self.save_season(season(at=CAPTURE), name="confirmed")
        self.save_season(season(at=CUTOFF - timedelta(minutes=2), games=history()), name="missing-game")
        self.save_season({**season(at=CUTOFF - timedelta(minutes=1)), "season_type": "postseason"},
                         name="wrong-season")
        self.save_odds(odds(at=CUTOFF + timedelta(minutes=1), home_handicap=-9.5), name="late-odds")
        self.assert_archive_freeze(CUTOFF + timedelta(minutes=2), original_odds, original_season)

    def test_archive_keeps_a_same_day_quote_after_latest_tipoff_moves_later(self):
        self.save_plan()
        original_odds = self.save_odds()
        original_season = self.save_season(season(at=CAPTURE), name="confirmed")
        latest = odds(at=CUTOFF + timedelta(minutes=2), home_handicap=-9.5)
        latest["raw_events"][0]["commence_time"] = (TIP + timedelta(minutes=5)).isoformat()
        self.save_odds(latest, name="tipoff-edit")
        self.assert_archive_freeze(CUTOFF + timedelta(minutes=3), original_odds, original_season)

    def test_archive_refuses_a_pregame_score_identity_conflict(self):
        self.save_plan()
        self.save_odds()
        self.save_season(season(at=CUTOFF - timedelta(minutes=1), games=history() + [game(game_id=1000)]),
                         name="conflicting-id")
        row, = self.candidates()["events"]
        self.assertEqual(row["phase"], "blocked")
        with self.assertRaises(LookupError):
            web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        self.assertEqual(ledger.dashboard(self.db, BOOK, VERSION)["records"], [])

    def test_archive_refuses_a_known_game_moved_to_another_day(self):
        self.assert_conflicting_schedule_cannot_lock(game(day="2026-11-22"))

    def test_archive_refuses_a_known_game_with_teams_reversed(self):
        self.assert_conflicting_schedule_cannot_lock(game(home=AWAY, away=HOME))

    def assert_conflicting_schedule_cannot_lock(self, revised_game):
        self.save_plan()
        self.save_odds()
        self.assertEqual(self.candidates()["events"][0]["phase"], "ready")
        self.save_season(season(at=CUTOFF - timedelta(minutes=1), games=history() + [revised_game]),
                         name="changed-schedule")
        row, = self.candidates()["events"]
        self.assertEqual(row["phase"], "blocked")
        with self.assertRaises(LookupError):
            web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        self.assertEqual(ledger.dashboard(self.db, BOOK, VERSION)["records"], [])

    def test_an_older_review_cannot_silently_lock_a_different_quote(self):
        original = self.save_odds()
        plan = self.save_plan()
        self.save_odds(odds(at=CUTOFF - timedelta(minutes=4), home_handicap=-8.5), name="new-pregame")
        with self.assertRaisesRegex(LookupError, "candidate_sources_changed"):
            web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root,
                       expected_sources=(original.sha256, plan["source"]["sha256"]))
        self.assertEqual(ledger.dashboard(self.db, BOOK, VERSION)["records"], [])

    def test_refresh_after_cutoff_keeps_the_pregame_quote_and_scores(self):
        original = self.save_odds()
        plan = self.save_plan()
        self.save_odds(odds(at=CUTOFF + timedelta(minutes=1), home_handicap=-9.5), name="late-odds")
        self.save_season(season(at=CUTOFF + timedelta(minutes=2)), name="late-season")
        now = CUTOFF + timedelta(minutes=5)
        row = self.candidates(now)["events"][0]
        self.assertEqual(row["phase"], "ready")
        self.assertEqual(row["quote"]["home_handicap"], -3.5)
        record = web.freeze(self.db, BOOK, EVENT, lambda: now, odds_root=self.odds_root, season_root=self.season_root)
        self.assertEqual(record["sources"]["odds"]["sha256"], original.sha256)
        self.assertEqual(record["sources"]["season"]["sha256"], plan["source"]["sha256"])
        stored = ledger.dashboard(self.db, BOOK, VERSION)["records"]
        self.assertEqual(stored[0]["sample_status"], "official")
        self.assertEqual(stored[0]["prediction"]["quote"], row["quote"])

    def test_freeze_writes_once_and_refuses_a_duplicate(self):
        self.save_pair()
        self.save_plan()
        record = web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF,
                            odds_root=self.odds_root, season_root=self.season_root)
        self.assertEqual(record["cohort"], "prospective")
        self.assertEqual(record["frozen_at"], CUTOFF.isoformat())
        self.assertNotIn("diagnostic", record)
        stored = ledger.dashboard(self.db, BOOK, VERSION)
        self.assertEqual(len(stored["records"]), 1)
        with self.assertRaises(LookupError) as caught:
            web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        self.assertEqual(str(caught.exception), "already_frozen")
        self.assertIn("已经锁定过了", web.explain(["already_frozen"]))

    def test_freeze_without_a_saved_snapshot_says_where_to_go(self):
        with self.assertRaises(LookupError) as caught:
            web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF,
                       odds_root=self.odds_root, season_root=self.season_root)
        self.assertEqual(str(caught.exception), "no_saved_odds_snapshot")

    def test_freeze_without_a_day_plan_is_refused(self):
        self.save_pair()
        with self.assertRaises(LookupError) as caught:
            web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        self.assertEqual(str(caught.exception), "plan_missing")
        self.assertIn("保存今日清单", web.explain(["plan_missing"]))
        self.assertEqual(ledger.dashboard(self.db, BOOK, VERSION)["records"], [])

    def test_saving_a_plan_after_freezing_says_it_cannot_come_back(self):
        self.save_pair()
        ledger.freeze(self.db, prepare(self.save_odds(), self.save_season(), EVENT, BOOK, CUTOFF), lambda: CUTOFF)
        with self.assertRaises(LookupError) as caught:
            self.save_plan()
        self.assertEqual(str(caught.exception), "plan_after_freeze")
        self.assertIn("只作诊断", web.explain(["plan_after_freeze"]))

    def test_an_unplanned_freeze_stays_out_of_the_official_sample(self):
        self.save_pair()
        record = ledger.freeze(self.db, prepare(self.save_odds(), self.save_season(), EVENT, BOOK, CUTOFF),
                               lambda: CUTOFF)
        self.assertEqual(record["sample_status"] if "sample_status" in record else "unplanned", "unplanned")
        payload = ledger.dashboard(self.db, BOOK, VERSION)
        self.assertEqual(payload["summary"]["counts"]["locked"], 0)
        self.assertEqual(payload["diagnostics"], {"unplanned": 1, "time_conflict": 0})
        self.assertIsNone(payload["freeze_coverage"]["rate"])

    def test_settle_before_the_snapshot_covers_the_tipoff_names_the_next_step(self):
        self.save_pair()
        self.save_plan()
        web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        self.save_season(season(at=AFTER), name="20261122T0600Z-cccc")
        with self.assertRaises(LookupError) as caught:
            web.settle(self.db, BOOK, EVENT, TIP, season_root=self.season_root)
        self.assertEqual(str(caught.exception), "score_not_ready")
        self.assertIn("更新盘口", web.explain(["score_not_ready"]))
        self.assertIn("刷新台账", web.explain(["score_not_ready"]))

    def test_readiness_follows_the_saved_score_without_settling(self):
        self.save_pair()
        self.save_plan()
        web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        def records():
            return ledger.dashboard(self.db, BOOK, VERSION)["records"]
        self.assertEqual(web.settlement_readiness(records(), AFTER, season_root=self.season_root)["score_status"],
                         {EVENT: "no_recent_snapshot"})
        self.save_season(season(at=AFTER), name="no-final")
        self.assertEqual(web.settlement_readiness(records(), AFTER, season_root=self.season_root)["score_status"],
                         {EVENT: "awaiting_final"})
        now = AFTER + timedelta(minutes=1)
        self.save_season(season(at=now, games=history() + [game(scores=(108, 102))]), name="has-final")
        self.assertEqual(web.settlement_readiness(records(), now, season_root=self.season_root)["score_status"],
                         {EVENT: "ready"})
        self.assertIsNone(records()[0]["settlement"])

    def test_settle_is_pending_until_the_result_is_in_the_snapshot(self):
        self.save_pair()
        self.save_plan()
        web.freeze(self.db, BOOK, EVENT, lambda: CUTOFF, odds_root=self.odds_root, season_root=self.season_root)
        self.save_season(season(at=AFTER), name="20261122T0600Z-cccc")
        self.assertEqual(web.settle(self.db, BOOK, EVENT, AFTER, season_root=self.season_root)["status"], "pending")

        later = AFTER + timedelta(minutes=10)
        self.save_season(season(at=later, games=history() + [game(scores=(108, 102))]), name="20261122T0700Z-dddd")
        result = web.settle(self.db, BOOK, EVENT, later, season_root=self.season_root)
        self.assertEqual(result["status"], "settled")
        self.assertEqual(result["settlement"]["home_score"], 108)
        self.assertEqual(web.settle(self.db, BOOK, EVENT, later, season_root=self.season_root)["status"],
                         "already_settled")

    def test_settle_without_a_ledger_says_to_freeze_first(self):
        self.save_season()
        with self.assertRaises(LookupError) as caught:
            web.settle(self.db, BOOK, EVENT, AFTER, season_root=self.season_root)
        self.assertEqual(str(caught.exception), "no_ledger")

    def test_plan_needs_a_snapshot_for_today(self):
        self.save_season(season(through="2026-11-20"))
        with self.assertRaises(LookupError) as caught:
            web.save_plan(self.db, BOOK, TIP.date(), lambda: CAPTURE - timedelta(minutes=30), season_root=self.season_root)
        self.assertEqual(str(caught.exception), "plan_not_available")

    def test_plan_is_saved_once(self):
        day = datetime(2026, 11, 21, 15, tzinfo=timezone.utc)
        self.save_season(season(at=day, through=DAY, games=history() + [game(status=TIP.isoformat())]))
        plan = web.save_plan(self.db, BOOK, day.date(), lambda: day, season_root=self.season_root)
        self.assertEqual(plan["game_day"], DAY)
        self.assertEqual(plan["games"][0]["home"], HOME)
        with self.assertRaises(LookupError) as caught:
            web.save_plan(self.db, BOOK, day.date(), lambda: day, season_root=self.season_root)
        self.assertEqual(str(caught.exception), "plan_already_saved")


def make_client(ledger_path=None):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.router import api_router

    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    if ledger_path is not None:
        from app.core.config import Settings, get_settings
        settings = Settings(_env_file=None, spread_pilot_ledger_path=ledger_path, spread_pilot_book=BOOK)
        app.dependency_overrides[get_settings] = lambda: settings
    return TestClient(app)


class DeadlineRouteTests(PilotWebTests):
    def setUp(self):
        super().setUp()
        self.odds_root = self.root / "data" / "odds"
        self.season_root = self.root / "data" / "season"

    def post_across_deadline(self, path, body, before, after, blocker_kind):
        # Wait for the actual transaction attempt before moving the test clock.
        self.db.parent.mkdir(exist_ok=True)
        original_connect = sqlite3.connect
        attempting_write = Event()
        clock = mock.Mock(return_value=before)

        def connect(*args, **kwargs):
            db = original_connect(*args, **kwargs)

            def trace(statement):
                if statement in {"BEGIN IMMEDIATE", "BEGIN EXCLUSIVE"}:
                    attempting_write.set()

            db.set_trace_callback(trace)
            return db

        with closing(original_connect(self.db)) as blocker, make_client(self.db) as client:
            blocker.executescript(ledger._SCHEMA)
            blocker.execute("BEGIN IMMEDIATE" if blocker_kind == "writer" else "BEGIN")
            blocker.execute("SELECT COUNT(*) FROM day_plan").fetchone()
            with (mock.patch.object(web, "PROJECT_ROOT", self.root),
                  mock.patch("app.api.routes.predictions._utc_now", clock),
                  mock.patch.object(sqlite3, "connect", connect),
                  ThreadPoolExecutor(max_workers=1) as worker):
                pending = worker.submit(client.post, "/api/v1/predictions/spread-pilot/" + path, json=body)
                try:
                    self.assertTrue(attempting_write.wait(3), "request did not reach the write lock")
                    clock.return_value = after
                finally:
                    blocker.rollback()
                return pending.result(timeout=5)

    def test_plan_at_deadline_after_waiting_for_lock_leaves_no_plan(self):
        self.save_season(season(at=CAPTURE, through=DAY, games=[game(status=TIP.isoformat())]))
        for kind in ("reader", "writer"):
            with self.subTest(blocker=kind):
                response = self.post_across_deadline("plan", {"day": DAY}, CUTOFF - timedelta(seconds=1), CUTOFF, kind)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn(web.BLOCKED_TEXT["plan_window_closed"], response.json()["detail"])
                self.assertIsNone(ledger.saved_plan(self.db, date.fromisoformat(DAY), BOOK, VERSION))

    def test_freeze_after_deadline_waiting_for_lock_leaves_no_prediction(self):
        self.save_pair()
        self.save_plan()
        closes = CUTOFF + timedelta(minutes=15)
        for kind in ("reader", "writer"):
            with self.subTest(blocker=kind):
                response = self.post_across_deadline(f"games/{EVENT}/freeze", {}, closes,
                                                     closes + timedelta(microseconds=1), kind)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn(web.BLOCKED_TEXT["outside_lock_window"], response.json()["detail"])
                dashboard = ledger.dashboard(self.db, BOOK, VERSION)
                self.assertEqual(dashboard["records"], [])
                self.assertEqual(dashboard["freeze_coverage"], {"planned": 1, "frozen": 0, "rate": 0.0})


class RouteTests(unittest.TestCase):
    def test_candidates_are_served_without_caching(self):
        payload = {"events": [], "reasons": ["no_saved_odds_snapshot"]}
        with mock.patch.object(web, "candidates", lambda *args, **kwargs: payload):
            with make_client() as client:
                response = client.get("/api/v1/predictions/spread-pilot/candidates")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), payload)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_candidates_failure_is_a_503_that_is_not_cached(self):
        def broken(*args, **kwargs):
            raise OSError("归档目录读不了")

        with mock.patch.object(web, "candidates", broken):
            with make_client() as client:
                response = client.get("/api/v1/predictions/spread-pilot/candidates")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_a_refused_freeze_explains_itself_in_chinese(self):
        def refused(*args, **kwargs):
            raise LookupError("outside_lock_window")

        with mock.patch.object(web, "freeze", refused):
            with make_client() as client:
                response = client.post("/api/v1/predictions/spread-pilot/games/nba-event/freeze")
        self.assertEqual(response.status_code, 422)
        self.assertIn("不在锁定窗口", response.json()["detail"])
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_a_broken_ledger_write_is_a_503(self):
        def broken(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        with mock.patch.object(web, "freeze", broken):
            with make_client() as client:
                response = client.post("/api/v1/predictions/spread-pilot/games/nba-event/freeze")
        self.assertEqual(response.status_code, 503)
        self.assertIn("暂时无法写入", response.json()["detail"])

    def test_a_freezed_game_returns_the_record(self):
        record = {"event_id": EVENT, "cohort": "prospective"}
        with mock.patch.object(web, "freeze", lambda *args, **kwargs: record):
            with make_client() as client:
                response = client.post("/api/v1/predictions/spread-pilot/games/nba-event/freeze")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), record)

    def test_a_missing_day_plan_is_refused_in_chinese(self):
        def refused(*args, **kwargs):
            raise LookupError("plan_missing")

        with mock.patch.object(web, "freeze", refused):
            with make_client() as client:
                response = client.post("/api/v1/predictions/spread-pilot/games/nba-event/freeze")
        self.assertEqual(response.status_code, 422)
        self.assertIn("保存今日清单", response.json()["detail"])
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_a_record_missing_fields_is_a_503_not_a_reason_code(self):
        # 旧账本 payload 缺键（KeyError）说明读坏了，不能当成「用户操作被拒」回 422。
        def broken(*args, **kwargs):
            raise KeyError("lock_closes_at")

        with mock.patch.object(web, "freeze", broken):
            with make_client() as client:
                response = client.post("/api/v1/predictions/spread-pilot/games/nba-event/freeze")
        self.assertEqual(response.status_code, 503)
        self.assertIn("暂时无法写入", response.json()["detail"])
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_a_broken_read_is_a_503_that_is_not_cached(self):
        with mock.patch("app.api.routes.predictions.dashboard", side_effect=sqlite3.DatabaseError("file is not a database")):
            with make_client() as client:
                response = client.get("/api/v1/predictions/spread-pilot")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")

    def test_plan_rejects_a_day_that_is_not_a_date(self):
        with make_client() as client:
            response = client.post("/api/v1/predictions/spread-pilot/plan", json={"day": "today"})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
