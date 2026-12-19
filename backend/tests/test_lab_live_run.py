"""Exercise the isolated live adapter using recorded shapes and an injected clock."""
import _isolation  # noqa: F401
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import lab_real_sampler as runner  # noqa: E402
from app.services.strategy_lab.sandbox import Sandbox  # noqa: E402
from app.services.strategy_lab.sampling import plan  # noqa: E402

NOW = datetime(2026, 12, 13, 14, tzinfo=timezone.utc)
DAY = '2026-12-14'
HOME, AWAY = 'Boston Celtics', 'Los Angeles Lakers'


class LiveRunnerTests(unittest.TestCase):
    def run_day(self, root, clock):
        args = ['runner', '--day', DAY, '--dir', str(root), '--odds-cap', '4']
        with (patch.object(sys, 'argv', args), patch.object(runner, 'now', return_value=clock),
              patch.object(runner.os, 'umask'), patch.object(runner, 'log'),
              patch.object(runner.balldontlie, 'load_key', side_effect=AssertionError('accessed provider')),
              patch.object(runner.odds_tool, 'load_key', side_effect=AssertionError('accessed odds'))):
            runner.main()

    def test_final_report_stops_restarts_before_provider_access(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            runner.record(root, 'plan', dict(date_et=DAY, games=[dict(start_utc='2026-12-15T00:00:00Z')]))
            runner.record(root, 'day-report', dict(date_et=DAY, unfinished=[]))
            before = {p.name: p.read_bytes() for p in root.glob('*.json')}
            for _ in range(2):
                self.run_day(root, datetime(2026, 12, 15, 3, tzinfo=timezone.utc))
            self.assertEqual({p.name: p.read_bytes() for p in root.glob('*.json')}, before)

    def test_expired_plan_stops_even_if_report_missing(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            runner.record(root, 'plan', dict(date_et=DAY, games=[dict(start_utc='2026-12-15T00:00:00Z')]))
            with self.assertRaisesRegex(ValueError, 'deadline'):
                self.run_day(root, datetime(2026, 12, 15, 5, tzinfo=timezone.utc))
            self.assertFalse(list(root.glob('day-report-*.json')))

    def test_old_date_without_files_cannot_restart(self):
        with TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, 'deadline'):
                self.run_day(Path(directory), datetime(2026, 12, 15, 10, tzinfo=timezone.utc))

    def test_no_request_after_sleep_crosses_deadline(self):
        saved = dict(date_et=DAY, games=[dict(start_utc='2026-12-15T00:00:00Z')])
        clock = datetime(2026, 12, 15, 4, 59, tzinfo=timezone.utc)

        def oversleep(seconds):
            nonlocal clock
            clock += timedelta(minutes=11)

        with (TemporaryDirectory() as directory, patch.object(runner, 'now', lambda: clock),
              patch.object(runner.time, 'sleep', oversleep), patch.object(runner, 'log'),
              patch.object(runner, 'schedule_snapshot', side_effect=[
                  runner.balldontlie.ScheduleError('timeout'), AssertionError('late request')]) as fetch):
            with self.assertRaisesRegex(ValueError, 'deadline'):
                runner.settle_day(Path(directory), None, DAY, None, saved)
            fetch.assert_called_once()

    def test_capture_does_not_refresh_expired_schedule(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            runner.record(root, 'plan', dict(date_et=DAY, games=[dict(start_utc='2026-12-15T00:00:00Z')]))
            with (patch.object(runner, 'now', return_value=datetime(2026, 12, 15, 5, tzinfo=timezone.utc)),
                  patch.object(runner, 'load_season'), patch.object(runner, 'load_injuries'),
                  patch.object(runner, 'load_team_stats'),
                  patch.object(runner, 'schedule_snapshot', side_effect=AssertionError('late refresh'))):
                with self.assertRaisesRegex(ValueError, 'deadline'):
                    runner.capture(root, None, DAY, None, None, 4)

    def test_provider_429_does_not_retry_after_settlement_deadline(self):
        saved = dict(date_et=DAY, games=[dict(start_utc='2026-12-15T00:00:00Z')])
        clock = datetime(2026, 12, 15, 4, 59, 59, tzinfo=timezone.utc)

        def advance(seconds):
            nonlocal clock
            clock += timedelta(seconds=seconds)

        provider = runner.balldontlie
        client = MagicMock()
        request = client.__enter__.return_value.get
        request.return_value = httpx.Response(429, headers={'Retry-After': '2'})
        with (TemporaryDirectory() as directory, patch.object(runner, 'now', lambda: clock),
              patch.object(provider, '_wait_turn'), patch.object(provider, '_sleep', advance),
              patch.object(provider.httpx, 'Client', return_value=client)):
            with self.assertRaisesRegex(ValueError, 'deadline'):
                runner.settle_day(Path(directory), None, DAY, 'offline', saved)
        request.assert_called_once()

    def test_unfinished_restart_within_window_can_settle(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            sampling = dict(date_et=DAY, games=[dict(start_utc='2026-12-15T00:00:00Z')])
            runner.record(root, 'plan', sampling)
            runner.record(root, 'day-report', dict(date_et=DAY, unfinished=[7]))
            args = ['runner', '--day', DAY, '--dir', directory, '--odds-cap', '4']
            with (patch.object(sys, 'argv', args), patch.object(runner.os, 'umask'),
                  patch.object(runner, 'now', return_value=datetime(2026, 12, 15, 3, tzinfo=timezone.utc)),
                  patch.object(runner.balldontlie, 'load_key'), patch.object(runner.odds_tool, 'load_key'),
                  patch.object(runner, 'capture', return_value=sampling), patch.object(runner, 'settle_day') as settle):
                runner.main()
                settle.assert_called_once()

    def test_schedule_registers_unquoted_fixture_and_keeps_all_offsets(self):
        snapshot = dict(provider='BALLDONTLIE', dates=[DAY], fetched_at=NOW.isoformat(),
                        capture_completed_at=NOW.isoformat(),
                        games=[dict(id=7, date=DAY, home=HOME, away=AWAY, status='2026-12-15T00:00:00Z')])
        sampling = plan(DAY, snapshot, None)
        with TemporaryDirectory() as directory:
            sandbox = Sandbox(Path(directory), lambda: NOW)
            runner.register(sandbox, sampling, 'schedule.json', NOW)
            self.assertEqual(len(runner.pending_targets(sandbox)), 4)
            self.assertEqual(sandbox.history()['versions'][0]['game']['game_id'], 7)

    def test_budget_survives_restart_and_cannot_reuse_an_attempt(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertTrue(runner.reserve_attempt(root, 4, 'A'))
            self.assertFalse(runner.reserve_attempt(root, 4, 'A'))
            self.assertTrue(runner.reserve_attempt(root, 4, 'B'))
            self.assertFalse(runner.reserve_attempt(root, 4, 'C'))
            self.assertEqual(len((root / 'odds-attempts.jsonl').read_text().splitlines()), 2)

    def test_in_progress_schedule_preserves_pre_tip_identity_and_final_revisions(self):
        saved = dict(games=[dict(game_id=7, date_et=DAY, home=HOME, away=AWAY, start_utc='2026-12-15T00:00:00Z')])
        current = dict(games=[dict(saved['games'][0], start_utc=None, schedule_status='Q3')])
        finish = datetime(2026, 12, 15, 3, tzinfo=timezone.utc)
        self.assertEqual(runner.preserve_started(current, saved, finish)['games'], saved['games'])
        game = dict(id=7, date=DAY, home_team=dict(abbreviation='BOS'), visitor_team=dict(abbreviation='LAL'),
                    status='Final', home_team_score=108, visitor_team_score=106)
        first = runner.scores_for([game], saved, finish, {})
        self.assertEqual(runner.scores_for([game], saved, finish, first), first)
        fixed = runner.scores_for([dict(game, home_team_score=107)], saved, finish, first)
        self.assertEqual((fixed[7]['revision'], fixed[7]['score']), (2, [107, 106]))

    def test_live_odds_calls_existing_adapter_only(self):
        with patch.object(runner.odds_tool, 'fetch', return_value=([], dict(last='2'))) as request:
            board = runner.odds_snapshot('example')
        request.assert_called_once()
        self.assertEqual(board['markets'], ['spreads', 'totals'])
        self.assertEqual(board['fetched_at'], board['capture_completed_at'])
