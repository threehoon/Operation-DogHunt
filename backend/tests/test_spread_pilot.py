import copy
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app.integrations.odds import odds_tool
from app.services.spread_pilot import ledger
from app.services.spread_pilot.__main__ import main
from app.services.spread_pilot.backtest import evaluate, render, season_games_from
from app.services.spread_pilot.method import VERSION, assess, estimate
from app.services.spread_pilot.prediction import prepare, prospective_record
from app.services.spread_pilot.settlement import resolve, summarize
from app.services.spread_pilot.snapshots import final_scores, load_snapshot, selected_quote

HOME, AWAY = "Boston Celtics", "New York Knicks"
TIP = datetime(2026, 11, 22, 1, tzinfo=timezone.utc)
DAY = "2026-11-21"
CUTOFF = TIP - timedelta(hours=1)
CAPTURE = CUTOFF - timedelta(minutes=10)
AFTER = TIP + timedelta(hours=4)
BOOK = "fanduel"


def game(game_id=999, day=DAY, home=HOME, away=AWAY, scores=None):
    row = {"id": game_id, "date": day, "home": home, "away": away}
    if scores:
        row.update(home_score=scores[0], away_score=scores[1])
    return row


def history():
    # Season through Nov 15: opposing home games each day with equal margin → league home edge 6.
    rows = [game(i + 1, f"2026-11-{i // 2 + 1:02d}", HOME if i % 2 == 0 else AWAY,
                 AWAY if i % 2 == 0 else HOME, (106, 100)) for i in range(30)]
    return rows


def season(at=CAPTURE, games=None):
    return {"provider": "BALLDONTLIE", "season_type": "regular", "season": 2026,
            "fetched_at": at.isoformat(), "capture_completed_at": at.isoformat(),
            "games": history() + [game()] if games is None else games}


def odds(at=CAPTURE, home_handicap=-3.5, event_id="nba-event", market_at=None):
    market = {"key": "spreads", "last_update": (market_at or at - timedelta(minutes=1)).isoformat(),
              "outcomes": [{"name": HOME, "price": 1.91, "point": home_handicap},
                           {"name": AWAY, "price": 1.87, "point": -home_handicap}]}
    event = {"id": event_id, "sport_key": "basketball_nba", "home_team": HOME, "away_team": AWAY,
             "commence_time": TIP.isoformat(), "bookmakers": [{"key": BOOK, "markets": [market]}]}
    return {"sport": "basketball_nba", "provider": "The Odds API", "odds_format": "decimal",
            "fetched_at": at.isoformat(), "capture_completed_at": at.isoformat(), "raw_events": [event]}


class SpreadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.db = self.root / "db with space.sqlite3"

    def snapshot(self, data, name):
        path = self.root / name
        path.write_text(json.dumps(data), encoding="utf-8")
        return load_snapshot(path)

    def prepared(self, odds_data=None, season_data=None, now=CUTOFF, book=BOOK):
        o = odds_data if odds_data is not None else odds()
        s = season_data if season_data is not None else season()
        return prepare(self.snapshot(o, "odds.json"), self.snapshot(s, "season.json"), o["raw_events"][0]["id"], book, now)

    def score(self, scores, at=AFTER, game_id=999):
        return self.snapshot(season(at, history() + [game(game_id, scores=scores)]), "after.json")

    def lock(self, prepared=None):
        return ledger.freeze(self.db, prepared if prepared is not None else self.prepared(), lambda: CUTOFF)

    def cli(self, *args, now=CUTOFF):
        out, err = io.StringIO(), io.StringIO()
        with patch("app.services.spread_pilot.__main__._now", return_value=now), redirect_stdout(out), redirect_stderr(err):
            code = main(["--ledger", str(self.db), *args])
        return code, json.loads(out.getvalue()) if out.getvalue() else None, err.getvalue()

    def test_independent_estimate_does_not_move_at_a_different_handicap(self):
        home = self.prepared()
        away = self.prepared(odds(home_handicap=-8))
        stand = self.prepared(odds(home_handicap=-7.5))
        self.assertEqual(home["estimate"], away["estimate"])
        self.assertEqual(home["estimate"], stand["estimate"])
        self.assertEqual(home["estimate"]["home_margin"], 6)
        self.assertEqual(home["estimate"]["base_home_margin"], 6)
        self.assertEqual(home["estimate"]["factors"]["injuries"], "not_modeled")
        self.assertEqual(home["decision"]["side"], "home")
        self.assertEqual(away["decision"]["side"], "away")
        self.assertEqual(away["decision"]["edge_home_points"], -2)
        self.assertEqual(stand["decision"]["status"], "pass")
        self.assertNotIn("side", stand["decision"])
        self.assertEqual(assess({"home_margin": 8}, {"market_home_margin": 6}, [])["side"], "home")

    def test_recent_factor_has_direction_and_respects_the_cap(self):
        past = history()
        for row in past[-5:]:
            row["home_score"], row["away_score"] = (146, 100) if row["home"] == HOME else (100, 146)
        forecast, issue = estimate(past, DAY, HOME, AWAY)
        self.assertIsNone(issue)
        factors = forecast["factors"]
        self.assertEqual(factors["home_recent_game_ids"], [26, 27, 28, 29, 30])
        self.assertGreater(factors["home_recent_residual"], factors["away_recent_residual"])
        self.assertEqual(factors["recent_adjustment"], 2)
        self.assertEqual(estimate(past, DAY, AWAY, HOME)[0]["factors"]["recent_adjustment"], -2)
        self.assertAlmostEqual(forecast["home_margin"] - forecast["base_home_margin"], 2)

    def test_snapshot_gates_prevent_later_data_and_same_day_scores(self):
        normal = self.prepared(season_data=season())
        rows = history() + [game(32, DAY, scores=(210, 50), away="Brooklyn Nets"), game(33, "2026-11-22", scores=(35, 200))]
        self.assertEqual(self.prepared(season_data=season(games=rows))["estimate"], normal["estimate"])
        self.assertEqual(self.prepared(season_data=season(CUTOFF + timedelta(seconds=1)))["decision"]["reasons"],
                         ["season_snapshot_after_analysis_cutoff"])
        early = self.prepared(season_data=season(datetime(2026, 11, 15, 15, tzinfo=timezone.utc)))
        self.assertEqual(early["decision"]["reasons"], ["too_few_league_games"])
        self.assertEqual(estimate(history(), DAY, HOME, "Orlando Magic")[1], "too_few_team_games")
        with self.assertRaisesRegex(ValueError, "already marks"):
            self.prepared(season_data=season(games=history() + [game(scores=(110, 100))]))
        with self.assertRaisesRegex(ValueError, "not observed"):
            self.prepared(odds(CUTOFF + timedelta(seconds=1)))
        with self.assertRaisesRegex(ValueError, "not observed"):
            self.prepared(now=CAPTURE - timedelta(seconds=1))

    def test_quote_parser_rejects_invalid_or_other_book_without_fallback(self):
        def quote(data, book=BOOK):
            snap = self.snapshot(data, "odds.json")
            return selected_quote(snap, snap.data["raw_events"][0], book)

        self.assertEqual(self.prepared(book="other")["decision"]["reasons"], ["book_missing_or_ambiguous"])
        self.assertEqual(quote(odds(market_at=CAPTURE + timedelta(seconds=1)))[1], "spread_update_not_fresh_at_capture")
        self.assertEqual(quote(odds(market_at=CAPTURE - timedelta(minutes=16)))[1], "spread_update_not_fresh_at_capture")
        data = odds()
        markets = data["raw_events"][0]["bookmakers"][0]["markets"]
        market = markets[0]
        for field, value, issue in [
            ("last_update", "not-a-time", "spread_update_time_missing_or_invalid"),
            ("outcomes", [market["outcomes"][0]], "spread_not_two_sided"),
            ("outcomes", [market["outcomes"][0], {**market["outcomes"][1], "point": 4}], "spread_not_complementary"),
            ("outcomes", [market["outcomes"][0], {**market["outcomes"][1], "price": True}], "spread_invalid_line_or_decimal_price"),
            ("outcomes", [market["outcomes"][0], {**market["outcomes"][1], "price": float("nan")}], "spread_invalid_line_or_decimal_price"),
        ]:
            candidate = copy.deepcopy(data)
            candidate["raw_events"][0]["bookmakers"][0]["markets"][0][field] = value
            with self.subTest(field=field, issue=issue):
                self.assertEqual(quote(candidate), (None, issue))
        markets.clear()
        self.assertEqual(quote(data)[1], "spread_missing_or_ambiguous")

    def test_windows_and_historical_preview_never_write_formal_sample(self):
        stale = self.prepared(odds(CUTOFF - timedelta(minutes=15, seconds=1)), now=AFTER)
        self.assertEqual(stale["decision"]["reasons"], ["odds_outside_capture_window"])
        self.assertIsNone(stale["quote"])
        self.assertEqual(stale["diagnostic"]["comparison"]["side"], "home")
        with self.assertRaisesRegex(ValueError, "odds capture"):
            self.lock(stale)
        with self.assertRaisesRegex(ValueError, "between 60 and 45"):
            ledger.freeze(self.db, self.prepared(now=AFTER), lambda: AFTER)
        self.assertFalse(self.db.exists())
        with self.assertRaisesRegex(ValueError, "re-read sources"):
            prospective_record(self.prepared(now=CAPTURE), CUTOFF)
        for observed in (CUTOFF - timedelta(minutes=15), CUTOFF):
            for now in (CUTOFF, CUTOFF + timedelta(minutes=15)):
                self.assertEqual(prospective_record(self.prepared(odds(observed)), now)["cohort"], "prospective")
        timestamps = iter([CUTOFF, CUTOFF + timedelta(minutes=16)])
        with self.assertRaisesRegex(ValueError, "between 60 and 45"):
            ledger.freeze(self.db, self.prepared(), lambda: next(timestamps))
        self.assertEqual(ledger.report(self.db, BOOK, VERSION)["counts"]["locked"], 0)

    def test_duplicate_id_and_duplicate_match_cannot_overwrite(self):
        locked = self.lock()
        for alternate in (odds(home_handicap=-8), odds(home_handicap=-8, event_id="renamed")):
            with self.assertRaisesRegex(ValueError, "already frozen"):
                self.lock(self.prepared(alternate))
        self.assertEqual(ledger.show(self.db, BOOK, VERSION, "nba-event"), {"prediction": locked, "settlement": None})
        self.assertEqual(ledger.report(self.db, "other", VERSION)["counts"]["locked"], 0)
        self.assertEqual(ledger.report(self.db, BOOK, "v-other")["counts"]["locked"], 0)
        with self.assertRaisesRegex(ValueError, "no frozen prediction"):
            ledger.show(self.db, BOOK, VERSION, "renamed")

    def test_settlement_pending_win_push_loss_pass_and_idempotency(self):
        locked = self.lock()
        result = ledger.settle(self.db, BOOK, VERSION, "nba-event", self.score(None), lambda: AFTER)
        self.assertEqual(result["status"], "pending")
        result = ledger.settle(self.db, BOOK, VERSION, "nba-event", self.score((108, 100)), lambda: AFTER)
        self.assertEqual(result["settlement"]["simulated_units"], 0.91)
        repeat = ledger.settle(self.db, BOOK, VERSION, "nba-event", self.score((101, 100)), lambda: AFTER)
        self.assertEqual(repeat, {**result, "status": "already_settled"})
        self.assertEqual(ledger.show(self.db, BOOK, VERSION, "nba-event")["prediction"], locked)
        for line, scores, outcome, units in [
            (-4, (104, 100), "push", 0.0), (-3.5, (101, 100), "loss", -1.0),
            (-8, (104, 100), "win", 0.87), (-7.5, (110, 100), "no_action", None),
        ]:
            record = prospective_record(self.prepared(odds(home_handicap=line)), CUTOFF)
            actual = resolve(record, self.score(scores), AFTER)
            self.assertEqual((actual["result"], actual["simulated_units"]), (outcome, units))
        with self.assertRaisesRegex(ValueError, "game ID differs"):
            resolve(locked, self.score((110, 100), game_id=2000), AFTER)
        for at in (TIP, AFTER + timedelta(seconds=1)):
            with self.assertRaisesRegex(ValueError, "after tipoff"):
                resolve(locked, self.score((110, 100), at), AFTER)
        self.assertIsNone(resolve(locked, self.snapshot(season(AFTER, history()), "no-match.json"), AFTER))
        for scores in ((0, 20), (True, 100), (100, 100), (301, 66)):
            self.assertIsNone(final_scores(game(scores=scores)))

    def test_paired_error_includes_passes_but_not_insufficient_data(self):
        def row(handicap, scores):
            r = prospective_record(self.prepared(odds(home_handicap=handicap)), CUTOFF)
            return r, resolve(r, self.score(scores), AFTER)

        no_book = self.prepared(book="absent")
        missing = resolve(no_book, self.score((200, 60)), AFTER)
        self.assertEqual(missing["result"], "no_action")
        self.assertIsNone(missing["market_result"])
        series = [row(-3.5, (110, 100)), row(-7.5, (105, 100)), row(-4, (104, 100)),
                  (no_book, missing), (self.prepared(), None)]
        report = summarize(series, BOOK, VERSION)
        self.assertEqual(report["counts"], {"locked": 5, "settled": 4, "pending": 1, "insufficient_data": 1,
                                            "pass": 1, "lean": 3})
        self.assertEqual(report["paired_mae"], {"games": 3, "method": 2.3333, "unadjusted": 2.3333, "market": 3.0})
        self.assertEqual(report["direction"]["win_rate_excluding_pushes"], 1)
        self.assertEqual(report["direction"]["lean_coverage_of_locked"], 0.6)
        self.assertEqual(report["simulation"]["return_on_staked_units"], 0.455)
        empty = ledger.report(self.db, BOOK, VERSION)
        self.assertIsNone(empty["paired_mae"]["method"])
        self.assertIsNone(empty["simulation"]["net_units"])
        self.assertFalse(self.db.exists())

    def test_season_capture_completion_is_used_instead_of_request_time(self):
        late = {**season(), "capture_completed_at": (CUTOFF + timedelta(seconds=1)).isoformat()}
        self.assertEqual(self.prepared(season_data=late)["decision"]["reasons"], ["season_snapshot_after_analysis_cutoff"])
        legacy = season()
        del legacy["capture_completed_at"]
        preview = self.prepared(season_data=legacy)
        self.assertIsNotNone(preview["estimate"])
        self.assertEqual(preview["decision"]["reasons"], ["season_capture_completion_unknown"])
        self.assertEqual(preview["diagnostic"]["comparison"]["status"], "lean")
        with self.assertRaisesRegex(ValueError, "verified season capture"):
            self.lock(self.prepared(season_data=legacy))
        with self.assertRaisesRegex(ValueError, "completion precedes"):
            self.prepared(season_data={**season(), "capture_completed_at": (CAPTURE - timedelta(seconds=1)).isoformat()})

    def test_odds_producer_preserves_subsecond_cutoff_and_rejects_legacy(self):
        late = CUTOFF + timedelta(microseconds=500000)
        events, rows = odds_tool.normalize(odds(late)["raw_events"], late)
        with patch.object(odds_tool, "ROOT", self.root):
            directory = odds_tool.save_snapshot(events, rows, {}, CAPTURE, late)
        snapshot = load_snapshot(directory / "snapshot.json")
        self.assertEqual(snapshot.data["fetched_at"], odds_tool.iso(CUTOFF))
        self.assertEqual(snapshot.observed, late)
        scores = self.snapshot(season(), "season.json")
        with self.assertRaisesRegex(ValueError, "not observed"):
            prepare(snapshot, scores, "nba-event", BOOK, CUTOFF + timedelta(minutes=2))
        legacy = odds()
        del legacy["capture_completed_at"]
        preview = self.prepared(odds_data=legacy)
        self.assertEqual(preview["decision"]["reasons"], ["odds_capture_completion_unknown"])
        self.assertEqual(preview["diagnostic"]["comparison"]["status"], "lean")
        with self.assertRaisesRegex(ValueError, "verified odds capture"):
            self.lock(preview)
        self.assertFalse(self.db.exists())

    def test_official_lock_requires_confirmed_regular_season_game(self):
        preview = self.prepared(season_data=season(games=history()))
        self.assertIsNone(preview["score_game_id"])
        self.assertIsNotNone(preview["estimate"])
        self.assertEqual(preview["decision"]["reasons"], ["regular_season_game_unconfirmed"])
        self.assertEqual(preview["diagnostic"]["comparison"]["status"], "lean")
        with self.assertRaisesRegex(ValueError, "regular-season game confirmed"):
            self.lock(preview)
        self.assertFalse(self.db.exists())
        incomplete = self.lock(self.prepared(book="absent"))
        self.assertEqual(incomplete["score_game_id"], 999)
        self.assertEqual(incomplete["decision"]["status"], "insufficient_data")

    def test_eastern_match_date_accounts_for_daylight_saving(self):
        tip = datetime(2027, 4, 22, 4, 30, tzinfo=timezone.utc)
        cutoff = tip - timedelta(hours=1)
        captured = cutoff - timedelta(minutes=10)
        data = odds(captured)
        data["raw_events"][0]["commence_time"] = tip.isoformat()
        target = game(day="2027-04-22")
        past = history() + [target]
        preview = self.prepared(data, season(captured, past), now=cutoff)
        self.assertEqual(preview["game_day"], "2027-04-22")
        self.assertEqual(preview["score_game_id"], 999)
        self.assertEqual(preview["estimate"]["factors"]["excludes_games_on_or_after"], "2027-04-21")
        record = prospective_record(preview, cutoff)
        postgame = tip + timedelta(hours=4)
        scores = self.snapshot(season(postgame, past[:-1] + [{**target, "home_score": 110, "away_score": 100}]),
                               "after.json")
        self.assertEqual(resolve(record, scores, postgame)["score_game_id"], 999)

    def test_cli_round_trip_reads_writes_and_distinguishes_missing_inputs(self):
        self.snapshot(odds(), "odds.json")
        self.snapshot(season(), "season.json")
        source = ["--odds", str(self.root / "odds.json")]
        flags = ["--event", "nba-event", "--book", BOOK]
        scores = ["--season", str(self.root / "season.json")]
        code, events, err = self.cli("events", *source)
        self.assertEqual((code, err, events["events"][0]["event_id"]), (0, "", "nba-event"))
        self.assertEqual(events["source"]["sha256"], hashlib.sha256((self.root / "odds.json").read_bytes()).hexdigest())
        code, preview, _ = self.cli("preview", *flags, *source)
        self.assertEqual((code, preview["cohort"], preview["decision"]["reasons"]),
                         (0, "preview_not_enrolled", ["no_season_snapshot"]))
        self.assertFalse(self.db.exists())
        self.assertEqual(self.cli("freeze", *flags, *source, *scores, now=AFTER)[0], 2)
        self.plan_source()
        self.assertEqual(self.cli("plan", *self.plan_flags(), "--season", str(self.root / "plan-source.json"), now=CAPTURE)[0], 0)
        self.assertEqual(self.cli("freeze", *flags, *source, *scores)[0], 0)
        self.assertEqual(self.cli("show", *flags)[1]["prediction"]["decision"]["side"], "home")
        self.score((105, 100))
        self.assertEqual(self.cli("settle", *flags, "--season", str(self.root / "after.json"), now=AFTER)[1]["status"], "settled")
        self.assertEqual(self.cli("report", "--book", BOOK)[1]["direction"]["wins"], 1)

    def test_ambiguous_match_and_bad_sources_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "ambiguous score-provider"):
            self.prepared(season_data=season(games=history() + [game(), game(998)]))
        with self.assertRaisesRegex(ValueError, "duplicate season game"):
            self.prepared(season_data=season(games=history() + [game(), game()]))
        with self.assertRaisesRegex(ValueError, "matching NBA regular-season"):
            self.prepared(season_data={**season(), "season_type": "postseason"})
        with self.assertRaisesRegex(ValueError, "expected odds_format=decimal"):
            self.prepared(odds_data={**odds(), "odds_format": "american"})

    def plan_source(self, games=None, at=CAPTURE):
        games = [{**game(), "status": TIP.isoformat()}] if games is None else games
        return self.snapshot({**season(at, history() + games), "through": DAY}, "plan-source.json")

    def plan_flags(self):
        return ["--day", DAY, "--book", BOOK]

    def test_plan_cli_pins_all_games_and_reports_misses_without_odds(self):
        second_tip = TIP + timedelta(hours=2)
        second = {**game(998, home="Atlanta Hawks"), "status": second_tip.isoformat()}
        primary = {**game(), "status": TIP.isoformat()}
        source = self.plan_source([second, primary])
        flags = self.plan_flags()
        plan_args = ["plan", *flags, "--season", str(self.root / "plan-source.json")]
        code, planned, err = self.cli(*plan_args, now=CAPTURE)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(planned["source"]["sha256"], source.sha256)
        self.assertEqual([g["score_game_id"] for g in planned["games"]], [999, 998])
        self.plan_source([primary])
        self.assertIn("already saved", self.cli(*plan_args, now=CAPTURE)[2])
        pending = self.cli("reconcile", *flags, now=TIP - timedelta(minutes=45))[1]
        self.assertEqual(pending["counts"]["awaiting_freeze"], 2)
        self.lock()
        self.assertEqual(self.cli("reconcile", *flags, now=CUTOFF)[1]["games"][0]["status"],
                         "frozen_pending_settlement")
        ledger.settle(self.db, BOOK, VERSION, "nba-event", self.score((105, 100)), lambda: AFTER)
        result = self.cli("reconcile", *flags, now=AFTER)[1]
        self.assertEqual(result["counts"], {"planned": 2, "frozen": 1, "settled": 1,
                                            "awaiting_freeze": 0, "missed_freeze": 1, "frozen_time_conflict": 0,
                                            "unplanned_frozen": 0})
        self.assertEqual(result["freeze_coverage_of_planned"], 0.5)
        self.assertEqual(result["games"][0]["status"], "settled")
        self.assertEqual(result["games"][1]["odds_evidence"]["status"], "no_odds_evidence_supplied_for_game")
        self.assertEqual(ledger.report(self.db, BOOK, VERSION)["counts"]["locked"], 1)

    def test_reconciliation_checks_only_supplied_odds_and_preserves_reason_codes(self):
        self.plan_source()
        flags = self.plan_flags()
        self.assertEqual(self.cli("plan", *flags, "--season", str(self.root / "plan-source.json"), now=CAPTURE)[0], 0)
        stale = odds(market_at=CAPTURE - timedelta(minutes=16))
        moved = odds()
        moved["raw_events"][0]["commence_time"] = (TIP + timedelta(minutes=10)).isoformat()
        ambiguous = odds()
        ambiguous["raw_events"].append(copy.deepcopy(ambiguous["raw_events"][0]))
        no_book = odds()
        no_book["raw_events"][0]["bookmakers"] = []
        legacy = odds()
        del legacy["capture_completed_at"]
        cases = {
            "early": (odds(CAPTURE - timedelta(hours=2)), "odds_outside_capture_window"),
            "missing": ({**odds(), "raw_events": []}, "event_missing_from_snapshot"),
            "stale": (stale, "spread_update_not_fresh_at_capture"),
            "moved": (moved, "usable_quote"),
            "ambiguous": (ambiguous, "odds_event_ambiguous"),
            "book": (no_book, "book_missing_or_ambiguous"),
            "legacy": (legacy, "odds_capture_completion_unknown"),
            "usable": (odds(CUTOFF), "usable_quote"),
        }
        args = []
        for name, (data, _) in cases.items():
            self.snapshot(data, name + ".json")
            args += ["--odds", str(self.root / (name + ".json"))]
        code, result, err = self.cli("reconcile", *flags, *args, now=AFTER)
        self.assertEqual((code, err), (0, ""))
        evidence = result["games"][0]["odds_evidence"]
        self.assertEqual(evidence["status"], "usable_quote_found")
        statuses = {Path(row["source"]["snapshot"]).stem: row["status"] for row in evidence["snapshots"]}
        self.assertEqual(statuses, {name: status for name, (_, status) in cases.items()})
        moved_evidence = next(row for row in evidence["snapshots"] if row["tipoff_differs_from_plan"])
        self.assertEqual(moved_evidence["odds_starts_at"], moved["raw_events"][0]["commence_time"])
        self.assertEqual(moved_evidence["cutoff_at"], CUTOFF.isoformat())
        stale_only = self.cli("reconcile", *flags, "--odds", str(self.root / "stale.json"), now=AFTER)[1]
        self.assertEqual(stale_only["games"][0]["odds_evidence"]["status"], "no_usable_quote_in_supplied_snapshots")
        self.assertFalse(stale_only["games"][0]["odds_evidence"]["usable_quote_found"])
        self.assertIn("observed after now", self.cli("reconcile", *flags, *args, now=CAPTURE)[2])

    def test_plan_rejects_backfill_unverified_or_incomplete_schedule_and_rechecks_clock(self):
        source = self.plan_source()
        flags = self.plan_flags()
        cli_args = ["plan", *flags, "--season", str(self.root / "plan-source.json")]
        self.assertIn("before the first freeze window", self.cli(*cli_args, now=CUTOFF)[2])
        self.assertIn("current Eastern game day", self.cli(*cli_args, now=AFTER + timedelta(days=1))[2])
        self.assertFalse(self.db.exists())
        with self.assertRaisesRegex(ValueError, "before the first freeze window"):
            clock = iter([CAPTURE, CUTOFF])
            ledger.plan_day(self.db, source, datetime.fromisoformat(DAY).date(), BOOK, VERSION, lambda: next(clock))
        self.assertIn("no saved plan", self.cli("reconcile", *flags)[2])
        for data, message in [
            ({k: v for k, v in source.data.items() if k != "capture_completed_at"}, "verified season snapshot"),
            ({**source.data, "through": "2026-11-20"}, "verified season snapshot"),
            ({**source.data, "games": [game()]}, "no confirmed tipoff"),
            ({**source.data, "games": [game(scores=(110, 100))]}, "final game"),
            ({**source.data, "games": [{**game(), "status": (TIP + timedelta(days=1)).isoformat()}]}, "tipoff date differs"),
            ({**source.data, "games": [{**game(i), "status": TIP.isoformat()} for i in (999, 998)]}, "ambiguous schedule"),
        ]:
            with self.subTest(message=message):
                self.snapshot(data, "plan-source.json")
                self.assertIn(message, self.cli(*cli_args, now=CAPTURE)[2])

    def test_legacy_ledger_and_unplanned_frozen_records(self):
        planned_game = {**game(998), "status": TIP.isoformat()}
        self.plan_source([planned_game])
        flags = self.plan_flags()
        self.assertIn("no saved plan", self.cli("reconcile", *flags)[2])
        self.assertFalse(self.db.exists())
        with sqlite3.connect(self.db) as db:
            db.executescript(ledger._SCHEMA.split("CREATE TABLE IF NOT EXISTS day_plan")[0])
        self.assertIn("no saved plan", self.cli("reconcile", *flags)[2])
        self.assertEqual(ledger.report(self.db, BOOK, VERSION)["counts"]["locked"], 0)
        self.assertEqual(self.cli("plan", *flags, "--season", str(self.root / "plan-source.json"), now=CAPTURE)[0], 0)
        self.lock()
        result = self.cli("reconcile", *flags, now=AFTER)[1]
        self.assertEqual(result["counts"]["unplanned_frozen"], 1)
        self.assertEqual(result["unplanned_frozen"][0]["score_game_id"], 999)
        self.assertEqual(result["counts"]["missed_freeze"], 1)
        self.assertEqual(result["freeze_coverage_of_planned"], 0)
        ledger.settle(self.db, BOOK, VERSION, "nba-event", self.score((105, 100)), lambda: AFTER)
        report = ledger.report(self.db, BOOK, VERSION)
        self.assertEqual(report["counts"]["locked"], 0)
        self.assertEqual(report["paired_mae"]["games"], 0)
        self.assertIsNone(report["direction"]["win_rate_excluding_pushes"])
        self.assertIsNotNone(ledger.show(self.db, BOOK, VERSION, "nba-event")["settlement"])
        self.assertIn("no saved plan", self.cli("reconcile", *flags, "--version", "another-version")[2])

    def test_cli_anchors_capture_and_freeze_to_the_earlier_tipoff(self):
        for minutes in (10, -10):
            with self.subTest(minutes=minutes):
                self.db = self.root / f"offset-{minutes}.sqlite3"
                odds_tip = TIP + timedelta(minutes=minutes)
                cutoff = min(odds_tip, TIP) - timedelta(hours=1)
                capture = cutoff - timedelta(minutes=10)
                self.plan_source(at=capture)
                source = ["--season", str(self.root / "plan-source.json")]
                self.assertEqual(self.cli("plan", *self.plan_flags(), *source, now=capture)[0], 0)
                data = odds(capture)
                data["raw_events"][0]["commence_time"] = odds_tip.isoformat()
                self.snapshot(data, "odds.json")
                args = ["--event", "nba-event", "--book", BOOK, "--odds", str(self.root / "odds.json")]
                code, preview, err = self.cli("preview", *args, *source, now=cutoff)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(preview["cutoff_at"], cutoff.isoformat())
                code, record, err = self.cli("freeze", *args, *source, now=cutoff)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(record["starts_at"], odds_tip.isoformat())
                self.assertEqual(record["planned_starts_at"], TIP.isoformat())
                self.assertEqual(record["estimate"]["home_margin"], 6)
                result = self.cli("reconcile", *self.plan_flags(), now=AFTER)[1]
                self.assertEqual(result["freeze_coverage_of_planned"], 1)

    def test_late_unanchored_freeze_rejected_and_old_conflict_excluded(self):
        prepared = self.prepared()  # A freeze process read its inputs before the plan existed.
        scheduled_tip = TIP - timedelta(hours=2)
        plan_at = scheduled_tip - timedelta(minutes=90)
        self.plan_source([{**game(), "status": scheduled_tip.isoformat()}], at=plan_at)
        flags = self.plan_flags()
        self.assertEqual(self.cli("plan", *flags, "--season", str(self.root / "plan-source.json"), now=plan_at)[0], 0)
        with self.assertRaisesRegex(ValueError, "cutoff differs from the saved day plan"):
            self.lock(prepared)
        self.assertEqual(ledger.report(self.db, BOOK, VERSION)["counts"]["locked"], 0)
        args = ["--event", "nba-event", "--book", BOOK, "--odds", str(self.root / "odds.json"),
                "--season", str(self.root / "plan-source.json")]
        self.assertIn("not observed by the analysis cutoff", self.cli("freeze", *args)[2])

        old_record = prospective_record(prepared, CUTOFF)
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO prediction VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (BOOK, VERSION, "nba-event", DAY, HOME, AWAY, 999, json.dumps(old_record)))
        verdict = self.cli("reconcile", *flags, now=AFTER)[1]
        self.assertEqual(verdict["games"][0]["status"], "frozen_time_conflict")
        self.assertEqual(verdict["counts"]["frozen_time_conflict"], 1)
        self.assertEqual(verdict["freeze_coverage_of_planned"], 0)
        self.assertEqual(ledger.show(self.db, BOOK, VERSION, "nba-event")["prediction"], old_record)
        self.assertEqual(ledger.report(self.db, BOOK, VERSION)["counts"]["locked"], 0)

    def test_freeze_rejects_plan_saved_at_or_after_effective_cutoff(self):
        self.snapshot(odds(), "odds.json")
        self.snapshot(season(), "season.json")
        args = ["--event", "nba-event", "--book", BOOK, "--odds", str(self.root / "odds.json"),
                "--season", str(self.root / "season.json")]
        for delay in (0, 5):
            with self.subTest(delay=delay):
                self.db = self.root / f"late-plan-{delay}.sqlite3"
                plan_at = CUTOFF + timedelta(minutes=delay)
                schedule = [{**game(), "status": (TIP + timedelta(minutes=30)).isoformat()}]
                self.plan_source(schedule, at=plan_at)
                self.assertEqual(self.cli("plan", *self.plan_flags(), "--season", str(self.root / "plan-source.json"), now=plan_at)[0], 0)
                code, _, error = self.cli("freeze", *args, now=CUTOFF + timedelta(minutes=6))
                self.assertEqual(code, 2)
                self.assertIn("saved before the effective freeze window", error)
                self.assertEqual(ledger.dashboard(self.db, BOOK, VERSION)["records"], [])

    def test_legacy_freeze_with_late_plan_remains_diagnostic(self):
        prepared = self.prepared()
        scheduled_tip = TIP + timedelta(minutes=30)
        plan_at = CUTOFF + timedelta(minutes=5)
        source = self.plan_source([{**game(), "status": scheduled_tip.isoformat()}], at=plan_at)
        ledger.plan_day(self.db, source, datetime.fromisoformat(DAY).date(), BOOK, VERSION, lambda: plan_at)
        old_record = prospective_record(prepared, CUTOFF + timedelta(minutes=6))
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO prediction VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (BOOK, VERSION, "nba-event", DAY, HOME, AWAY, 999, json.dumps(old_record)))
        ledger.settle(self.db, BOOK, VERSION, "nba-event", self.score((105, 100)), lambda: AFTER)
        before = self.db.read_bytes()
        dashboard = ledger.dashboard(self.db, BOOK, VERSION)
        self.assertEqual(dashboard["records"][0]["sample_status"], "time_conflict")
        self.assertEqual(dashboard["records"][0]["settlement"]["simulated_units"], 0.91)
        self.assertEqual(dashboard["freeze_coverage"], {"planned": 1, "frozen": 0, "rate": 0})
        self.assertEqual(ledger.report(self.db, BOOK, VERSION)["counts"]["locked"], 0)
        code, reconciled, error = self.cli("reconcile", *self.plan_flags(), now=AFTER)
        self.assertEqual((code, error), (0, ""))
        assert reconciled is not None
        self.assertEqual(reconciled["games"][0]["status"], "frozen_time_conflict")
        self.assertEqual(self.db.read_bytes(), before)

    def test_read_only_web_view_matches_report_and_preserves_locked_quote(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.router import api_router
        from app.core.config import Settings, get_settings

        app = FastAPI()
        app.include_router(api_router, prefix="/api/v1")
        settings = Settings(_env_file=None, spread_pilot_ledger_path=self.db, spread_pilot_book=BOOK)  # type: ignore[call-arg]
        app.dependency_overrides[get_settings] = lambda: settings
        url = "/api/v1/predictions/spread-pilot"
        with TestClient(app) as client:
            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["freeze_coverage"], {"planned": 0, "frozen": 0, "rate": None})
            self.assertFalse(self.db.exists())
            self.plan_source([{**game(), "status": TIP.isoformat()},
                              {**game(998, home="Atlanta Hawks"), "status": (TIP + timedelta(hours=2)).isoformat()}])
            self.assertEqual(self.cli("plan", *self.plan_flags(), "--season", str(self.root / "plan-source.json"), now=CAPTURE)[0], 0)
            self.lock()
            self.snapshot(odds(home_handicap=-12), "odds.json")
            ledger.settle(self.db, BOOK, VERSION, "nba-event", self.score((105, 100)), lambda: AFTER)
            before = self.db.read_bytes()

            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["freeze_coverage"], {"planned": 2, "frozen": 1, "rate": 0.5})
            self.assertEqual(payload["summary"], ledger.report(self.db, BOOK, VERSION))
            self.assertEqual(payload["summary"]["direction"]["lean_coverage_of_locked"], 1)
            record, = payload["records"]
            self.assertEqual(record["sample_status"], "official")
            self.assertEqual(record["prediction"]["quote"]["home_handicap"], -3.5)
            self.assertEqual(record["settlement"]["simulated_units"], 0.91)
            self.assertEqual([row["status"] for row in payload["days"][0]["games"]], ["settled", "missed_freeze"])
            self.assertEqual(client.get(url).json(), payload)
            self.assertEqual(client.post(url, json={}).status_code, 405)
            self.assertEqual(self.db.read_bytes(), before)

    def test_deadline_crossed_during_insert_rolls_back(self):
        source = self.plan_source()
        day = date.fromisoformat(DAY)
        times = iter([CAPTURE, CAPTURE, CUTOFF])
        with self.assertRaisesRegex(ValueError, "before the first freeze window"):
            ledger.plan_day(self.db, source, day, BOOK, VERSION, lambda: next(times))
        self.assertIsNone(ledger.saved_plan(self.db, day, BOOK, VERSION))

        ledger.plan_day(self.db, source, day, BOOK, VERSION, lambda: CAPTURE)
        closes = TIP - timedelta(minutes=45)
        times = iter([closes, closes, closes + timedelta(microseconds=1)])
        with self.assertRaisesRegex(ValueError, "freeze only between"):
            ledger.freeze(self.db, self.prepared(), lambda: next(times))
        self.assertEqual(ledger.dashboard(self.db, BOOK, VERSION)["records"], [])

    def test_reconciliation_uses_the_clock_before_reading_concurrent_freeze(self):
        source = self.plan_source()
        day = datetime.fromisoformat(DAY).date()
        ledger.plan_day(self.db, source, day, BOOK, VERSION, lambda: CAPTURE)
        prepared = self.prepared()
        last_valid = TIP - timedelta(minutes=45)
        now = last_valid
        connect = ledger._connect

        @contextmanager
        def write_after_read(*args, **kwargs):
            nonlocal now
            with connect(*args, **kwargs) as db:
                yield db
            if not kwargs.get("transaction"):
                ledger.freeze(self.db, prepared, lambda: last_valid)
                now += timedelta(microseconds=1)

        with patch.object(ledger, "_connect", write_after_read):
            result = ledger.reconcile_day(self.db, day, BOOK, VERSION, [], lambda: now)
        self.assertEqual(result["checked_at"], last_valid.isoformat())
        self.assertEqual(result["games"][0]["status"], "awaiting_freeze")
        fresh = ledger.reconcile_day(self.db, day, BOOK, VERSION, [], lambda: now)
        self.assertEqual(fresh["games"][0]["status"], "frozen_pending_settlement")


class TestBacktest(unittest.TestCase):
    def season_rows(self):
        return history() + [game(999, "2026-11-20", scores=(110, 100))]

    def quote(self, margin=2.0, home=HOME, away=AWAY):
        return {"home": home, "away": away, "day": date(2026, 11, 20), "market_home_margin": margin}

    def test_evaluate_reports_model_naive_and_skips(self):
        report = evaluate(self.season_rows())
        self.assertEqual(report["method"], VERSION)
        self.assertEqual(report["settled_games"], 31)
        self.assertGreaterEqual(report["model"]["games"], 1)
        self.assertIsNotNone(report["model"]["mae"])
        self.assertIsNotNone(report["naive"]["mae"])
        self.assertTrue(report["skipped"])

    def test_evaluate_without_quotes_has_no_market(self):
        self.assertIsNone(evaluate(self.season_rows())["market"])

    def test_market_thresholds_keep_sample_size(self):
        market = evaluate(self.season_rows(), [self.quote()])["market"]
        self.assertEqual(market["games"], 1)
        self.assertIsNotNone(market["market_mae"])
        self.assertEqual(len(market["thresholds"]), 3)
        for item in market["thresholds"]:
            self.assertLessEqual(item["wins"], item["bets"])
            self.assertEqual(item["hit_rate"] is None, item["bets"] == 0)

    def test_unmatched_quote_reports_zero_games(self):
        quote = self.quote(home="Utah Jazz", away="Sacramento Kings")
        self.assertEqual(evaluate(self.season_rows(), [quote])["market"], {"games": 0})

    def test_render_states_small_sample_caveat(self):
        text = render(evaluate(self.season_rows(), [self.quote()]))
        self.assertIn("MAE", text)
        self.assertIn("样本少于 100 场", text)

    def test_season_games_from_accepts_file_and_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = json.dumps({"games": self.season_rows()})
            folder = Path(tmp) / "20261201T000000Z-x"
            folder.mkdir()
            (folder / "season.json").write_text(payload, encoding="utf-8")
            (Path(tmp) / "season.json").write_text(payload, encoding="utf-8")
            self.assertEqual(len(season_games_from(Path(tmp))), 31)
            self.assertEqual(len(season_games_from(folder)), 31)
            with self.assertRaises(ValueError):
                season_games_from(Path(tmp) / "missing.json")

    def test_cli_backtest_prints_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "season.json"
            path.write_text(json.dumps({"games": self.season_rows()}), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["backtest", "--season", str(path), "--no-market", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["settled_games"], 31)


if __name__ == "__main__":
    unittest.main()
