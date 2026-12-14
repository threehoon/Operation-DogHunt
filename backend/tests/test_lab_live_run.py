"""Exercise the isolated live adapter using recorded shapes and an injected clock."""
import _isolation  # noqa: F401
from datetime import datetime, timezone
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import lab_real_sampler as runner  # noqa: E402
from app.services.strategy_lab.sandbox import Sandbox  # noqa: E402
from app.services.strategy_lab.sampling import plan  # noqa: E402

NOW = datetime(2026, 12, 13, 14, tzinfo=timezone.utc)
DAY = '2026-12-14'
HOME, AWAY = 'Boston Celtics', 'Los Angeles Lakers'


class LiveRunnerTests(unittest.TestCase):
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
