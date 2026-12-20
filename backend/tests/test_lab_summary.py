"""The public research projection cannot turn a replay into prospective wins."""
import _isolation  # noqa: F401
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.services.strategy_lab import summary
from test_lab_research import row


class SummaryTests(unittest.TestCase):
    @unittest.skipUnless(summary.CONTROL.is_file(), 'requires the local frozen r3 batch')
    def test_frozen_replay(self):
        result = summary.report()
        self.assertEqual(result.pop('digest'), summary.batch.digest(result))
        self.assertEqual(result['phases']['train']['games'], 0)
        for market, expected in zip(result['markets'], (17.71, 12.5), strict=True):
            self.assertEqual(market['status'], 'insufficient_evidence')
            self.assertEqual(market['retain'], 'V2')
            self.assertIsNone(market['holdout'])
            self.assertEqual(market['diagnostic']['shared'], 22)
            common = [r for r in market['games'] if r['shared']]
            self.assertEqual(len(common), 22)
            self.assertEqual(round(sum(abs(r['actual']-r['candidate']) for r in common)/22, 2), expected)
            self.assertFalse(market['training']['A']['ready'])

    @unittest.skipUnless(summary.CONTROL.is_file(), 'requires the local frozen r3 batch')
    def test_unknown_collector_revision_stays_blocked(self):
        from app.services.strategy_lab import diagnostics
        with patch.object(summary.batch, 'engine', return_value=dict(summary.batch.engine(), unknown='1')):
            with self.assertRaisesRegex(ValueError, 'unverified strategy'):
                diagnostics.verified_control(summary.CONTROL)

    @unittest.skipUnless(summary.CONTROL.is_file(), 'requires the local frozen r3 batch')
    def test_rejects_unregistered_but_self_consistent_replay(self):
        from app.services.strategy_lab import diagnostics
        envelope = json.loads(summary.CONTROL.read_bytes())
        pack = envelope['batch']
        pack['inputs']['audit'] = [*pack['inputs']['audit'], {'unregistered': True}]
        envelope['batch_id'] = summary.batch.digest(pack)
        copy = Path(self.enterContext(TemporaryDirectory())) / 'unlisted.json'
        copy.write_bytes(json.dumps(envelope).encode())
        with self.assertRaisesRegex(ValueError, 'unverified strategy'):
            diagnostics.verified_control(copy)

    def test_rejects_unpinned_control(self):
        with patch.object(summary.research, 'archive_rows', return_value=[row(7)]):
            with self.assertRaisesRegex(ValueError, 'unexpected historical'):
                summary.report()

    def test_rejects_duplicate_dates_and_never_exposes_holdout_rows(self):
        archive = dict(row(1, '2026-12-11', 'diagnostic', 'diagnostic'), batch_id=summary.CONTROL_ID)
        held = row(2, '2027-02-09', 'holdout')
        with patch.object(summary.research, 'archive_rows', return_value=[archive]), \
                patch.object(summary.research, 'live_rows', return_value=[held]):
            result = summary.report(days=['day'])
            self.assertEqual(result['phases']['holdout']['games'], 1)
            for market in result['markets']:
                self.assertIsNone(market['holdout'])
                self.assertEqual([g['game_id'] for g in market['games']], ['1'])
            with self.assertRaisesRegex(ValueError, 'repeated'):
                summary.report(days=['day', 'duplicate'])
