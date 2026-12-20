import _isolation  # noqa: F401

from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import httpx

from app.integrations import player_history, previous_box as box
from app.services.chat import player_form
from app.services.odds import season
from app.tasks import player_daily as collect

AWAY, HOME = 'Washington Wizards', 'Brooklyn Nets'


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / 'cache'
        self.enterContext(patch.object(box, 'CACHE_ROOT', self.root))
        self.now = datetime(2025, 12, 20, 14, tzinfo=UTC)
        clock = self.enterContext(patch.object(box, 'datetime', wraps=datetime))
        clock.now.side_effect = lambda tz: self.now.astimezone(tz)
        self.day = self.now.astimezone(collect.ET).date() - timedelta(days=1)
        self.game = dict(id=1, date=str(self.day), home=HOME, away=AWAY, status='Final',
                         home_score=100, away_score=90)
        self.snapshot = dict(season=season.season_start_year(self.day), provider='BALLDONTLIE',
                             season_type='regular', fetched_at=self.now.isoformat(), games=[self.game])
        self.enterContext(patch.object(season, 'load_season', return_value=self.snapshot))
        self.refresh = self.enterContext(patch.object(season, 'refresh_season', return_value='已刷新'))
        self.fetch = self.enterContext(patch.object(box, 'fetch_pair', side_effect=self.pair, create=True))
        self.enterContext(patch.object(collect, '_now', side_effect=lambda: self.now))
        self.stop = Event()
        self.wait = self.enterContext(patch.object(self.stop, 'wait', return_value=False))

    def pair(self, day, away, home):
        result = {}
        for i, (side, team) in enumerate([('home', home), ('away', away)]):
            made = 10 - i
            stats = dict(pts=2*made, fgm=made, fga=14, fg3m=0, fg3a=2, ftm=0, fta=0, ast=4, tov=2)
            players = [dict(player=f'Guard {i}{j}', player_id=str(10*i+j+1), minutes=48, played=True,
                            stats=stats) for j in range(5)]
            result[side] = dict(game_date=str(day), away=away, home=home, team=team, status='matched',
                                url=box.box_url(day, away, home), source='CBS Sports', single_source=True,
                                players=players, fetched_at=self.now.isoformat())
        return result

    def batch(self, **kwargs):
        return collect.run(apply=True, stop=self.stop, **kwargs)

    def test_default_read_only_and_final_filter(self):
        self.snapshot['games'] += [dict(self.game), None, dict(self.game, id=2, status='Q4'),
            dict(self.game, id=3, away_score=True), dict(self.game, id=4, home='Brooklyn'),
            dict(self.game, id=5, date='bad'), dict(self.game, id=6, postseason=True)]
        report = collect.run()
        self.assertEqual((report['finals'], report['missing_sides']), (1, 2))
        self.assertFalse(self.root.exists())
        self.refresh.assert_not_called()
        self.fetch.assert_not_called()

    def slate(self):
        day = self.day + timedelta(days=1)
        row = dict(id=200, date=str(day), home=HOME, away=AWAY, status=(self.now+timedelta(hours=2)).isoformat())
        record = dict(provider='BALLDONTLIE', dates=[str(day)], games=[row],
                      fetched_at=(self.now-timedelta(minutes=2)).isoformat())
        self.enterContext(patch.object(collect.schedule, 'load_schedule', return_value=record))
        return day, record

    def test_slate_deduplicates_and_skips_other_teams_and_same_day(self):
        day, record = self.slate()
        self.snapshot['games'] = [dict(self.game, id=i+1, date=str(self.day-timedelta(days=i))) for i in range(11)]
        self.snapshot['games'].extend([dict(self.game, id=60, date=str(day)),
            dict(self.game, id=61, home='Boston Celtics', away='Miami Heat')])
        check = collect.run(slate=day, last=5)
        self.assertEqual(check['pending_games'], 5)
        self.assertEqual(set(check['teams']), {'WAS', 'BKN'})
        self.assertFalse(self.root.exists())
        result = self.batch(slate=day, limit=6)
        self.assertEqual((result['finals'], result['pending_games'], result['saved_sides']), (10, 4, 12))
        for team in result['teams'].values():
            self.assertEqual((team['last5'], team['previous5'], len(team['missing'])), (5, 1, 4))
        self.assertEqual(self.batch(slate=day)['requests'], 4)
        self.assertEqual(self.batch(slate=day)['requests'], 0)
        self.assertEqual(self.fetch.call_count, 10)
        self.refresh.assert_not_called()

    def test_slate_never_expands_scope_when_missing_ambiguous_or_started(self):
        day, record = self.slate()
        game, = record['games']
        record['games'] = [dict(game, status='Postponed'), dict(game, id=201, status=self.now.isoformat())]
        self.assertEqual(self.batch(slate=day)['finals'], 0)
        record['games'] = [game, dict(game, id=201)]
        self.assertEqual(self.batch(slate=day)['status'], 'invalid_schedule')
        record['games'] = [game]
        record['capture_completed_at'] = (self.now+timedelta(seconds=1)).isoformat()
        self.assertEqual(self.batch(slate=day)['status'], 'invalid_schedule')
        record.clear()
        self.assertEqual(self.batch(slate=day)['status'], 'invalid_schedule')
        with self.assertRaises(ValueError):
            self.batch(slate=day, daily=True)
        with self.assertRaises(ValueError):
            self.batch(last=5)
        self.fetch.assert_not_called()
        self.refresh.assert_not_called()

    def test_slate_does_not_fetch_solely_for_an_unrelated_opponent(self):
        day, _ = self.slate()
        self.game['home'] = 'Boston Celtics'
        game = dict(day=self.day, away=AWAY, home=self.game['home'], venue='away')
        box.remember(game, self.pair(self.day, AWAY, self.game['home'])['away'])
        result = self.batch(slate=day)
        self.assertEqual((result['target_sides'], result['missing_sides'], result['pending_games']), (1, 0, 0))
        self.fetch.assert_not_called()
        self.assertEqual(collect.run()['pending_games'], 1)

    def test_newer_schedule_final_cannot_be_displaced_by_older_history(self):
        day, record = self.slate()
        record['dates'].append(str(self.day))
        record['games'].append(dict(self.game))
        self.snapshot['games'] = [dict(self.game, id=i+1, date=str(self.day-timedelta(days=i))) for i in range(1, 6)]
        self.assertEqual(self.batch(slate=day, last=5)['status'], 'invalid_schedule')
        self.fetch.assert_not_called()

    def test_conflict_disqualifies_fixture(self):
        for change in [dict(home_score=120), dict(id=2), dict(home='Detroit Pistons'),
                       dict(away=HOME, home=AWAY, id=3)]:
            self.snapshot['games'] = [self.game, dict(self.game, **change)]
            self.assertEqual(self.batch()['finals'], 0)
        self.fetch.assert_not_called()

    def test_future_or_other_season_rejected(self):
        for change in [dict(capture_completed_at=(self.now+timedelta(days=1)).isoformat()),
                       dict(season=2020), dict(season_type='playoffs'), dict(fetched_at='2024-01-01')]:
            with patch.object(season, 'load_season', return_value=dict(self.snapshot, **change)):
                self.assertEqual(self.batch()['status'], 'invalid_season')
        self.fetch.assert_not_called()

    def test_legacy_replaced_only_after_observed_and_replay_skips(self):
        game = dict(day=self.day, away=AWAY, home=HOME, venue='home')
        old = self.pair(self.day, AWAY, HOME)['home']
        old['players'] = [dict(player='Old Player', minutes=23, played=True)]
        box.remember(game, old)
        before = self.now
        self.now += timedelta(seconds=5)
        self.assertEqual(collect.run()['minutes_only'], 1)
        report = self.batch()
        self.assertEqual((report['saved_sides'], report['missing_sides']), (2, 0))
        self.assertEqual(self.batch()['requests'], 0)
        self.fetch.assert_called_once_with(self.day, AWAY, HOME)
        log = [dict(date=str(self.day), opponent=AWAY, home=True, scored=100, overtime=False)]
        self.assertIsNone(player_form.summarize(HOME, log, before))
        self.assertEqual(player_form.summarize(HOME, log, self.now)['players'][0]['ppg'], 20)
        self.assertEqual(box.historical(game, before)['players'][0]['player'], 'Old Player')
        self.assertEqual(len(player_history.versions(game, self.now)), 2)

    def test_partial_retry_keeps_existing_side(self):
        pair = self.pair(self.day, AWAY, HOME)
        pair['away']['players'][0]['stats']['pts'] = 200
        self.fetch.side_effect = [pair]
        self.assertEqual(self.batch()['missing_sides'], 1)
        self.assertEqual(self.batch()['requests'], 0)
        self.now += timedelta(hours=7)
        self.fetch.side_effect = self.pair
        self.assertEqual(self.batch()['saved_sides'], 1)
        self.assertEqual(len(list(self.root.rglob('*.json'))), 2)

    def test_retry_can_add_verified_overtime_to_both_sides_without_overwriting_players(self):
        before = self.now
        first = self.pair(self.day, AWAY, HOME)
        first['away']['players'].pop()
        self.fetch.side_effect = [first]
        self.assertEqual(self.batch()['missing_sides'], 1)
        self.now += timedelta(hours=7)
        retry = self.pair(self.day, AWAY, HOME)
        retry['away']['players'].pop()
        for record in retry.values():
            record['overtime_score'] = [100, 90]
        self.fetch.side_effect = [retry]
        self.assertEqual(self.batch()['saved_sides'], 2)
        for side in collect.SIDES:
            game = dict(day=self.day, away=AWAY, home=HOME, venue=side)
            self.assertNotIn('overtime_score', box.historical(game, before))
            self.assertEqual(box.historical(game, self.now)['overtime_score'], [100, 90])

    def test_cross_team_player_conflict_is_rejected(self):
        pair = self.pair(self.day, AWAY, HOME)
        pair['away']['players'][0]['player_id'] = pair['home']['players'][0]['player_id']
        self.fetch.side_effect = [pair]
        self.assertEqual(self.batch()['saved_sides'], 0)
        self.assertFalse(list(self.root.rglob('*.json')))

    def test_partial_keeps_usable_players_but_remains_pending(self):
        pair = self.pair(self.day, AWAY, HOME)
        pair['home']['players'].pop()
        self.fetch.side_effect = [pair]
        report = self.batch()
        self.assertEqual((report['partial'], report['missing_sides'], report['saved_sides']), (1, 1, 2))
        self.now += timedelta(hours=7)
        self.fetch.side_effect = self.pair
        self.assertEqual(self.batch()['missing_sides'], 0)

    def test_unverified_score_and_missing_stats_are_not_coverage(self):
        pair = self.pair(self.day, AWAY, HOME)
        pair['away']['players'] = [dict(player='Old Player', minutes=23, played=True)]
        self.game['home_score'] = 99
        self.fetch.side_effect = [pair]
        self.assertEqual(self.batch()['missing_sides'], 2)
        self.assertFalse(list(self.root.rglob('*.json')))

    def extra_games(self):
        self.snapshot['games'] += [dict(self.game, id=n+1, date=str(self.day-timedelta(days=n))) for n in (1, 2, 9)]

    def test_limit_spacing_and_resume(self):
        self.extra_games()
        self.assertEqual(self.batch(limit=2)['requests'], 2)
        self.assertEqual(self.fetch.call_args_list[0].args[0], self.day)
        self.wait.assert_called_once()
        self.assertGreaterEqual(self.wait.call_args.args[0], 2)
        self.assertEqual(self.batch(limit=2)['missing_sides'], 0)
        self.assertEqual(len({c.args[0] for c in self.fetch.call_args_list}), 4)

    def test_rate_limited_halts_other_games_and_survives_restart(self):
        self.extra_games()
        self.fetch.side_effect = [dict(home=dict(status='http_429'), away=dict(status='http_429'))]
        self.assertEqual(self.batch()['status'], 'http_429')
        self.assertEqual(self.batch()['requests'], 0)
        self.assertEqual(self.fetch.call_count, 1)

    def test_stop_and_overlap(self):
        self.extra_games()
        def interrupt(*args):
            self.assertEqual(collect.run(apply=True)['status'], 'busy')
            self.stop.set()
            return self.pair(*args)
        self.fetch.side_effect = interrupt
        self.assertEqual(self.batch()['requests'], 1)
        self.assertEqual(self.fetch.call_count, 1)

    def test_daily_refresh_and_restart_window(self):
        self.extra_games()
        self.now -= timedelta(minutes=1)
        self.assertEqual(self.batch(daily=True)['status'], 'not_due')
        self.refresh.assert_not_called()
        self.now += timedelta(minutes=1)
        report = self.batch(daily=True)
        self.assertEqual((report['finals'], report['requests']), (3, 3))
        self.assertEqual(self.batch(daily=True)['status'], 'not_due')
        self.refresh.assert_called_once()
        self.assertEqual(collect.run()['pending_games'], 1)

    def test_daily_limit_counts_throttled_requests(self):
        self.extra_games()
        self.fetch.side_effect = [dict(home=dict(status='http_429'), away=dict(status='http_429'))]
        self.assertEqual(self.batch(daily=True, limit=2)['requests'], 1)
        self.now += timedelta(hours=7)
        self.fetch.side_effect = self.pair
        self.assertEqual(self.batch(daily=True, limit=2)['requests'], 1)
        self.assertEqual(self.batch(daily=True, limit=2)['requests'], 0)

    def test_stale_season_does_not_close_today(self):
        self.snapshot['fetched_at'] = (self.now-timedelta(days=1)).isoformat()
        self.assertEqual(self.batch(daily=True)['status'], 'stale_season')
        self.fetch.assert_not_called()
        self.snapshot['fetched_at'] = self.now.isoformat()
        self.assertEqual(self.batch(daily=True)['requests'], 1)

    def test_failing_write_does_not_claim_success(self):
        with patch.object(box, 'remember'):
            report = self.batch()
        self.assertEqual((report['saved_sides'], report['missing_sides']), (0, 2))
        self.assertEqual(next(iter(report['outcomes'].values()))['home'], 'save_failed')


class DailyJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_httpx_missing_mock_is_blocked_before_connect(self):
        # 即使测试隔离退化也只到达本地替身，不做 DNS 查询。
        with patch('httpcore.ConnectionPool.handle_request', side_effect=RuntimeError('unprotected')), \
             patch('httpcore.AsyncConnectionPool.handle_async_request', side_effect=RuntimeError('unprotected')):
            with httpx.Client(trust_env=False) as client, self.assertRaisesRegex(AssertionError, '离线测试'):
                client.get('https://example.invalid/')
            async with httpx.AsyncClient(trust_env=False) as client:
                with self.assertRaisesRegex(AssertionError, '离线测试'):
                    await client.get('https://example.invalid/')

    async def test_off_by_default(self):
        from app.core.config import Settings
        from app.tasks.player_daily import PlayerDailyJob
        with patch.object(collect, 'run') as run:
            job = PlayerDailyJob(Settings(_env_file=None))
            job.start()
            self.assertIsNone(job.task)
            await job.close()
            run.assert_not_called()

    async def test_single_start_and_stop(self):
        import asyncio
        from app.core.config import Settings
        from app.tasks.player_daily import PlayerDailyJob
        started = asyncio.Event()
        loop = asyncio.get_running_loop()
        def tick(**kwargs):
            loop.call_soon_threadsafe(started.set)
            return dict(status='ok')
        with patch.object(collect, 'run', side_effect=tick) as run:
            job = PlayerDailyJob(Settings(_env_file=None, player_daily_auto=True))
            job.start()
            job.start()
            await asyncio.wait_for(started.wait(), timeout=3)
            await job.close()
            run.assert_called_once_with(apply=True, daily=True, limit=20, stop=job.stop)
            self.assertTrue(job.stop.is_set())
