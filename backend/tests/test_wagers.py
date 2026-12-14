"""Offline wager request, local access and saved-game behavior."""

import _isolation  # noqa: F401 - set offline defaults before importing app

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.integrations import balldontlie
from app.integrations.odds import odds_tool
from app.main import create_app
from app.schemas.wagers import GameReference, WagerCorrection, WagerCreate
from app.services import wager_games, wagers

BASE = "/api/wagers"
HOST = "http://127.0.0.1:8016"
ORIGIN = {"origin": "http://127.0.0.1:4173"}
DAY = "2026-12-11"
GAME = {"game_date": DAY, "home_team": "BOS", "away_team": "SAS"}
START = "2026-12-12T01:00:00Z"


def body(**fields):
    return {"client_request_id": str(uuid4()), "game": GAME, **fields}


def game(id_=25248214, **fields):
    return {"id": id_, "date": DAY, "home": "Boston Celtics", "away": "San Antonio Spurs", "status": START, **fields}


class WagerValidationTests(unittest.TestCase):
    def test_trim_canonical_numbers_and_absence(self):
        data = WagerCreate.model_validate(body(market=" 让分 ", notes=" ", line="-0.000000", odds="-110.00", stake="+01.100"))
        self.assertEqual((data.market, data.notes, data.line, data.odds, data.stake), ("让分", None, "0", "-110", "1.1"))
        update = WagerCorrection.model_validate({"revision": 1, "market": None})
        self.assertEqual(update.model_dump(exclude_unset=True), {"revision": 1, "market": None})

    def test_odds_reference_accepted_without_inline_date(self):
        ref = "odds:dbacd94b21acb42d8ed42a76ed0f7a73"
        data = WagerCreate.model_validate(body(game={"game_ref": ref}))
        self.assertEqual((data.game.game_ref, data.game.model_fields_set), (ref, {"game_ref"}))
        self.assertEqual(WagerCreate.model_validate(body()).game.home_team, "BOS")

    def test_invalid_input_rejected_before_storage(self):
        for fields in (
            {"line": 1}, {"line": "0.0000001"}, {"line": "1000000000000"}, {"line": "1e2"},
            {"line": "NaN"}, {"line": "1,000"}, {"odds": "-0.00000"}, {"stake": "-1"}, {"stake": "0"},
            {"currency": "usd"}, {"currency": "ＵＳＤ"}, {"notes": "x" * 2001}, {"notes": "bad\0text"},
            {"game": {**GAME, "home_team": "SAS"}}, {"game": {**GAME, "away_team": "BAD"}},
            {"game": {**GAME, "game_date": "2026-02-29"}}, {"game": {**GAME, "game_date": 0}},
            {"game": {**GAME, "game_ref": "bdl:2026-12-11:1:123456789012abcd"}},
            {"game": {"game_ref": "../schedule.json"}}, {"status": "win"},
            {"game": {"game_ref": "odds:short"}}, {"game": {"game_ref": "odds:" + "a" * 65}},
            {"game": {"game_ref": "odds:bad id 1234"}},
        ):
            with self.subTest(fields=fields), self.assertRaises(ValidationError):
                WagerCreate.model_validate(body(**fields))
        for correction in ({"revision": 1}, {"revision": 1, "game": None}, {"revision": "1", "notes": "x"},
                           {"revision": 1, "status": "win"}):
            with self.subTest(correction=correction), self.assertRaises(ValidationError):
                WagerCorrection.model_validate(correction)


class WagerGameTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(wager_games, SCHEDULE_ROOT=self.root / "schedule",
                                         SEASON_ROOT=self.root / "season", SNAPSHOT_ROOT=self.root / "odds"))
        for module, name in ((balldontlie, "fetch_games"), (balldontlie, "fetch_season_games"), (odds_tool, "fetch")):
            provider = self.enterContext(patch.object(module, name, side_effect=AssertionError("provider call")))
            self.addCleanup(provider.assert_not_called)

    def save(self, directory, name, filename, data):
        path = self.root / directory / name / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def schedule(self, name, fetched, rows, days=(DAY,)):
        self.save("schedule", name, "schedule.json", {"fetched_at": fetched, "dates": days, "games": rows})

    def options(self):
        return wager_games.list_games(date.fromisoformat(DAY))

    def test_historical_coverage_dst_and_beijing_date(self):
        self.schedule("z-old", "2026-12-10T01:00:00Z", [game(1)])
        self.schedule("a-correct", "2026-12-11T01:00:00Z", [game(), game()])
        self.schedule("new-wrong-day", "2026-12-13T01:00:00Z", [], ["2026-12-12"])
        self.save("schedule", "corrupt", "schedule.json", "{bad json")
        selected, = self.options().games
        self.assertEqual((selected.game_date.isoformat(), selected.home_team, selected.away_team), (DAY, "BOS", "SAS"))
        self.assertEqual(selected.time_source, "schedule")
        self.assertEqual(selected.commence_time.astimezone(timezone(timedelta(hours=8))).isoformat(),
                         "2026-12-12T09:00:00+08:00")
        for july, expected in ((4, "2026-07-12"), (3, "2026-07-11")):
            self.assertEqual(wager_games.eastern_day(datetime(2026, 7, 12, july, tzinfo=timezone.utc)).isoformat(), expected)
        self.assertEqual(wager_games.eastern_day(datetime(2026, 12, 12, 4, tzinfo=timezone.utc)).isoformat(), DAY)
        self.schedule("changed", "2026-12-14T01:00:00Z", [game(status="2026-12-12T02:00:00Z")])
        self.assertIsNone(wager_games.resolve_reference(selected.game_ref))

    def test_season_fallback_only_without_covered_schedule(self):
        self.save("schedule", "broken", "schedule.json", "no JSON")
        self.assertEqual(self.options().availability, "unavailable")
        self.save("season", "correct", "season.json", {"fetched_at": START, "season": 2026, "games": [game()]})
        self.assertEqual(self.options().availability, "available")
        self.schedule("covered", START, [game(home="Other"), game(1), game(1, away="Atlanta Hawks")])
        self.assertEqual((self.options().availability, self.options().games), ("empty", []))

    def test_odds_supplement_only_exact_unique_nba_match(self):
        self.schedule("current", START, [game(status="Final", starts_at="2026-12-12T06:00:00Z")])
        candidate, = self.options().games
        self.assertIsNone(candidate.commence_time)
        row = {"id": "nba-a", "sport_key": "basketball_nba", "commence_time": START,
               "home_team": "Boston Celtics", "away_team": "San Antonio Spurs"}
        reversal = {**row, "id": "nba-reversal", "home_team": row["away_team"], "away_team": row["home_team"]}
        wrong_day = {**row, "id": "nba-tomorrow", "commence_time": "2026-12-12T06:00:00Z"}
        self.save("odds", "earliest", "snapshot.json", {"fetched_at": START, "raw_events": [row, row, reversal, wrong_day]})
        candidate, = self.options().games
        self.assertEqual(candidate.time_source, "odds")
        self.save("odds", "latest", "snapshot.json", {
            "fetched_at": "2026-12-12T02:00:00Z", "raw_events": [row, {**row, "id": "nba-b"}],
        })
        candidate, = self.options().games
        self.assertIsNone(candidate.commence_time)
        self.assertIsNone(candidate.time_source)


class WagerBoardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(wager_games, SCHEDULE_ROOT=self.root / "schedule",
                                         SEASON_ROOT=self.root / "season", SNAPSHOT_ROOT=self.root / "odds"))

    def save(self, name, data, fetched=START):
        path = self.root / "odds" / name / "snapshot.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = data if isinstance(data, str) else {"fetched_at": fetched, "raw_events": data}
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")

    @staticmethod
    def event(id_="dbacd94b21acb42d8ed42a76ed0f7a73", **fields):
        return {"id": id_, "sport_key": "basketball_nba", "commence_time": START,
                "home_team": "Boston Celtics", "away_team": "San Antonio Spurs", **fields}

    def board(self, now=None):
        return wager_games.board_options(now)

    def test_board_lists_every_nba_event_regardless_of_requested_day(self):
        self.save("a", [self.event(), self.event("0e8f4b7c2d1a4f6b9c3e5a7d1b2c4e6f", commence_time="2026-12-14T00:30:00Z",
                                                home_team="Los Angeles Lakers", away_team="Denver Nuggets")])
        options = wager_games.list_games(date.fromisoformat(DAY))
        first, second = options.board.games
        self.assertEqual(options.board.status, "available")
        board = self.board(datetime(2026, 12, 12, 1, 5, tzinfo=timezone.utc))
        self.assertEqual((board.status, board.stale), ("available", False))
        self.assertEqual(board.fetched_at.isoformat(), "2026-12-12T01:00:00+00:00")
        self.assertEqual((first.game_ref, first.game_date.isoformat(), first.home_team, first.away_team),
                         ("odds:dbacd94b21acb42d8ed42a76ed0f7a73", DAY, "BOS", "SAS"))
        self.assertEqual((first.commence_time.isoformat(), first.time_source), ("2026-12-12T01:00:00+00:00", "odds"))
        # 美东 2026-12-13 20:30 的比赛不在请求日，但仍然出现在盘口候选里。
        self.assertEqual((second.game_ref, second.game_date.isoformat(), second.home_team, second.away_team),
                         ("odds:0e8f4b7c2d1a4f6b9c3e5a7d1b2c4e6f", "2026-12-13", "LAL", "DEN"))

    def test_board_uses_newest_snapshot_and_never_falls_back(self):
        self.save("b-newest", [self.event("aaaaaaaa1111")])
        self.save("a-older", [self.event("bbbbbbbb2222")], fetched="2026-12-11T20:00:00Z")
        self.assertEqual([game.game_ref for game in self.board().games], ["odds:aaaaaaaa1111"])
        self.save("c-corrupt", "{bad json")
        board = self.board()
        self.assertEqual((board.status, board.games, board.fetched_at), ("unavailable", [], None))

    def test_board_skips_ambiguous_or_unmappable_events(self):
        self.save("a", [
            self.event("dup-ok-1111"), self.event("dup-ok-1111"),
            self.event("conflict-2222"), self.event("conflict-2222", commence_time="2026-12-12T02:00:00Z"),
            self.event("short"),
            self.event("bad/slash-3333"),
            self.event("same-team-4444", away_team="Boston Celtics"),
            self.event("unknown-5555", away_team="Seattle SuperSonics"),
            self.event("not-nba-6666", sport_key="basketball_ncaab"),
            self.event("no-time-7777", commence_time="not a time"),
        ])
        self.assertEqual([game.game_ref for game in self.board().games], ["odds:dup-ok-1111"])

    def test_board_empty_and_stale_thresholds(self):
        empty = self.board()
        self.assertEqual((empty.status, empty.stale, empty.games), ("unavailable", True, []))
        self.save("a", [])
        self.assertEqual(self.board().status, "empty")
        self.save("b", [self.event()])
        start = datetime(2026, 12, 12, 1, tzinfo=timezone.utc)
        for offset, stale in ((timedelta(seconds=900), False), (timedelta(seconds=901), True),
                              (timedelta(seconds=-60), False), (timedelta(seconds=-61), True)):
            with self.subTest(offset=offset):
                self.assertEqual(self.board(start + offset).stale, stale)

    def test_odds_reference_reports_when_its_snapshot_is_too_old(self):
        reference = "odds:dbacd94b21acb42d8ed42a76ed0f7a73"
        self.save("a", [self.event()])
        start = datetime(2026, 12, 12, 1, tzinfo=timezone.utc)
        for offset, stale in ((timedelta(minutes=14), False), (timedelta(minutes=16), True),
                              (timedelta(seconds=-60), False), (timedelta(seconds=-61), True)):
            with self.subTest(offset=offset):
                self.assertEqual(wager_games.odds_stale(reference, start + offset), stale)
        # A reference with no snapshot behind it is not stale; the caller reports it as missing instead.
        self.assertFalse(wager_games.odds_stale("odds:missingid-9999", start))
        self.assertFalse(wager_games.odds_stale("not-a-reference", start))

    def test_new_wager_refuses_a_stale_board_reference(self):
        reference = "odds:dbacd94b21acb42d8ed42a76ed0f7a73"
        old = datetime.now(timezone.utc) - timedelta(hours=2)
        self.save("a", [self.event(commence_time="2030-01-01T00:00:00Z")], fetched=old.isoformat())
        with self.assertRaises(wagers.WagerError) as caught:
            wagers._snapshot(GameReference(game_ref=reference))
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "odds_stale"))
        self.assertIn("15 分钟", caught.exception.detail)

    def test_new_wager_accepts_a_fresh_board_reference(self):
        reference = "odds:dbacd94b21acb42d8ed42a76ed0f7a73"
        fresh = datetime.now(timezone.utc) - timedelta(minutes=2)
        self.save("a", [self.event(commence_time="2030-01-01T00:00:00Z")], fetched=fresh.isoformat())
        snapshot = wagers._snapshot(GameReference(game_ref=reference))
        self.assertEqual((snapshot.game_ref, snapshot.home_team, snapshot.away_team), (reference, "BOS", "SAS"))

    def test_resolve_odds_reference_by_id_across_rotations(self):
        event = self.event()
        self.save("a", [event])
        game = wager_games.resolve_reference("odds:dbacd94b21acb42d8ed42a76ed0f7a73")
        self.assertEqual((game.game_ref, game.game_date.isoformat()), ("odds:dbacd94b21acb42d8ed42a76ed0f7a73", DAY))
        self.save("b", [self.event("other-id-8888")], fetched="2026-12-12T02:00:00Z")
        rotated = wager_games.resolve_reference("odds:dbacd94b21acb42d8ed42a76ed0f7a73")
        self.assertEqual(rotated.game_ref, "odds:dbacd94b21acb42d8ed42a76ed0f7a73")
        self.assertIsNone(wager_games.resolve_reference("odds:missingid-9999"))
        self.assertIsNone(wager_games.resolve_reference("odds:short"))


class WagerAccessTests(unittest.TestCase):
    def setUp(self):
        self.http = self.make_client()

    def make_client(self, host=HOST, peer="127.0.0.1"):
        http = TestClient(create_app(), base_url=host, client=(peer, 12345), follow_redirects=False)
        self.addCleanup(http.close)
        return http

    def expect(self, response, status, code=None):
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("x-trace-id", response.headers)
        self.assertNotIn("access-control-allow-origin", response.headers)
        if code:
            self.assertEqual(response.json()["code"], code)
            self.assertEqual(set(response.json()), {"code", "detail"})

    def test_loopback_and_origin_gate(self):
        games = BASE + "/games"
        self.expect(self.http.get(games), 200)
        self.expect(self.make_client("https://[::1]:9443", "::1").get(games, headers={"origin": "https://[::1]:9443"}), 200)
        self.expect(self.make_client(peer="192.0.2.7").get(games, headers={"x-forwarded-for": "127.0.0.1"}), 403, "local_only")
        for headers in (
            {"host": "example.test"}, {"host": "127.0.0.1:65536"}, {"host": "localhost:0"},
            {"origin": "null"}, {"origin": "http://example.test"}, {"origin": HOST + "/"},
            {"origin": "http://localhost:9000"}, {"sec-fetch-site": "cross-site"}, {"sec-fetch-site": "same-site"},
        ):
            with self.subTest(headers=headers):
                self.expect(self.http.get(games, headers=headers), 403, "local_only")
        self.expect(self.http.post(BASE, json=body()), 403, "local_only")
        for origin in (HOST, "http://localhost:5173", "http://127.0.0.1:4173", "http://[::1]:4173"):
            with self.subTest(origin=origin):
                self.expect(self.http.post(BASE, headers={"origin": origin}, json=body()), 503, "storage_unavailable")

    def test_json_byte_limit_and_sanitized_validation(self):
        self.expect(self.http.post(BASE, headers=ORIGIN, data={"x": "y"}), 415, "invalid_content_type")
        headers = {**ORIGIN, "content-type": "application/json"}
        def chunks():
            yield b"a" * 8192
            yield b"b" * 8192
            yield b"c"
        self.expect(self.http.post(BASE, headers=headers, content=chunks()), 413, "payload_too_large")
        self.expect(self.http.post(BASE, headers=headers, content=b"{}" + b" " * 16382), 422, "validation_error")
        secret = "private unknown input"
        for payload in (b"{invalid", b"\xff", json.dumps({"unknown": secret}).encode()):
            response = self.http.post(BASE, headers=headers, content=payload)
            self.expect(response, 422, "validation_error")
            self.assertNotIn(secret, response.text)
        for params in ({"game_date": "0"}, {"status": "settled"}, {"limit": 101}, {"offset": -1}):
            self.expect(self.http.get(BASE, params=params), 422, "validation_error")
        self.expect(self.http.get(BASE), 503, "storage_unavailable")
        self.expect(self.http.get(BASE + "/games", params={"game_date": "2026-02-30"}), 422, "validation_error")

    def test_stale_reference_is_a_sanitized_conflict(self):
        ref = "bdl:2026-12-11:123:123456789012abcd"
        with patch.object(wagers, "create", side_effect=wagers.WagerError(409, "game_stale", "赛程已更新，请重新选择比赛。")):
            response = self.http.post(BASE, headers=ORIGIN, json=body(game={"game_ref": ref}))
        self.expect(response, 409, "game_stale")
        self.assertNotIn(ref, response.text)
