"""公开技术统计研究的离线校验，不访问外网或改写日常快照。"""
import _isolation  # noqa: F401
import io
import json
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import patch

import httpx
from app.integrations import league_logs as logs

DAY = date(2026, 12, 16)
BEFORE = DAY + timedelta(days=1)


def sample():
    teams = [dict(team_id=i, nba_abbrev=code, season=2027, is_nba=True)
             for i, code in enumerate(logs.TEAM_BY_ABBR)]
    games = []
    for i in range(30):
        win = i % 2 == 0
        games.append(dict(team_id=i, opp_team_id=i ^ 1, game_id=f"00226{i//2:05d}",
                          season=2027, game_date=DAY, win=win, plus_minus=2 if win else -2,
                          fga=90, fgm=40 if win else 39, fg3a=30, fg3m=10, ftm=20, fta=25,
                          oreb=10, dreb=30, reb=40, ast=26, tov=10 if win else 12,
                          pts=110 if win else 108))
    return dict(team_seasons=teams, team_game_logs=games)


class LeagueLogsTests(unittest.TestCase):
    def setUp(self):
        self.tables = sample()
        self.rows = self.tables["team_game_logs"]
        self.home, self.away = list(logs.TEAM_BY_ABBR.values())[:2]

    def result(self, **kwargs):
        return logs.aggregate(self.tables, 2027, BEFORE, **kwargs)

    def test_opponent_is_same_game_and_pace_averages_both_sides(self):
        result = self.result()
        self.assertEqual((len(result["teams"]), result["games"]), (30, 15))
        a = result["teams"][self.home]
        b = result["teams"][self.away]
        self.assertEqual((a["games"], a["wins"], b["losses"]), (1, 1, 1))
        self.assertEqual((a["pace"], a["off_rating"], a["def_rating"]), (102, 107.8, 105.9))
        self.assertEqual((a["efg_pct"], a["opp_efg_pct"], a["oreb_pct"]), (50, 48.9, 25))
        self.assertEqual(a["opp_efg_pct"], b["efg_pct"])
        self.assertEqual(a["off_rating"], b["def_rating"])

    def test_excludes_cup_preseason_playoffs_and_target_date(self):
        base = self.result()
        for prefix in ("001", "006", "004"):
            self.rows.extend(dict(r, game_id=prefix+"2600000") for r in self.rows[:2])
        self.rows.extend(dict(r, game_id="0022600099", game_date=BEFORE) for r in self.rows[:2])
        self.assertEqual(self.result(), base)

    def test_incomplete_duplicate_or_conflicting_rows_rejected(self):
        for change in (dict(win=False), dict(pts=111), dict(opp_team_id=2), dict(tov=None),
                       dict(plus_minus=1), dict(reb=50), dict(game_date=DAY-timedelta(days=1)),
                       dict(game_id="0022500000"), dict(fta=-1), dict(fga=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                with patch.dict(self.rows[0], change):
                    self.result()
        self.rows.append(self.rows[0])
        with self.assertRaises(ValueError):
            self.result()
        self.rows.pop()
        self.rows.pop()
        with self.assertRaises(ValueError):
            self.result()

    def test_missing_team_and_duplicate_codes_rejected(self):
        self.tables["team_seasons"][0]["nba_abbrev"] = self.tables["team_seasons"][1]["nba_abbrev"]
        with self.assertRaises(ValueError):
            self.result()

    def test_check_final_scores_only_and_detect_missing_pair(self):
        final = dict(date=DAY.isoformat(), home=self.home, away=self.away, status="Final/OT",
                     home_score=110, away_score=108)
        self.assertEqual(self.result(expected=[final, final, dict(final, status="3rd Qtr", away_score=None)])["checked"], 1)
        for item in (dict(final, away_score=107), dict(final, date="2026-12-14")):
            with self.assertRaises(ValueError):
                self.result(expected=[item])

    def test_comparison_is_read_only_and_flags_equal_records_with_different_scores(self):
        result = self.result()
        old = dict(deepcopy(result), fetched_at="2026-12-17T09:00:00Z")
        old["teams"][self.away]["games"] += 1
        old["teams"][self.home]["pts"] -= 1
        old["teams"][self.home]["ast"] = None
        before = deepcopy(old)
        diff = logs.compare(result, old)
        self.assertEqual(old, before)
        self.assertEqual(diff["same_record"], 29)
        self.assertIn(self.away, diff["excluded"])
        self.assertEqual(diff["score_warnings"], [self.home])
        self.assertNotIn("ast", diff["public_minus_baseline"][self.home])
        self.assertEqual(logs.compare(result, None)["status"], "no_matching_baseline")
        self.assertEqual(logs.compare(result, dict(old, season=2026))["status"], "no_matching_baseline")

    def test_no_partial_day_in_eastern_time(self):
        src = {"team_game_logs": {"fetched_at": "2026-12-17T04:59:59Z"}}
        with self.assertRaises(ValueError):
            logs.snapshot(self.tables, src, 2027, BEFORE)
        src["team_game_logs"]["fetched_at"] = "2026-12-17T05:00:00Z"
        self.assertEqual(logs.snapshot(self.tables, src, 2027, BEFORE)["through"], DAY.isoformat())

    def test_cli_compares_local_copy_without_refreshing(self):
        src = {"team_game_logs": {"fetched_at": "2026-12-17T09:00:00Z"}}
        args = ["league_logs", "--season-end", "2027", "--before", "2026-12-17"]
        with (patch.object(logs, "download", return_value=(self.tables, src)) as fetch,
              patch("app.services.odds.team_stats.load_team_stats", return_value=None),
              patch("app.integrations.dunkapi.call", side_effect=AssertionError),
              patch("sys.stderr", new_callable=io.StringIO), patch("sys.stdout", new_callable=io.StringIO) as output,
              patch.object(logs, "datetime", wraps=datetime) as clock):
            clock.now.return_value = datetime(2026, 12, 17, 9, tzinfo=timezone.utc)
            with patch("sys.argv", args), self.assertRaises(SystemExit):
                logs.main()
            fetch.assert_not_called()
            with patch("sys.argv", [*args, "--fetch"]):
                logs.main()
            fetch.assert_called_once_with(2027)
            result = json.loads(output.getvalue())
            self.assertEqual(result["comparison"]["status"], "no_matching_baseline")
            self.assertEqual(result["public"]["games"], 15)

    def test_decode_real_parquet_in_memory(self):
        import pyarrow as pa
        import pyarrow.parquet as pq
        for dataset, rows in self.tables.items():
            buf = pa.BufferOutputStream()
            pq.write_table(pa.Table.from_pylist(rows), buf)
            self.assertEqual(logs.decode(buf.getvalue().to_pybytes(), dataset), rows)
        with self.assertRaises(ValueError):
            logs.decode(b"<!DOCTYPE html>", "team_game_logs")

    def test_stale_file_is_not_a_fresh_download(self):
        stamp = format_datetime(datetime.now(timezone.utc)-timedelta(days=2))
        client = httpx.Client(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, content=b"test", headers={"last-modified": stamp})))
        with patch.object(logs.httpx, "Client", return_value=client), patch.object(logs, "decode", return_value=[]):
            with self.assertRaisesRegex(ValueError, "36"):
                logs.download(2027)
