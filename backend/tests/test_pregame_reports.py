"""固定比赛资料的离线回归，禁止访问外部服务。"""
import _isolation  # noqa: F401
import json
import unittest
import tempfile
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from app.core.config import Settings
from app.integrations import nba_report as report, previous_box as box
from app.schemas.chat import ChatRequest
from app.services.chat import service
from app.services.odds import injuries
from app.schemas.odds import OddsBoard, OddsEvent

DAL, PHI, BKN = (report.TEAM_BY_ABBR[c] for c in ("DAL", "PHI", "BKN"))
GAME = ("2026-12-17", DAL, PHI)
ROWS = [
    ("12/17/2026", "", "DAL@PHI", DAL, "", "", "NOT YET SUBMITTED"),
    ("", "", "", PHI, "Brown, Jaylen", "Questionable", ""),
    ("", "", "", "Injury Report:", "", "", ""),
    ("", "", "", "", "Wade, Dean", "Questionable", ""),
    ("", "", "BKN@BOS", BKN, "Other, Player", "Out", ""),
]
DAY = date(2026, 12, 16)
LINE = '<tr><td><a href="/nba/players/123/kyrie-irving/">K. Irving</a></td><td>20</td><td>31</td></tr>'
PAGE = (f'<title>{DAL} vs. {BKN} Box Score - December 16, 2026</title>'
        '<div class="FINAL-status" id="player-stats-away"><a href="/nba/teams/DAL/"></a>'
        '<table><tr><th>Starters</th><th>MIN</th><th>PTS</th></tr>' + LINE + '</table></div>')

STARTERS = ("Starters", "MIN", "PTS", "FG", "3PT", "FT", "REB", "AST", "TO", "STL", "BLK")
GOOD_VALUES = {"MIN": 20, "PTS": 31, "FG": "10-22", "3PT": "3-8", "FT": "8-8",
               "REB": 5, "AST": 4, "TO": 2, "STL": 1, "BLK": 0}
GOOD_STATS = dict(pts=31, fgm=10, fga=22, fg3m=3, fg3a=8, ftm=8, fta=8, ast=4, tov=2)
BOX_TITLE = f'<title>{DAL} vs. {BKN} Box Score - December 16, 2026</title>'


def box_row(header, values, name="K. Irving", pid="123", slug="kyrie-irving"):
    cells = [f'<a href="/nba/players/{pid}/{slug}/">{name}</a>']
    cells += [str(values[column]) for column in header[1:]]
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def box_page(header, *rows, title=BOX_TITLE, team="DAL", venue="away"):
    heads = "".join(f"<th>{heading}</th>" for heading in header)
    return (f'{title}<div class="FINAL-status" id="player-stats-{venue}">'
            f'<a href="/nba/teams/{team}/"></a><table><tr>{heads}</tr>{"".join(rows)}</table></div>')


def data():
    team = dict(team=DAL)
    return dict(events=[dict(id="x", home_team=PHI, away_team=DAL, commence_time="2026-12-18T00:10:00Z")],
                analysis={"x": {}}, schedule_rest={"events": {"x": dict(
                    listed_in_schedule=True, status="available",
                    away=dict(**team, previous_game=dict(date=DAY.isoformat(), opponent=BKN, venue="away")))}},
                team_form={"events": {"x": dict(away=dict(**team, last_game=DAY.isoformat()))}},
                injuries={"events": {"x": dict(away=dict(**team, players=[dict(player="Kyrie Irving", status="Out")]),
                    home=dict(team=PHI, players=[dict(player="Jaylen Brown", status="Out")]))}})


class OfficialTests(unittest.TestCase):
    def test_report_day_and_midnight_window(self):
        at = datetime(2026, 12, 17, 0, 30, tzinfo=report.ET)
        choices = report.editions(at)
        self.assertEqual(len(choices), 2)
        self.assertTrue(report.report_url(choices[0]).endswith("2026-12-16_11_30PM.pdf"))
        with patch.object(report, "PdfReader") as reader:
            reader.return_value.pages = [unittest.mock.Mock()]
            reader.return_value.pages[0].extract_text.return_value = "Injury Report: 12/16/26 11:15 PM Page 1 of 1 body"
            with self.assertRaisesRegex(ValueError, "edition"):
                list(report._rows(b"", choices[0]))

    def test_same_game_and_submitted_team_only(self):
        teams = report.matchup(ROWS, *GAME)
        self.assertFalse(teams[DAL]["submitted"])
        self.assertEqual([p["player"] for p in teams[PHI]["players"]], ["Jaylen Brown", "Dean Wade"])
        local = data()["injuries"]["events"]["x"]
        self.assertEqual(report.differences(local, teams),
                         [dict(team=PHI, player="Jaylen Brown", local="Out", reported="Questionable")])

    def test_bad_date_reversed_venue_duplicate_or_incomplete(self):
        self.assertIsNone(report.matchup(ROWS, "2026-12-16", DAL, PHI))
        self.assertIsNone(report.matchup(ROWS, GAME[0], PHI, DAL))
        self.assertIsNone(report.matchup(ROWS + ROWS, *GAME))
        self.assertIsNone(report.matchup(ROWS[:1], *GAME))
        self.assertIsNone(report.matchup([ROWS[0], ROWS[1][:5]+("unexpected", "")], *GAME))

    def test_finished_game_never_uses_later_evidence(self):
        with patch.object(report.httpx, "Client") as client:
            game = data()["events"][0]
            result = report.fetch(game, datetime.fromisoformat(game["commence_time"]))
            self.assertEqual(result["status"], "outside_window")
            client.assert_not_called()


class PreviousTests(unittest.TestCase):
    def test_authoritative_same_fixture_only(self):
        fixture, = box.fixtures(data())
        self.assertTrue(box.box_url(DAY, DAL, BKN).endswith("/NBA_20261216_DAL@BKN/"))
        self.assertEqual(box.minutes(PAGE, **fixture), [dict(player="Kyrie Irving", minutes=20, played=True)])
        self.assertEqual(box.minutes(PAGE.replace(LINE, LINE*2), **fixture), [])
        for page in (PAGE.replace("FINAL-status", "live"), PAGE.replace("16,", "15,"),
                     PAGE.replace("/DAL/", "/BKN/"), PAGE.replace(">20<", ">0<"),
                     PAGE.replace(">MIN<", ">PTS<"), PAGE.replace("kyrie-", "other-"),
                     PAGE.replace(LINE, LINE+LINE.replace("123", "456")),
                     PAGE.replace(LINE, LINE+LINE.replace(">20<", ">22<"))):
            self.assertEqual(box.minutes(page, **fixture), [])

    def test_complete_box_score_attaches_player_id_and_stats(self):
        fixture, = box.fixtures(data())
        header = ("Starters", "MIN", "PTS", "FG", "FG%", "3PT", "3PT%", "FT", "FT%", "REB", "AST", "TO")
        values = {**GOOD_VALUES, "FG%": "45.5%", "3PT%": "37.5%", "FT%": "100.0%"}
        expected = [dict(player="Kyrie Irving", minutes=20, played=True, player_id="123", stats=GOOD_STATS)]
        self.assertEqual(box.minutes(box_page(header, box_row(header, values)), **fixture), expected)
        # 表头顺序变化仍按列名对齐，不按固定列号取数。
        reordered = ("Bench", "TO", "FT", "3PT", "MIN", "AST", "FG", "PTS")
        self.assertEqual(box.minutes(box_page(reordered, box_row(reordered, values)), **fixture), expected)
        zero = ("Starters", "MIN", "PTS", "FG", "3PT", "FT", "AST", "TO")
        zeros = {"MIN": 3, "PTS": 0, "FG": "0-0", "3PT": "0-0", "FT": "0-0", "AST": 1, "TO": 1}
        self.assertEqual(box.minutes(box_page(zero, box_row(zero, zeros)), **fixture),
                         [dict(player="Kyrie Irving", minutes=3, played=True, player_id="123",
                               stats=dict(pts=0, fgm=0, fga=0, fg3m=0, fg3a=0, ftm=0, fta=0, ast=1, tov=1))])

    def test_common_scoring_aliases_and_split_columns(self):
        fixture, = box.fixtures(data())
        expected = [dict(player="Kyrie Irving", minutes=20, played=True, player_id="123",
                         stats=dict(pts=17, fgm=6, fga=12, fg3m=1, fg3a=4, ftm=4, fta=5, ast=3, tov=1))]
        cases = [
            (("Starters", "MIN", "PT", "FG", "3FG", "FT", "ASSIST", "TOV"),
             {"MIN": 20, "PT": 17, "FG": "6-12", "3FG": "1-4", "FT": "4-5", "ASSIST": 3, "TOV": 1}),
            (("Starters", "MIN", "PTS", "FG", "3FGM-A", "FT", "AST", "TO"),
             {"MIN": 20, "PTS": 17, "FG": "6-12", "3FGM-A": "1-4", "FT": "4-5", "AST": 3, "TO": 1}),
            (("Starters", "MIN", "PTS", "FG", "3P", "FT", "AST", "TO"),
             {"MIN": 20, "PTS": 17, "FG": "6/12", "3P": "1/4", "FT": "4/5", "AST": 3, "TO": 1}),
            (("Starters", "MIN", "PTS", "FGM", "FGA", "3FGM", "3FGA", "FTM", "FTA", "AST", "TO"),
             {"MIN": 20, "PTS": 17, "FGM": 6, "FGA": 12, "3FGM": 1, "3FGA": 4, "FTM": 4, "FTA": 5, "AST": 3, "TO": 1}),
            (("Starters", "MIN", "PTS", "FGM", "FGA", "3PM", "3PA", "FTM", "FTA", "AST", "TOV"),
             {"MIN": 20, "PTS": 17, "FGM": 6, "FGA": 12, "3PM": 1, "3PA": 4, "FTM": 4, "FTA": 5, "AST": 3, "TOV": 1}),
            (("Starters", "MIN", "PTS", "FG", "3FG-A", "FT", "AST", "TO"),
             {"MIN": 20, "PTS": 17, "FG": "6-12", "3FG-A": "1-4", "FT": "4-5", "AST": 3, "TO": 1}),
            (("Starters", "MIN", "PTS", "FG", "3PT-A", "FT", "AST", "TO"),
             {"MIN": 20, "PTS": 17, "FG": "6-12", "3PT-A": "1-4", "FT": "4-5", "AST": 3, "TO": 1}),
        ]
        for header, values in cases:
            self.assertEqual(box.minutes(box_page(header, box_row(header, values)), **fixture), expected, header)

    def test_incomplete_or_inconsistent_stats_leave_minutes_only(self):
        fixture, = box.fixtures(data())
        base = [dict(player="Kyrie Irving", minutes=20, played=True)]
        without_to = tuple(h for h in STARTERS if h != "TO")
        percent_only = ("Starters", "MIN", "PTS", "FG%", "3PT", "FT", "AST", "TO")
        ambiguous = ("Starters", "MIN", "PTS", "FG", "FGM", "FGA", "3PT", "FT", "AST", "TO")
        duplicate = ("Starters", "MIN", "PTS", "PT", "FG", "3PT", "FT", "AST", "TO")
        pages = [
            box_page(without_to, box_row(without_to, GOOD_VALUES)),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "TO": "-"})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "FG": "10/"})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "PTS": 30})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "FG": "11-10", "PTS": 22})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "FG": "5-10", "3PT": "4-2", "PTS": 14})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "FG": "3-10", "3PT": "4-8", "PTS": 10})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "FG": "3-6", "3PT": "2-7", "PTS": 8})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "FG": "6-12", "3PT": "1-8", "PTS": 17})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "FG": "0-1", "3PT": "0-0", "FT": "2-1", "PTS": 2})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "TO": "-1"})),
            box_page(STARTERS, box_row(STARTERS, {**GOOD_VALUES, "PTS": "31.0"})),
            box_page(percent_only, box_row(percent_only, {"MIN": 20, "PTS": 31, "FG%": "45.5%",
                                                           "3PT": "3-8", "FT": "8-8", "AST": 4, "TO": 2})),
            box_page(ambiguous, box_row(ambiguous, {**GOOD_VALUES, "FGM": 10, "FGA": 22})),
            box_page(duplicate, '<tr><td><a href="/nba/players/123/kyrie-irving/">K. Irving</a></td>'
                                '<td>20</td><td>31</td><td>31</td><td>10-22</td><td>3-8</td>'
                                '<td>8-8</td><td>4</td><td>2</td></tr>'),
        ]
        for page in pages:
            self.assertEqual(box.minutes(page, **fixture), base)

    def test_two_initials_must_match_the_link_and_surname(self):
        fixture, = box.fixtures(data())
        for slug, label, expected in (("pj-washington", "P.J. Washington", "PJ Washington"),
                                      ("rj-barrett", "RJ Barrett", "RJ Barrett"),
                                      ("r-j-barrett", "R.J. Barrett", "RJ Barrett"),
                                      ("rj-barrett", "R.J. Barrett", "RJ Barrett")):
            with self.subTest(slug=slug, label=label):
                row = box_row(STARTERS, GOOD_VALUES, name=label, slug=slug)
                self.assertEqual(box.minutes(box_page(STARTERS, row), **fixture), [
                    dict(player=expected, minutes=20, played=True, player_id="123", stats=GOOD_STATS)])
        for label in ("R.K. Barrett", "R.J. Barry", "R.J. Barrett Jr."):
            row = box_row(STARTERS, GOOD_VALUES, name=label, slug="rj-barrett")
            self.assertEqual(box.minutes(box_page(STARTERS, row), **fixture), [])
        rows = [box_row(STARTERS, GOOD_VALUES, name="RJ Barrett", pid=pid, slug=slug)
                for pid, slug in (("123", "rj-barrett"), ("456", "r-j-barrett"))]
        self.assertEqual(box.minutes(box_page(STARTERS, *rows), **fixture), [])

    def test_multiple_rows_or_player_id_collisions_are_rejected(self):
        fixture, = box.fixtures(data())
        good = box_row(STARTERS, GOOD_VALUES)
        other = box_row(STARTERS, GOOD_VALUES, name="A. Nembhard", pid="789", slug="andrew-nembhard")
        same_id_other_name = box_row(STARTERS, GOOD_VALUES, name="A. Nembhard", pid="123", slug="andrew-nembhard")
        shared_id_other_name = box_row(STARTERS, GOOD_VALUES, name="A. Nembhard", pid="456", slug="andrew-nembhard")
        conflict = box_page(STARTERS, good,
                            box_row(STARTERS, GOOD_VALUES, pid="456"),
                            other)
        self.assertEqual(box.minutes(conflict, **fixture),
                         [dict(player="Andrew Nembhard", minutes=20, played=True, player_id="789", stats=GOOD_STATS)])
        self.assertEqual(box.minutes(box_page(STARTERS, good, same_id_other_name), **fixture), [])
        self.assertEqual(box.minutes(box_page(STARTERS, good, box_row(STARTERS, GOOD_VALUES, pid="456"),
                                             shared_id_other_name), **fixture), [])
        zero_minute = box_row(STARTERS, {**GOOD_VALUES, "MIN": 0})
        self.assertEqual(box.minutes(box_page(STARTERS, zero_minute, good), **fixture), [])

    def test_unresolved_schedule_skips_request(self):
        payload = data()
        for day in ("2026-12-10", "bad", "2026-12-17"):
            payload["team_form"]["events"]["x"]["away"]["last_game"] = day
            self.assertFalse(box.fixtures(payload))
            payload["schedule_rest"]["events"]["x"]["away"]["previous_game"]["date"] = day
            if day != "2026-12-10":
                self.assertFalse(box.fixtures(payload))


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cfg = Settings(_env_file=None, web_search_provider="tavily", web_search_api_key="test",
                            chat_analyst_pass=True)
        self.payload = data()
        self.req = ChatRequest(messages=[dict(role="user", content="核对上一场是否登场")],
                               odds_selection=dict(event_id="x", bookmaker_key="test"))
        self.clock = self.enterContext(patch.object(service, "datetime", wraps=datetime))
        self.clock.now.return_value = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
        self.nba = self.enterContext(patch.object(report, "fetch", return_value=dict(
            status="matched", teams=report.matchup(ROWS, *GAME))))
        self.cbs = self.enterContext(patch.object(box, "fetch", return_value=dict(
            status="matched", single_source=True, players=box.minutes(PAGE, **box.fixtures(data())[0]))))

    async def test_independent_checks_and_local_preserved(self):
        checks = await service._pregame_checks(self.req, self.cfg, self.payload)
        self.assertEqual(checks["official_report"]["changes"][0]["reported"], "Questionable")
        self.assertTrue(checks["previous_boxes"][0]["single_source"])
        self.assertEqual(self.payload, data())
        self.nba.side_effect = TimeoutError()
        degraded = await service._pregame_checks(self.req, self.cfg, self.payload)
        self.assertEqual(degraded["official_report"]["status"], "unavailable")
        self.assertEqual(degraded["previous_boxes"], checks["previous_boxes"])

    async def test_general_analysis_also_checks_previous_minutes(self):
        self.req.messages[0].content = "帮我分析一下这一场比赛\n\n本次选场：开拓者 vs 黄蜂"
        checks = await service._pregame_checks(self.req, self.cfg, self.payload)
        self.assertTrue(checks["previous_boxes"][0]["players"])
        self.cbs.assert_called_once()
        self.cbs.reset_mock()
        self.req.messages[0].content = "仅解释让分是什么意思"
        await service._pregame_checks(self.req, self.cfg, self.payload)
        self.req.messages[0].content = "不联网，分析一下这场"
        self.assertFalse(await service._pregame_checks(self.req, self.cfg, self.payload))
        self.cbs.assert_not_called()

    async def test_offline_unselected_invalid_or_started(self):
        self.req.messages[0].content = "不联网，分析伤病"
        self.assertFalse(await service._pregame_checks(self.req, self.cfg, self.payload))
        self.req.messages[0].content = "核对出场"
        self.assertFalse(await service._pregame_checks(self.req.model_copy(update={"odds_selection": None}),
                                                      self.cfg, self.payload))
        for tip in ("invalid", None, (self.clock.now.return_value - timedelta(hours=1)).isoformat()):
            self.payload["events"][0]["commence_time"] = tip
            self.assertFalse(await service._pregame_checks(self.req, self.cfg, self.payload))
        self.nba.assert_not_called()
        self.cbs.assert_not_called()


class PrimaryInjuryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        tip = self.now + timedelta(hours=4)
        event = dict(data()["events"][0], commence_time=tip.isoformat(),
                     bookmakers=[dict(key="test", title="Test", markets=[])])
        self.event = OddsEvent(**event)
        self.report = dict(status="matched", matchup="DAL@PHI", teams=report.matchup(ROWS, *GAME),
                           published_at=(self.now-timedelta(minutes=12)).isoformat(), fetched_at=self.now.isoformat(),
                           game_date=tip.astimezone(report.ET).date().isoformat())
        self.backup = dict(fetched_at=self.now.isoformat(), provider="DunkAPI", teams={
            DAL: [dict(player="Kyrie Irving", status="Day-To-Day")], PHI: [dict(player="Jaylen Brown", status="Out")]})
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_cbs_needs_no_injury_roster(self):
        payload = data()
        del payload["injuries"]
        fixture, = box.fixtures(payload)
        self.assertEqual(box.minutes(PAGE, **fixture), [dict(player="Kyrie Irving", minutes=20, played=True)])

    def test_only_matched_final_minutes_cached_for_same_side_and_day(self):
        day = self.now.date()-timedelta(days=1)
        game = dict(day=day, away=DAL, home=BKN, venue="away")
        result = dict(status="matched", away=DAL, home=BKN, team=DAL, game_date=day.isoformat(),
                      single_source=True, source="CBS Sports", url=box.box_url(day, DAL, BKN),
                      fetched_at=self.now.isoformat(), players=[dict(player="Kyrie Irving", minutes=20, played=True)])
        self.enterContext(patch.object(box, "CACHE_ROOT", self.root))
        for changes in (dict(team=PHI), dict(status="unverified"), dict(players=[]),
                        dict(fetched_at=(self.now-timedelta(hours=25)).isoformat()),
                        dict(fetched_at=(self.now+timedelta(hours=1)).isoformat()),
                        dict(players=[dict(player="Kyrie Irving", minutes=0, played=True)])):
            box.remember(game, dict(result, **changes))
        self.assertFalse(list(self.root.rglob("*.json")))
        with patch.object(box, "_live_fetch", return_value=result) as live:
            self.assertEqual(box.fetch(game), result)
            self.assertEqual(box.fetch(game), dict(result, cached=True))
            live.assert_called_once()
            live.return_value = {"status": "unverified"}
            for different in (dict(game, venue="home"), dict(game, day=DAY+timedelta(days=400))):
                self.assertEqual(box.fetch(different)["status"], "unverified")
            self.assertEqual(live.call_count, 3)

    def test_historical_uses_cutoff_cache_without_network(self):
        game = dict(day=DAY, away=DAL, home=BKN, venue="away")
        t1 = datetime(2026, 12, 17, 5, tzinfo=timezone.utc)
        t2 = t1 + timedelta(minutes=2)
        base = dict(status="matched", game_date=DAY.isoformat(), away=DAL, home=BKN, team=DAL,
                    source="CBS Sports", single_source=True, url=box.box_url(DAY, DAL, BKN))
        old_player = dict(player="Kyrie Irving", minutes=20, played=True)
        new_player = dict(player="Kyrie Irving", minutes=24, played=True, player_id="123", stats=dict(GOOD_STATS))
        old = dict(base, fetched_at=t1.isoformat(), players=[old_player])
        new = dict(base, fetched_at=t2.isoformat(), players=[new_player])
        wrong = dict(base, team=PHI, fetched_at=(t2+timedelta(hours=3)).isoformat(), players=[dict(new_player, minutes=25)])
        bad_stats = dict(base, fetched_at=(t2+timedelta(hours=4)).isoformat(),
                         players=[dict(new_player, stats=dict(GOOD_STATS, pts=99))])
        future = dict(base, fetched_at=(t2+timedelta(days=40)).isoformat(), players=[dict(new_player, minutes=26)])
        folder = self.root / f"{DAY:%Y%m%d}_DAL_BKN_away"
        folder.mkdir()
        for name, record in (("a-old.json", old), ("b-new.json", new), ("c-wrong.json", wrong),
                             ("d-bad.json", bad_stats), ("e-future.json", future)):
            (folder / name).write_text(json.dumps(record), encoding="utf-8")
        (folder / "broken.json").write_text("{", encoding="utf-8")
        self.enterContext(patch.object(box, "CACHE_ROOT", self.root))
        with patch.object(box, "_live_fetch", side_effect=AssertionError("historical 不应联网")) as live:
            self.assertEqual(box.historical(game, t1), old)
            self.assertEqual(box.historical(game, t1+timedelta(minutes=1)), old)
            self.assertEqual(box.historical(game, t2), new)
            self.assertEqual(box.historical(game, t2+timedelta(hours=5)), new)
            self.assertEqual(box.historical(game, t2+timedelta(days=30)), new)
            self.assertIsNone(box.historical(game, t1-timedelta(seconds=1)))
            self.assertIsNone(box.historical(dict(game, venue="home"), t2+timedelta(hours=5)))
            live.assert_not_called()

    def test_online_cache_reuse_remains_limited_to_24_hours(self):
        now = datetime.now(timezone.utc)
        old_stamp = now - timedelta(hours=25)
        old_day = old_stamp.date()
        game = dict(day=old_day, away=DAL, home=BKN, venue="away")
        players = [dict(player="Kyrie Irving", minutes=20, played=True)]
        bad_day = dict(status="matched", away=DAL, home=BKN, team=DAL, game_date=old_day.isoformat(),
                       single_source=True, source="CBS Sports", url=box.box_url(old_day, DAL, BKN), players=players)
        stale = dict(bad_day, fetched_at=old_stamp.isoformat())
        folder = self.root / f"{old_day:%Y%m%d}_DAL_BKN_away"
        folder.mkdir()
        (folder / "stale.json").write_text(json.dumps(stale), encoding="utf-8")
        self.enterContext(patch.object(box, "CACHE_ROOT", self.root))
        live_result = dict(bad_day, fetched_at=now.isoformat(), players=[dict(players[0], minutes=22)])
        with patch.object(box, "_live_fetch", return_value=live_result) as live:
            self.assertEqual(box.historical(game, now), stale)
            self.assertEqual(box.fetch(game), live_result)
            live.assert_called_once()
        recent_root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        recent_stamp = now - timedelta(hours=23)
        recent_day = recent_stamp.date()
        recent_game = dict(day=recent_day, away=DAL, home=BKN, venue="away")
        recent = dict(bad_day, game_date=recent_day.isoformat(), fetched_at=recent_stamp.isoformat(),
                      url=box.box_url(recent_day, DAL, BKN))
        recent_folder = recent_root / f"{recent_day:%Y%m%d}_DAL_BKN_away"
        recent_folder.mkdir()
        (recent_folder / "recent.json").write_text(json.dumps(recent), encoding="utf-8")
        with patch.object(box, "CACHE_ROOT", recent_root), \
                patch.object(box, "_live_fetch", side_effect=AssertionError("24 小时内应复用缓存")) as fetch:
            self.assertEqual(box.fetch(recent_game), dict(recent, cached=True))
            fetch.assert_not_called()

    def test_stats_cache_whitelist_and_validation(self):
        self.enterContext(patch.object(box, "CACHE_ROOT", self.root))
        now = datetime.now(timezone.utc)
        day = now.date() - timedelta(days=1)
        game = dict(day=day, away=DAL, home=BKN, venue="away")
        base = dict(status="matched", away=DAL, home=BKN, team=DAL, game_date=day.isoformat(),
                    single_source=True, source="CBS Sports", url=box.box_url(day, DAL, BKN), fetched_at=now.isoformat())
        player = dict(player="Kyrie Irving", minutes=20, played=True, player_id="123", stats=dict(GOOD_STATS))
        def record(players=None, **changes):
            return dict(base, players=[dict(player)] if players is None else players, **changes)
        with_extra = record(note="raw", raw_page="<html></html>")
        with_extra["players"][0]["note"] = "drop"
        box.remember(game, with_extra)
        files = list(self.root.rglob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text(encoding="utf-8")), record())
        def replace_player(**changes):
            return record([dict(player, **changes)])
        def missing_stats_key(key):
            stats = dict(GOOD_STATS)
            del stats[key]
            return replace_player(stats=stats)
        bad = [
            replace_player(stats=None),
            record([{k: v for k, v in player.items() if k != "stats"}]),
            record([{k: v for k, v in player.items() if k != "player_id"}]),
            replace_player(player_id=123),
            replace_player(player_id="12a"),
            replace_player(stats=dict(GOOD_STATS, extra=1)),
            replace_player(stats=dict(GOOD_STATS, tov=True)),
            replace_player(stats=dict(GOOD_STATS, tov=-1)),
            replace_player(stats=dict(GOOD_STATS, pts=30)),
            replace_player(stats=dict(GOOD_STATS, fga=5)),
            replace_player(stats=dict(GOOD_STATS, fg3a=2)),
            replace_player(stats=dict(GOOD_STATS, fta=7)),
            record([dict(player), dict(player, player="Andrew Nembhard")]),
        ] + [missing_stats_key(key) for key in GOOD_STATS]
        for result in bad:
            box.remember(game, result)
        self.assertEqual(len(list(self.root.rglob("*.json"))), 1)

    def test_no_cross_date_leak_and_wrapped_reason(self):
        previous = [("12/16/2026", "", "DAL@BKN", DAL, "Irving, Kyrie", "Available", "Left Thumb"),
                    ("", "", "", "", "", "", "Splint"), ("", "", "", BKN, "Other, Man", "Out", "Knee")]
        rows = previous + ROWS
        self.assertEqual(report.matchup(rows, *GAME)[DAL]["players"], [])
        prior, = report._prior(rows, DAY+timedelta(days=1), (DAL, PHI))
        self.assertEqual(prior["players"][0]["reason"], "Left Thumb Splint")
        self.assertEqual(prior["matchup"], "DAL@BKN")

    def test_primary_overrides_backup_partial_stays_unsubmitted(self):
        record = injuries.primary_record({"x": self.report}, self.backup)
        result = injuries.injury_context(record, [self.event], self.now)
        sides = result["events"]["x"]
        self.assertEqual(sides["home"]["players"][0]["status"], "Questionable")
        self.assertNotIn("backup", sides["home"])
        self.assertFalse(sides["away"]["listed"])
        self.assertEqual(sides["away"]["players"], [])
        self.assertEqual(sides["away"]["backup"]["provider"], "DunkAPI")
        self.assertEqual(result["backup_events"], ["x"])

    def test_wrong_fixture_future_or_expired_cache(self):
        for patch_data in (dict(game_date="2000-01-01"), dict(matchup="PHI@DAL"),
                           dict(fetched_at=(self.now+timedelta(hours=1)).isoformat()),
                           dict(published_at=(self.now-timedelta(hours=13)).isoformat())):
            self.assertFalse(injuries.current(dict(self.report, **patch_data), self.event, self.now))

    def test_full_board_does_not_fetch_backup_and_cache_survives_network_loss(self):
        self.report["teams"][DAL] = dict(submitted=True, players=[dict(player="Kyrie Irving", status="Available")])
        with patch.object(report, "fetch_many", side_effect=[[self.report], [dict(status="unavailable")]]), \
                patch.object(injuries, "refresh_injuries") as fallback:
            for _ in range(2):
                self.assertIn("双方已提交 1 场", injuries.refresh_sources([self.event], self.root))
            fallback.assert_not_called()
        self.assertEqual(injuries.load_reports([self.event], datetime.now(timezone.utc), self.root)["x"], self.report)

    def test_backup_only_when_needed_and_enabled(self):
        with patch.object(report, "fetch_many", return_value=[self.report]), \
                patch.object(injuries, "refresh_injuries", return_value="已保存") as fallback, \
                patch.object(injuries, "get_settings") as settings:
            settings.return_value.injury_fallback = False
            self.assertIn("备用关闭", injuries.refresh_sources([self.event], self.root))
            fallback.assert_not_called()
            settings.return_value.injury_fallback = True
            self.assertIn("备用：已保存", injuries.refresh_sources([self.event], self.root))
            fallback.assert_called_once()

    async def test_real_card_created_after_official_check_without_dunk(self):
        cfg = Settings(_env_file=None, web_search_provider="tavily", web_search_api_key="test",
                       chat_analyst_pass=True, injury_fallback=False)
        req = ChatRequest(messages=[dict(role="user", content="核对伤病")],
                          odds_selection=dict(event_id="x", bookmaker_key="test"))
        board = OddsBoard(status="available", events=[self.event], message="", fetched_at=self.now.isoformat())
        self.enterContext(patch.object(service, "read_board", return_value=board))
        for name in ("load_history", "load_team_stats", "load_season", "load_schedule", "load_injuries"):
            self.enterContext(patch.object(service, name, return_value=None))
        self.enterContext(patch.object(service, "load_reports", return_value={}))
        self.enterContext(patch.object(report, "fetch", return_value=self.report))
        _, _, summary, cards, payload = await service._build(req, cfg)
        service.load_injuries.assert_not_called()
        self.assertEqual(summary["sources"]["injury_fallback"], dict(enabled=False, used=False))
        self.assertEqual(payload["injuries"]["provider"], "NBA")
        self.assertIn("尚未提交", str(cards["x"]["disclosures"]))
        self.assertIn("Jaylen Brown", str(cards["x"]["disclosures"]))
        self.assertNotIn("DunkAPI", str(cards))
        self.report["teams"][DAL] = dict(submitted=True, players=[dict(player="Kyrie Irving", status="Available")])
        _, _, _, cards, _ = await service._build(req, cfg.model_copy(update={"injury_fallback": True}))
        service.load_injuries.assert_not_called()
        self.assertNotIn("Kyrie Irving", str(cards["x"]["disclosures"]))
