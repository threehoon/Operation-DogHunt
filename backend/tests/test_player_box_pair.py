"""单次 CBS 请求解析两侧终场球员：错场、失败、部分缺失与旧路径隔离回归。"""
import _isolation  # noqa: F401

import json
import tempfile
import unittest
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import patch

import httpx

from app.integrations import previous_box as box

DAL, BKN = "Dallas Mavericks", "Brooklyn Nets"
DAY = date(2026, 12, 16)
BOX_URL = "https://www.cbssports.com/nba/gametracker/boxscore/NBA_20261216_DAL@BKN/"
TITLE = f"<title>{DAL} vs. {BKN} Box Score - December 16, 2026</title>"
STARTERS = ("Starters", "MIN", "PTS", "FG", "3PT", "FT", "REB", "AST", "TO", "STL", "BLK")
KYRIE_VALUES = {"MIN": 20, "PTS": 31, "FG": "10-22", "3PT": "3-8", "FT": "8-8",
                "REB": 5, "AST": 4, "TO": 2, "STL": 1, "BLK": 0}
NEMBHARD_VALUES = {"MIN": 18, "PTS": 8, "FG": "3-7", "3PT": "1-3", "FT": "1-2",
                   "REB": 4, "AST": 5, "TO": 1, "STL": 0, "BLK": 0}
PJ_VALUES = {"MIN": 15, "PTS": 10, "FG": "4-8", "3PT": "2-4", "FT": "0-0",
             "REB": 6, "AST": 2, "TO": 1, "STL": 1, "BLK": 1}
KYRIE = dict(
    player="Kyrie Irving", minutes=20, played=True, player_id="123",
    stats=dict(pts=31, fgm=10, fga=22, fg3m=3, fg3a=8, ftm=8, fta=8, ast=4, tov=2),
)
NEMBHARD = dict(
    player="Andrew Nembhard", minutes=18, played=True, player_id="456",
    stats=dict(pts=8, fgm=3, fga=7, fg3m=1, fg3a=3, ftm=1, fta=2, ast=5, tov=1),
)


def row(values, *, display, player_id, slug):
    cells = [f'<a href="/nba/players/{player_id}/{slug}/">{display}</a>']
    cells += [str(values[column]) for column in STARTERS[1:]]
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


KYRIE_ROW = row(KYRIE_VALUES, display="K. Irving", player_id="123", slug="kyrie-irving")
NEMBHARD_ROW = row(
    NEMBHARD_VALUES, display="A. Nembhard", player_id="456", slug="andrew-nembhard",
)
PJ_ROW = row(PJ_VALUES, display="P. Washington", player_id="789", slug="pj-washington")


def side_html(venue, team_code, rows):
    heads = "".join(f"<th>{heading}</th>" for heading in STARTERS)
    return (f'<div class="FINAL-status" id="player-stats-{venue}">'
            f'<a href="/nba/teams/{team_code}/"></a>'
            f'<table><tr>{heads}</tr>{"".join(rows)}</table></div>')


def box_page(*, away_rows=(KYRIE_ROW,), home_rows=(NEMBHARD_ROW,), title=TITLE,
             away_code="DAL", home_code="BKN"):
    sections = []
    if away_rows is not None:
        sections.append(side_html("away", away_code, away_rows))
    if home_rows is not None:
        sections.append(side_html("home", home_code, home_rows))
    return title + "".join(sections)


@contextmanager
def local_cbs(handler, calls):
    """用本地 MockTransport 走真实 httpx流式读取，记录外层下载次数。"""
    def stream(method, url, **options):
        calls.append((method, str(url), options))

        @contextmanager
        def opened():
            with httpx.Client(
                transport=httpx.MockTransport(handler), trust_env=False,
            ) as client:
                with client.stream(method, url, **options) as response:
                    yield response

        return opened()

    with patch.object(box.httpx, "stream", side_effect=stream):
        yield


class FetchPairTests(unittest.TestCase):
    def test_repeated_starting_table_and_conflicting_copy(self):
        page = box_page()
        table = page[page.index('<table>'):page.index('</table>') + len('</table>')]
        def away(copy):
            return box.minutes(page.replace(table, table + copy), DAY, DAL, BKN, 'away')
        self.assertEqual(away(table.replace('<tr>', '<tr class="expanded">')), [KYRIE])
        self.assertEqual(away(table.replace('>20<', '>21<')), [])
        self.assertEqual(away(table.replace('kyrie-irving', 'karl-irving')), [])

    def test_cbs_codes_and_verified_compound_name(self):
        knicks, wizards = 'New York Knicks', 'Washington Wizards'
        self.assertTrue(box.box_url(DAY, 'New Orleans Pelicans', BKN).endswith('NO@BKN/'))
        code = 'NBA_20261216_NY@WAS'
        self.assertTrue(box.box_url(DAY, knicks, wizards).endswith(code + '/'))
        player = dict(first_name='Karl-Anthony', last_name='Towns', team_abbr='NY', id=123)
        title = TITLE.replace(DAL, knicks).replace(BKN, wizards)
        line = row(KYRIE_VALUES, display='K. Towns', player_id='123', slug='karl-anthony-towns')
        page = box_page(title=title, away_code='NY', home_code='WAS', away_rows=[line])
        def parse(game, star):
            board = json.dumps(dict(abbr=game, game_status=dict(stars_of_the_game=[star])))
            script = f"""var current_game_scoreboard = JSON.parse('{board}'.replace(/&quot;/g, '"'));"""
            return box.minutes(script + page, DAY, knicks, wizards, 'away')
        self.assertEqual(parse(code, player), [dict(KYRIE, player='Karl Anthony Towns')])
        self.assertEqual(parse(code, dict(player, id=456)), [])
        self.assertEqual(parse(code, dict(player, team_abbr='WAS')), [])
        self.assertEqual(parse(code + 'x', player), [])

    def test_compound_name_outside_stars_needs_exact_team_scoring_breakdown(self):
        player = row(dict(KYRIE_VALUES, MIN=6, PTS=6, FG='2-2', FT='1-1', **{'3PT': '1-1'}),
                     display='O. Prosper', player_id='123', slug='olivier-maxence-prosper')
        board = json.dumps(dict(abbr='NBA_20261216_DAL@BKN', game_status=dict(stars_of_the_game=[])))
        prefix = f"""var current_game_scoreboard = JSON.parse('{board}'.replace(/&quot;/g, '"'));"""
        def parse(points=(1, 2, 3), club='DAL', scorer='Olivier-Maxence Prosper'):
            plays = ''.join(f'<tr><td>1:00</td><td><a href="/nba/teams/{club}/"></a></td>'
                            f'<td class="play-item--scoring-gain">+{p}</td>'
                            f'<td>{scorer} makes a shot</td><td>100-80</td></tr>' for p in points)
            return box.minutes(prefix + plays + box_page(away_rows=[player]), DAY, DAL, BKN, 'away')
        self.assertEqual(parse()[0]['player'], 'Olivier Maxence Prosper')
        self.assertEqual(parse((1, 1, 2, 3)), parse())
        self.assertEqual(parse((3, 3)), [])
        self.assertEqual(parse(club='BKN'), [])
        self.assertEqual(parse(club='BKN', scorer='<a href="/nba/teams/DAL/">Olivier-Maxence Prosper</a>'), [])
        self.assertEqual(parse(scorer='<a href="/nba/players/456/other/">Olivier-Maxence Prosper</a>'), [])
        self.assertEqual(parse(scorer='Other Player makes a shot (Olivier-Maxence Prosper assists)'), [])

    def test_scoreless_compound_player_needs_verified_misses_including_blocks(self):
        player = row(dict(KYRIE_VALUES, PTS=0, FG='0-2', FT='0-0', **{'3PT': '0-1'}),
                     display='O. Prosper', player_id='123', slug='olivier-maxence-prosper')
        board = json.dumps(dict(abbr='NBA_20261216_DAL@BKN', game_status=dict(stars_of_the_game=[])))
        prefix = f"""var current_game_scoreboard = JSON.parse('{board}'.replace(/&quot;/g, '"'));"""
        def play(text):
            return (f'<tr><td>1:02</td><td><a href="/nba/teams/DAL/"></a></td>'
                    f'<td></td><td>{text}</td><td></td></tr>')
        base = prefix + box_page(away_rows=[player]) + play('Olivier-Maxence Prosper misses three point shot')
        self.assertEqual(box.minutes(base, DAY, DAL, BKN, 'away'), [])
        complete = base + play("Other Player blocks Olivier-Maxence Prosper's two point shot")
        self.assertEqual(box.minutes(complete, DAY, DAL, BKN, 'away')[0]['stats']['pts'], 0)

    def test_overtime_requires_tied_regulation_and_reconciled_periods(self):
        def proof(home, away, **fields):
            data = dict(abbr='NBA_20261216_DAL@BKN', status='FINAL', homeTeamScore=108, awayTeamScore=105,
                        game_status=dict(quarter='5', homescore={'quarter': home, 'total': '108'},
                                         awayscore={'quarter': away, 'total': '105'}))
            page = f"""var current_game_scoreboard = JSON.parse('{json.dumps(dict(data, **fields))}'.replace());"""
            return box._overtime(page, DAY, DAL, BKN)
        home = {str(n): '25' for n in range(1, 5)}
        away = dict(home)
        self.assertFalse(proof(home, away))
        home['5'], away['5'] = '8', '5'
        self.assertEqual(proof(home, away), {'overtime_score': [108, 105]})
        self.assertFalse(proof(home, away, awayTeamScore=106))
        self.assertFalse(proof(home, away, status='LIVE'))
        self.assertFalse(proof(home, away, abbr='NBA_20261216_BKN@DAL'))
        self.assertFalse(proof(dict(home, **{'1': '24', '5': '9'}), away))

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(box, "CACHE_ROOT", self.root))
        self.enterContext(
            patch.object(box, "remember", side_effect=AssertionError("fetch_pair 不得写盘")),
        )

    def assert_nothing_written(self):
        self.assertEqual(list(self.root.rglob("*")), [])

    def test_one_request_returns_both_sides_from_the_same_final_page(self):
        calls = []
        with local_cbs(lambda _: httpx.Response(200, content=box_page()), calls):
            result = box.fetch_pair(DAY, DAL, BKN)

        self.assertEqual(calls, [("GET", BOX_URL, {"follow_redirects": False, "timeout": 5})])
        self.assertEqual(set(result), {"away", "home"})
        expected = {
            "away": (DAL, [KYRIE]),
            "home": (BKN, [NEMBHARD]),
        }
        for side, (team, players) in expected.items():
            record = result[side]
            self.assertEqual(record["status"], "matched")
            self.assertEqual(record["game_date"], "2026-12-16")
            self.assertEqual(record["away"], DAL)
            self.assertEqual(record["home"], BKN)
            self.assertEqual(record["team"], team)
            self.assertEqual(record["source"], "CBS Sports")
            self.assertTrue(record["single_source"])
            self.assertEqual(record["url"], BOX_URL)
            self.assertEqual(record["players"], players)
            self.assertTrue(
                box._valid(dict(day=DAY, away=DAL, home=BKN, venue=side), record, max_age=None),
            )
        self.assertEqual(result["away"]["fetched_at"], result["home"]["fetched_at"])
        self.assert_nothing_written()

    def test_rate_limit_marks_both_sides_without_parsing_or_writing(self):
        for status in (429, 503):
            with self.subTest(status=status):
                calls = []
                with local_cbs(lambda _, code=status: httpx.Response(code), calls):
                    result = box.fetch_pair(DAY, DAL, BKN)

                self.assertEqual(len(calls), 1)
                self.assertEqual(set(result), {"away", "home"})
                self.assertEqual(result["away"]["status"], f"http_{status}")
                self.assertEqual(result["home"]["status"], f"http_{status}")
                self.assertEqual(result["away"]["team"], DAL)
                self.assertEqual(result["home"]["team"], BKN)
                self.assertEqual(result["away"]["url"], BOX_URL)
                self.assertEqual(result["home"]["url"], BOX_URL)
                self.assert_nothing_written()

    def test_network_error_marks_both_sides(self):
        with patch.object(
            box.httpx, "stream", side_effect=httpx.ReadTimeout("timed out"),
        ) as stream:
            result = box.fetch_pair(DAY, DAL, BKN)

        stream.assert_called_once_with(
            "GET", BOX_URL, follow_redirects=False, timeout=5,
        )
        self.assertEqual(result["away"]["status"], "ReadTimeout")
        self.assertEqual(result["home"]["status"], "ReadTimeout")
        self.assert_nothing_written()

    def test_oversized_download_marks_both_sides_and_writes_nothing(self):
        calls = []
        oversized = b"x" * (box.MAX_BYTES + 1)
        with local_cbs(lambda _: httpx.Response(200, content=oversized), calls):
            result = box.fetch_pair(DAY, DAL, BKN)

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["away"]["status"], "too_large")
        self.assertEqual(result["home"]["status"], "too_large")
        self.assert_nothing_written()

    def test_wrong_game_date_matchup_or_not_final_is_unverified_for_both_sides(self):
        wrong_pages = {
            "wrong date": box_page(
                title=f"<title>{DAL} vs. {BKN} Box Score - December 17, 2026</title>",
            ),
            "swapped matchup": box_page(
                title=f"<title>{BKN} vs. {DAL} Box Score - December 16, 2026</title>",
            ),
            "not final": box_page().replace("FINAL-status", "LIVE-status"),
        }
        for name, page in wrong_pages.items():
            with self.subTest(case=name):
                calls = []
                with local_cbs(lambda _, content=page: httpx.Response(200, content=content), calls):
                    result = box.fetch_pair(DAY, DAL, BKN)

                self.assertEqual(len(calls), 1)
                for side in ("away", "home"):
                    self.assertEqual(result[side]["status"], "unverified", (name, side))
                    self.assertEqual(result[side]["players"], [], (name, side))
                self.assert_nothing_written()

    def test_partial_missing_side_keeps_verified_side_and_does_not_write(self):
        missing_home = box_page(home_rows=None)
        invalid_home = box_page(
            home_rows=(
                row(dict(NEMBHARD_VALUES, MIN=0), display="A. Nembhard",
                    player_id="456", slug="andrew-nembhard"),
            ),
        )
        for name, page in {"missing section": missing_home, "no positive minutes": invalid_home}.items():
            with self.subTest(case=name):
                calls = []
                with local_cbs(lambda _, content=page: httpx.Response(200, content=content), calls):
                    result = box.fetch_pair(DAY, DAL, BKN)

                self.assertEqual(len(calls), 1)
                self.assertEqual(result["away"]["status"], "matched", name)
                self.assertEqual(result["away"]["players"], [KYRIE], name)
                self.assertEqual(result["home"]["status"], "unverified", name)
                self.assertEqual(result["home"]["players"], [], name)
                self.assert_nothing_written()

    def test_live_fetch_and_pair_share_the_same_download_helper(self):
        page = box_page()
        with patch.object(box, "_download_page", return_value=(None, page)) as download, \
                patch.object(box.httpx, "stream", side_effect=AssertionError("不得绕过共享下载")):
            single = box._live_fetch(dict(day=DAY, away=DAL, home=BKN, venue="away"))
            self.assertEqual(download.call_count, 1)
            pair = box.fetch_pair(DAY, DAL, BKN)

        self.assertEqual(download.call_count, 2)
        self.assertEqual([hit.args[0] for hit in download.call_args_list], [BOX_URL, BOX_URL])
        self.assertEqual(single["status"], "matched")
        self.assertEqual(single["players"], [KYRIE])
        self.assertEqual(pair["away"]["players"], [KYRIE])
        self.assertEqual(pair["home"]["players"], [NEMBHARD])
        self.assert_nothing_written()

    def test_parse_exception_isolated_to_one_side_and_next_pair_still_runs(self):
        original = box.minutes
        calls = []

        def sometimes_broken(*args, **kwargs):
            venue = args[4] if len(args) > 4 else kwargs["venue"]
            calls.append(venue)
            if len(calls) == 1:
                raise ValueError("unexpected layout")
            return original(*args, **kwargs)

        requests = []
        page = box_page()
        with local_cbs(lambda _: httpx.Response(200, content=page), requests), \
                patch.object(box, "minutes", side_effect=sometimes_broken):
            broken = box.fetch_pair(DAY, DAL, BKN)
            following = box.fetch_pair(DAY, DAL, BKN)

        self.assertEqual(len(requests), 2)
        self.assertEqual(calls, ["away", "home", "away", "home"])
        self.assertEqual(broken["away"]["status"], "parse_error")
        self.assertEqual(broken["away"]["players"], [])
        self.assertEqual(broken["home"]["status"], "matched")
        self.assertEqual(broken["home"]["players"], [NEMBHARD])
        self.assertEqual(broken["away"]["fetched_at"], broken["home"]["fetched_at"])
        self.assertEqual(following["away"]["status"], "matched")
        self.assertEqual(following["away"]["players"], [KYRIE])
        self.assertEqual(following["home"]["status"], "matched")
        self.assertEqual(following["home"]["players"], [NEMBHARD])
        self.assert_nothing_written()

    def test_live_fetch_parse_exception_returns_failure_without_raising(self):
        requests = []
        page = box_page()
        with local_cbs(lambda _: httpx.Response(200, content=page), requests), \
                patch.object(box, "minutes", side_effect=ValueError("unexpected layout")):
            result = box._live_fetch(dict(day=DAY, away=DAL, home=BKN, venue="away"))

        self.assertEqual(len(requests), 1)
        self.assertEqual(result["status"], "parse_error")
        self.assertEqual(result["team"], DAL)
        self.assert_nothing_written()


class LegacyBoxPathTests(unittest.TestCase):
    def test_existing_fetch_still_reads_one_side_and_reuses_its_cache(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(box, "CACHE_ROOT", root))
        calls = []
        game = dict(day=DAY, away=DAL, home=BKN, venue="away")
        with local_cbs(lambda _: httpx.Response(200, content=box_page()), calls):
            result = box.fetch(game)
            again = box.fetch(game)

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["team"], DAL)
        self.assertEqual(result["players"], [KYRIE])
        self.assertNotIn("cached", result)
        self.assertEqual(again, dict(result, cached=True))
        self.assertEqual(len(list(root.rglob("*.json"))), 1)

    def test_live_fetch_still_passes_requested_players_to_the_parser(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(box, "CACHE_ROOT", root))
        calls = []
        page = box_page(away_rows=(KYRIE_ROW, PJ_ROW))
        game = dict(day=DAY, away=DAL, home=BKN, venue="away", players=["Kyrie Irving"])
        with local_cbs(lambda _: httpx.Response(200, content=page), calls):
            result = box.fetch(game)

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["players"], [KYRIE])


if __name__ == "__main__":
    unittest.main()
