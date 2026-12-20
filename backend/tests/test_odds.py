"""离线检查跨平台隔离、数据新鲜度与消耗额度的刷新边界。"""

import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  先于 create_app，避免写进 data/
from fastapi.testclient import TestClient

from app.main import create_app
from app.services.odds import board


def snapshot():
    return {
        "fetched_at": "2026-11-11T23:59:00Z", "quota": {"last": "2", "remaining": "496"},
        "raw_events": [{
            "id": "game", "sport_key": "basketball_nba", "commence_time": "2026-11-12T00:10:00Z",
            "home_team": "Toronto Raptors", "away_team": "Boston Celtics",
            "bookmakers": [
                {"key": "a", "title": "Platform A", "markets": [
                    {"key": "spreads", "outcomes": [{"name": "Toronto Raptors", "point": 7.5, "price": 1.87}, {"name": "Boston Celtics", "point": -7.5, "price": 1.95}]},
                    {"key": "totals", "last_update": "invalid", "outcomes": [{"name": "Under", "point": 216.5, "price": 1.9}, {"name": "Over", "point": 215.5, "price": 1.8}]},
                ]},
                {"key": "b", "title": "Platform B", "markets": [
                    {"key": "spreads", "outcomes": [{"name": "Boston Celtics", "point": -6.5, "price": 1.91}]},
                ]},
            ],
        }],
    }


class OddsTests(unittest.TestCase):
    def test_platform_direction_and_independent_total_points(self):
        result = board.build_board(snapshot(), datetime(2026, 11, 12, tzinfo=timezone.utc))
        a, b = result.events[0].bookmakers
        home, away = a.markets[0].outcomes
        self.assertEqual((home.selection, home.point), ("Toronto Raptors", 7.5))
        self.assertEqual((away.selection, away.point), ("Boston Celtics", -7.5))
        self.assertEqual(b.markets[0].outcomes[0].point, -6.5)
        self.assertEqual([o.point for o in a.markets[1].outcomes], [216.5, 215.5])
        self.assertIsNone(a.markets[1].updated_at)
        self.assertEqual(len(b.markets), 1)  # 缺大小分时不从平台 A 补。
        self.assertFalse(result.stale)

    def test_stale_empty_and_future_timestamp(self):
        self.assertTrue(board.build_board(snapshot(), datetime(2026, 11, 13, tzinfo=timezone.utc)).stale)
        self.assertTrue(board.build_board(snapshot(), datetime(2026, 11, 10, tzinfo=timezone.utc)).stale)
        data = snapshot()
        data['raw_events'] = []
        self.assertEqual(board.build_board(data).status, 'empty')

    def test_missing_and_corrupted_latest_do_not_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(board.read_board(root).status, 'unavailable')
            (root / '20260101').mkdir()
            (root / '20260101' / 'snapshot.json').write_text(json.dumps(snapshot()))
            self.assertEqual(board.read_board(root).status, 'available')
            (root / '20260102').mkdir()
            (root / '20260102' / 'snapshot.json').write_text('{broken')
            self.assertEqual(board.read_board(root).status, 'unavailable')

    def test_refresh_success_and_cooldown_make_only_one_request(self):
        with patch.object(board, '_last_attempt', None), patch.object(board.odds_tool, 'load_key', return_value='test'), \
             patch.object(board.odds_tool, 'fetch', return_value=(snapshot()['raw_events'], {'last': '2'})) as fetch, \
             patch.object(board.odds_tool, 'save_snapshot') as save, patch.object(board, 'start_extras') as extras, \
             patch.object(board, 'read_extras', return_value=None):
            result = board.refresh_board()
            extras.assert_called_once_with(result.events)
            self.assertEqual(result.status, 'available')
            with self.assertRaises(board.OddsRefreshError) as caught:
                board.refresh_board()
            self.assertEqual(caught.exception.status_code, 429)
            fetch.assert_called_once()
            save.assert_called_once()

    def test_failed_refresh_does_not_save_or_retry(self):
        with patch.object(board, '_last_attempt', None), patch.object(board.odds_tool, 'load_key', return_value='test'), \
             patch.object(board.odds_tool, 'fetch', side_effect=board.odds_tool.FetchError('连接失败')) as fetch, \
             patch.object(board.odds_tool, 'save_snapshot') as save, patch.object(board, 'start_extras') as extras:
            with self.assertRaises(board.OddsRefreshError):
                board.refresh_board()
            fetch.assert_called_once()
            save.assert_not_called()
            extras.assert_not_called()

    def test_extras_run_in_background_and_skip_while_busy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(board.schedule, 'log_refresh') as schedule, patch.object(board.injuries, 'log_refresh') as injuries, \
                 patch.object(board.team_stats, 'log_refresh') as stats, patch.object(board.season, 'log_refresh') as season:
                with board._extras_lock:
                    self.assertIsNone(board.start_extras([], root=root))
                board.start_extras(['e'], root=root).join(5)
                schedule.assert_called_once_with(['e'])
                injuries.assert_called_once_with(['e'])
                stats.assert_called_once_with()
                season.assert_called_once_with()
                self.assertFalse(board._extras_lock.locked())
            state = board.read_extras(root)
            self.assertEqual(state.status, 'ok')
            self.assertTrue(all(step.status == 'done' for step in state.steps.values()))

    def test_extras_failure_is_persisted_and_readable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outcomes = {
                'schedule': {'step': '赛程', 'status': 'failed', 'message': '赛程未更新：HTTP 429：超过免费档 5 次/分钟限制，已重试 2 次仍未成功。'},
                'injuries': {'step': '伤病', 'status': 'done', 'message': '伤病已更新'},
                'team_stats': {'step': '球队效率', 'status': 'skipped', 'message': '球队效率 10 分钟前已更新，本次跳过'},
                'season': {'step': '整季比分', 'status': 'done', 'message': '整季比分已更新'},
            }
            with patch.object(board.schedule, 'log_refresh', return_value=outcomes['schedule']), \
                 patch.object(board.injuries, 'log_refresh', return_value=outcomes['injuries']), \
                 patch.object(board.team_stats, 'log_refresh', return_value=outcomes['team_stats']), \
                 patch.object(board.season, 'log_refresh', return_value=outcomes['season']):
                board.start_extras(['e'], root=root).join(5)
            state = board.read_extras(root)
            self.assertEqual(state.status, 'partial')
            self.assertEqual((state.steps['schedule'].status, state.steps['schedule'].message),
                             ('failed', outcomes['schedule']['message']))
            self.assertEqual(state.steps['team_stats'].status, 'skipped')
            self.assertEqual(board.read_extras(root / 'missing'), None)

    def test_get_has_no_external_call_and_form_cannot_refresh(self):
        with TestClient(create_app()) as client, patch.object(board.odds_tool, 'fetch') as fetch:
            response = client.get('/api/v1/odds')
            self.assertEqual(response.status_code, 200)
            self.assertIn(response.json()['status'], ['available', 'empty', 'unavailable'])
            self.assertEqual(client.post('/api/v1/odds/refresh', data={}).status_code, 415)
            fetch.assert_not_called()



class TeamFormTests(unittest.TestCase):
    """用赛程快照里的比分算战绩；不访问外部服务。"""

    def setUp(self):
        from app.services.odds import team_form
        self.form = team_form
        self.events = board.build_board(snapshot(), datetime(2026, 11, 12, tzinfo=timezone.utc)).events  # 猛龙主场对凯尔特人，东部日期 2026-11-11

    def test_records_splits_and_last_ten(self):
        games = [{"date": f"2026-10-{day:02d}", "home": "Toronto Raptors" if day % 2 else "Miami Heat", "away": "Miami Heat" if day % 2 else "Toronto Raptors",
                  "home_score": 100 + day, "away_score": 100} for day in range(1, 13)]  # 猛龙单数日主场赢 day 分，双数日客场输 day 分
        games += [{"date": "2026-11-11", "home": "Toronto Raptors", "away": "Boston Celtics", "home_score": 130, "away_score": 90},  # 本场当天，不计入
                  {"date": "2026-11-05", "home": "Toronto Raptors", "away": "Boston Celtics", "status": "Postponed"}]  # 没有比分，不计入
        summary = self.form.team_summary(games, "Toronto Raptors", "2026-11-11")
        self.assertEqual((summary["games"], summary["wins"], summary["losses"], summary["last_game"]), (12, 6, 6, "2026-10-12"))
        self.assertEqual((summary["at_home"], summary["on_road"]["avg_margin"]), ({"games": 6, "wins": 6, "losses": 0, "avg_margin": 6.0}, -7.0))
        self.assertEqual(summary["last_10"], {"games": 10, "wins": 5, "losses": 5, "avg_margin": -0.5})  # 10 月 3 日至 12 日
        self.assertEqual((summary["avg_points_for"], summary["avg_points_against"], summary["avg_game_total"]), (103.0, 103.5, 206.5))
        self.assertEqual(self.form.team_summary(games, "Boston Celtics", "2026-11-11"), {"team": "Boston Celtics", "games": 0})

    def test_context_needs_scores(self):
        self.assertEqual(self.form.form_context(None, self.events)["status"], "unavailable")
        old = {"dates": ["2026-11-10"], "games": [{"date": "2026-11-10", "home": "Toronto Raptors", "away": "Miami Heat", "status": "Final"}]}
        self.assertIn("旧格式", self.form.form_context(old, self.events)["reason"])
        scored = dict(old, games=[dict(old["games"][0], home_score=100, away_score=90)])
        result = self.form.form_context(scored, self.events)
        self.assertEqual((result["window"], result["events"]["game"]["away"]["games"]), ({"from": "2026-11-10", "last_final": "2026-11-10"}, 0))
        self.assertNotIn("home_minus_away_avg_margin", result["events"]["game"])


def dunk_player(pid, name, team, status="Out", **extra):
    return {"player_id": pid, "name": name, "position": "G", "team": team, "status": status,
            "type": "Ankle", "detail": None, "return_date": "2026-11-20", **extra}


class InjuryTests(unittest.TestCase):
    """DunkAPI 伤病；不访问真实接口。"""

    def setUp(self):
        from app.services.odds import injuries
        self.injuries = injuries
        self.events = board.build_board(snapshot(), datetime(2026, 11, 12, tzinfo=timezone.utc)).events

    def test_normalize_maps_abbreviations_skips_unknown_and_sorts_out_first(self):
        teams = self.injuries.normalize_injuries([
            dunk_player("1", "B", "LAC", "Day-To-Day"), dunk_player("2", "C", "LAC"), dunk_player("3", "D", "SEA"),
            dunk_player("4", "E", "GS"), dunk_player("5", "F", "UTAH"), dunk_player("6", "G", "WSH", "Suspension"),
            {"team": "TOR", "status": "Out"}])
        self.assertEqual(sorted(teams), ["Golden State Warriors", "Los Angeles Clippers", "Utah Jazz", "Washington Wizards"])
        first = teams["Los Angeles Clippers"][0]
        self.assertEqual((first["player_id"], first["player"], first["status"], first["injury"], first["return_date"]),
                         ("2", "C", "Out", "Ankle", "2026-11-20"))
        self.assertEqual({self.injuries.team_name(code) for code in ("GS", "NO", "NY", "SA", "UTAH", "WSH")},
                         {"Golden State Warriors", "New Orleans Pelicans", "New York Knicks", "San Antonio Spurs", "Utah Jazz", "Washington Wizards"})
        with self.assertRaises(ValueError):
            self.injuries.normalize_injuries([dunk_player("3", "D", "SEA")])

    def test_refresh_tracks_listing_time_and_failure_keeps_old_file(self):
        dunkapi = self.injuries.dunkapi
        start = datetime(2026, 11, 11, 12, tzinfo=timezone.utc)
        first = {"date": "2026-11-11", "count": 2, "injuries": [dunk_player("1", "A", "BOS"), dunk_player("2", "B", "BOS", "Day-To-Day")]}
        later = {"date": "2026-11-13", "count": 3, "injuries": [dunk_player("1", "A", "BOS"), dunk_player("2", "B", "BOS"), dunk_player("3", "C", "BOS")]}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(dunkapi, "load_key", return_value="k"), patch.object(dunkapi, "call") as call:
                self.assertIn("跳过", self.injuries.refresh_injuries([], root))
                call.assert_not_called()
            with patch.object(dunkapi, "load_key", return_value=None), patch.object(dunkapi, "call") as call:
                self.assertIn("未配置", self.injuries.refresh_injuries(self.events, root))
                call.assert_not_called()
            with patch.object(dunkapi, "load_key", return_value="k"), patch.object(dunkapi, "call", return_value=first) as call:
                self.assertIn("已保存 1 队 2 人", self.injuries.refresh_injuries(self.events, root, start))
                call.assert_called_once_with("get_injuries", {"league": "nba"}, "k")
                self.assertIn("跳过", self.injuries.refresh_injuries(self.events, root, start + timedelta(hours=3)))
                self.assertEqual(call.call_count, 1)
            later_time = start + timedelta(days=2)
            with patch.object(dunkapi, "load_key", return_value="k"), patch.object(dunkapi, "call", return_value=later):
                self.assertIn("已保存 1 队 3 人", self.injuries.refresh_injuries(self.events, root, later_time))
            with patch.object(dunkapi, "load_key", return_value="k"), \
                 patch.object(dunkapi, "call", side_effect=dunkapi.DunkError("get_injuries HTTP 429")):
                self.assertIn("未更新", self.injuries.refresh_injuries(self.events, root, later_time + timedelta(hours=5)))
            self.assertEqual(len(list(root.glob("*/injuries.json"))), 2)
            record = self.injuries.load_injuries(root)
        players = {p["player"]: p for p in record["teams"]["Boston Celtics"]}
        # A 沿用第一次的时间；B 状态变了、C 新出现，都记上一份的采集时间为 listed_after。
        self.assertEqual((players["A"]["listed_since"], players["A"]["listed_after"]), ("2026-11-11T12:00:00Z", None))
        self.assertEqual((players["B"]["listed_since"], players["B"]["listed_after"]), ("2026-11-13T12:00:00Z", "2026-11-11T12:00:00Z"))
        self.assertEqual(record["report_date"], "2026-11-13")
        form = {"events": {"game": {"home": {"last_game": "2026-11-12"}, "away": {"last_game": "2026-11-10"}}}}
        context = self.injuries.injury_context(record, self.events, later_time + timedelta(hours=1), form)
        game = context["events"]["game"]
        flags = {p["player"]: p["new_since_last_game"] for p in game["away"]["players"]}
        # 客队最后一场 11-10：A 在 11-11 首次列出且之前没有快照 → 无法判断；B、C 的上一份在 11-11 还没列出 → 新伤病。
        self.assertEqual(flags, {"A": None, "B": True, "C": True})
        self.assertEqual((context["stale"], game["home"]), (False, {"team": "Toronto Raptors", "listed": False, "last_game": "2026-11-12", "players": []}))
        self.assertTrue(self.injuries.injury_context(record, self.events, later_time + timedelta(hours=13))["stale"])
        self.assertEqual(self.injuries.injury_context(None, self.events)["status"], "unavailable")

    def test_new_since_last_game_boundaries(self):
        new_since = self.injuries.new_since
        player = {"listed_since": "2026-11-13T12:00:00Z", "listed_after": "2026-11-11T12:00:00Z"}
        self.assertTrue(new_since(player, "2026-11-10"))
        self.assertIsNone(new_since(player, "2026-11-11"))  # 上一份与最后一场同一天：不知道在赛前还是赛后
        self.assertIsNone(new_since(player, "2026-11-12"))  # 最后一场落在两份快照之间
        self.assertFalse(new_since(player, "2026-11-14"))
        self.assertIsNone(new_since(player, None))

    def test_espn_record_is_not_used_for_listing_time(self):
        old = {"provider": "ESPN", "fetched_at": "2026-11-10T00:00:00Z", "teams": {"Boston Celtics": [{"player": "A", "status": "Out"}]}}
        teams = {"Boston Celtics": [{"player_id": "1", "player": "A", "status": "Out"}]}
        self.injuries.carry_listing(teams, old, "2026-11-14T00:00:00Z")
        self.assertEqual((teams["Boston Celtics"][0]["listed_since"], teams["Boston Celtics"][0]["listed_after"]), ("2026-11-14T00:00:00Z", None))

    def test_corrupted_latest_does_not_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "20260101").mkdir()
            (root / "20260101" / "injuries.json").write_text(json.dumps({"fetched_at": "2026-01-01T00:00:00Z", "teams": {}}))
            self.assertIsNotNone(self.injuries.load_injuries(root))
            (root / "20260102").mkdir()
            (root / "20260102" / "injuries.json").write_text("{broken")
            self.assertIsNone(self.injuries.load_injuries(root))

if __name__ == '__main__':
    unittest.main()


class SignalTests(unittest.TestCase):
    def test_consensus_selected_diff_and_movement(self):
        from app.services.odds.signals import board_lines, market_signals

        early = snapshot()
        early["fetched_at"] = "2026-11-11T20:00:00Z"
        early["raw_events"][0]["bookmakers"][0]["markets"][0]["outcomes"] = [
            {"name": "Toronto Raptors", "point": 6.5, "price": 1.9}, {"name": "Boston Celtics", "point": -6.5, "price": 1.9}]
        now = datetime(2026, 11, 12, tzinfo=timezone.utc)
        old, current = board.build_board(early, now), board.build_board(snapshot(), now)
        history = [(old.fetched_at, board_lines(old)), (current.fetched_at, board_lines(current))]
        signal = market_signals(current, current.events, "a", history)["game"]
        # A 主队 +7.5，B 只报客队 -6.5，即主队 +6.5；中位数 7.0。
        self.assertEqual(signal["spread"]["consensus_home_point"], 7.0)
        self.assertEqual(signal["spread"]["best_for_home"], {"team": "Toronto Raptors", "point": 7.5, "books": ["a"]})
        self.assertEqual(signal["spread"]["best_for_away"], {"team": "Boston Celtics", "point": -6.5, "books": ["b"]})
        self.assertEqual(signal["spread"]["selected"]["better_for"], "Toronto Raptors")
        self.assertEqual(signal["total"]["consensus"], 216.5)
        self.assertEqual(signal["movement"]["snapshots"], 2)
        self.assertEqual(signal["movement"]["selected_home_point"], [6.5, 7.5])
        self.assertEqual(signal["movement"]["consensus_home_point"], [6.5, 7.0])


def bdl_game(game_id, day, home, away, **extra):
    return {"id": game_id, "date": day, "status": "Final", "home_team": {"abbreviation": home, "full_name": "x"},
            "visitor_team": {"abbreviation": away, "full_name": "x"}, **extra}


class ScheduleTests(unittest.TestCase):
    """赛程取数与休息天数；不访问真实接口，Key 用假值。"""

    def setUp(self):
        from app.services.odds import schedule
        self.schedule = schedule
        schedule.balldontlie._recent.clear()  # 限速计数是进程级的，避免前面的测试让这里等待
        self.events = board.build_board(snapshot(), datetime(2026, 11, 12, tzinfo=timezone.utc)).events  # 东部日期 2026-11-11

    def test_normalize_maps_abbreviations_and_skips_postponed(self):
        games = self.schedule.normalize_games([
            bdl_game(1, "2026-11-10", "LAC", "BOS"), bdl_game(2, "2026-11-10", "TOR", "XXX"),
            bdl_game(3, "2026-11-09T00:00:00.000Z", "TOR", "MIA"), bdl_game(4, "2026-11-10", "TOR", "NYK", postponed=True)])
        self.assertEqual([(g["id"], g["date"], g["home"], g["away"]) for g in games],
                         [(3, "2026-11-09", "Toronto Raptors", "Miami Heat"), (1, "2026-11-10", "Los Angeles Clippers", "Boston Celtics")])

    def test_normalize_keeps_scores_only_for_final_games(self):
        games = self.schedule.normalize_games([
            bdl_game(1, "2026-11-08", "TOR", "MIA", home_team_score=110, visitor_team_score=101, status_state="final"),
            bdl_game(2, "2026-11-09", "TOR", "MIA", home_team_score=50, visitor_team_score=48, status="3rd Qtr", status_state="in_progress"),
            bdl_game(3, "2026-11-10", "TOR", "MIA", home_team_score=0, visitor_team_score=0, status="7:00 pm ET"),
            bdl_game(4, "2026-11-11", "TOR", "MIA", home_team_score=99, visitor_team_score=100)])
        self.assertEqual([(g["id"], g.get("home_score"), g.get("away_score")) for g in games],
                         [(1, 110, 101), (2, None, None), (3, None, None), (4, 99, 100)])

    def test_rest_days_back_to_back_and_coverage(self):
        record = {"dates": ["2026-11-06", "2026-11-07", "2026-11-08", "2026-11-09", "2026-11-10", "2026-11-11"], "games": self.schedule.normalize_games([
            bdl_game(1, "2026-11-08", "TOR", "MIA"), bdl_game(2, "2026-11-09", "BOS", "NYK"),
            bdl_game(3, "2026-11-10", "CHI", "BOS"), bdl_game(4, "2026-11-11", "TOR", "BOS")])}
        game = self.schedule.rest_context(record, self.events)["events"]["game"]
        self.assertTrue(game["listed_in_schedule"])
        self.assertEqual({k: game["home"][k] for k in ("rest_days", "back_to_back", "games_in_4_days")}, {"rest_days": 2, "back_to_back": False, "games_in_4_days": 2})
        self.assertEqual(game["home"]["previous_game"], {"date": "2026-11-08", "opponent": "Miami Heat", "venue": "home"})
        self.assertEqual({k: game["away"][k] for k in ("rest_days", "back_to_back", "games_in_4_days")}, {"rest_days": 0, "back_to_back": True, "games_in_4_days": 3})
        self.assertEqual(game["away"]["previous_game"]["venue"], "away")
        late = dict(record, dates=record["dates"][1:])
        self.assertEqual(self.schedule.rest_context(late, self.events)["events"]["game"]["status"], "not_covered")
        self.assertEqual(self.schedule.rest_context(None, self.events)["status"], "unavailable")
        season = {"season": 2026, "through": "2026-11-10", "fetched_at": "2026-11-10T12:00:00Z", "games": [
            {"date": "2026-11-08", "home": "Toronto Raptors", "away": "Miami Heat"},
            {"date": "2026-11-09", "home": "Boston Celtics", "away": "New York Knicks"},
            {"date": "2026-11-10", "home": "Chicago Bulls", "away": "Boston Celtics"}]}
        fallback = self.schedule.rest_context(late, self.events, season)["events"]["game"]
        self.assertEqual((fallback["status"], fallback["source"], fallback["listed_in_schedule"]), ("available", "season", None))
        self.assertEqual((fallback["home"]["rest_days"], fallback["away"]["back_to_back"]), (2, True))
        self.assertIn("有条件的数据", fallback["note"])
        old = dict(season, through="2026-11-08")
        self.assertEqual(self.schedule.rest_context(late, self.events, old)["events"]["game"]["status"], "not_covered")
        wrong = dict(season, season=2025)
        self.assertEqual(self.schedule.rest_context(late, self.events, wrong)["events"]["game"]["status"], "not_covered")
        # 赛程整体缺失时也能用整季补齐，状态为 available 并标注来源
        only_season = self.schedule.rest_context(None, self.events, season)
        self.assertEqual((only_season["status"], only_season["events"]["game"]["source"]), ("available", "season"))
        self.assertIn("整季比分", only_season["note"])

    def test_refresh_saves_window_and_failures_keep_old_file(self):
        bdl = self.schedule.balldontlie
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(bdl, "load_key", return_value=None), patch.object(bdl, "fetch_games") as fetch:
                self.assertIn("未配置", self.schedule.refresh_schedule(self.events, root))
                fetch.assert_not_called()
            with patch.object(bdl, "load_key", return_value="test"), \
                 patch.object(bdl, "fetch_games", return_value=[bdl_game(1, "2026-11-10", "BOS", "MIA", home_team_score=100, visitor_team_score=90)]) as fetch:
                self.assertIn("已保存 1 场", self.schedule.refresh_schedule(self.events, root, date(2026, 11, 11)))
                window = [(date(2026, 10, 12) + timedelta(days=n)).isoformat() for n in range(31)]  # 近 30 天已包含休息天数需要的 6 天
                fetch.assert_called_once_with("test", window)
            saved = self.schedule.load_schedule(root)
            self.assertEqual((saved["dates"], saved["form_from"], len(saved["games"])), (window, "2026-10-12", 1))
            self.assertEqual(saved["games"][0]["home_score"], 100)
            with patch.object(bdl, "load_key", return_value="test"), \
                 patch.object(bdl, "fetch_games", side_effect=bdl.ScheduleError("HTTP 429")):
                self.assertIn("未更新", self.schedule.refresh_schedule(self.events, root))
            self.assertEqual(len(list(root.glob("*/schedule.json"))), 1)

    def test_fetch_pages_with_raw_key_and_stops_on_429(self):
        import httpx
        bdl = self.schedule.balldontlie
        seen = []

        def handler(request):
            seen.append((request.headers["Authorization"], request.url.params.get_list("dates[]"), request.url.params.get("cursor")))
            if request.url.params.get("cursor") is None:
                return httpx.Response(200, json={"data": [{"id": 1}], "meta": {"next_cursor": 7}})
            return httpx.Response(200, json={"data": [{"id": 2}], "meta": {}})

        real = httpx.Client
        with patch.object(bdl.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)):
            self.assertEqual([g["id"] for g in bdl.fetch_games("k", ["2026-11-10", "2026-11-11"])], [1, 2])
        self.assertEqual(seen, [("k", ["2026-11-10", "2026-11-11"], None), ("k", ["2026-11-10", "2026-11-11"], "7")])
        with patch.object(bdl.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(lambda r: httpx.Response(429)), **kw)), \
             patch.object(bdl, "_sleep") as sleep:
            with self.assertRaises(bdl.ScheduleError) as caught:
                bdl.fetch_games("k", ["2026-11-10", "2026-11-11"])
        self.assertIn("已重试 2 次", str(caught.exception))
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [61.0, 61.0])

    def test_429_retries_with_retry_after_then_succeeds(self):
        import httpx
        bdl = self.schedule.balldontlie
        responses = [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json={"data": [{"id": 9}], "meta": {}})]
        calls = []

        def handler(request):
            calls.append(request.url.params.get("cursor"))
            return responses[min(len(calls) - 1, len(responses) - 1)]

        real = httpx.Client
        with patch.object(bdl.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)), \
             patch.object(bdl, "_sleep") as sleep:
            self.assertEqual([g["id"] for g in bdl.fetch_games("k", ["2026-11-10"])], [9])
        self.assertEqual(len(calls), 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [7.0])
