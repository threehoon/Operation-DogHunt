"""Local research reports cannot promote a diagnostic or mutate a lab journal."""
import _isolation  # noqa: F401

from datetime import UTC, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.forecast import evolution
from app.services.strategy_lab import batch, publication, research, review, summary
from test_lab_research import row

URL = '/api/statistics/evolution'


class EvolutionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.manifest = self.root / 'inputs.json'
        self.settings = SimpleNamespace(research_inputs=None, research_journal=None)
        self.enterContext(patch.object(evolution, 'get_settings', return_value=self.settings))
        self.http = TestClient(create_app(), base_url='http://127.0.0.1:8016', client=('127.0.0.1', 4431))
        self.addCleanup(self.http.close)

    def get(self, expected=200):
        result = self.http.get(URL)
        self.assertEqual(result.status_code, expected, result.text[:300])
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertTrue(result.headers['X-Trace-Id'])
        self.assertNotIn(str(self.root), result.text)
        return result.json()

    def fixture_control(self):
        sample = dict(row(1, '2026-12-01', 'diagnostic', 'diagnostic'), batch_id=summary.CONTROL_ID)
        self.enterContext(patch.object(research, 'archive_rows', return_value=[sample]))

    def allow(self, *days):
        self.manifest.write_text(json.dumps(dict(days=list(map(str, days)))))
        self.settings.research_inputs = self.manifest

    @unittest.skipUnless(summary.CONTROL.is_file(), 'requires local frozen r3')
    def test_control_is_only_diagnostic_and_hash_is_reproducible(self):
        body = self.get()
        self.assertFalse(body.pop('review')['available'])
        body.pop('tracking', None)
        self.assertEqual(body.pop('digest'), batch.digest(body))
        self.assertEqual(body['kind'], 'research_only')
        self.assertEqual(body['control_batch'], summary.CONTROL_ID)
        self.assertEqual(body['batches'], {})
        self.assertEqual([s['games'] for s in body['phases'].values()], [0, 0, 0])
        for item, task, expected in zip(body['markets'], ['P1-06', 'P2-01'], [17.71, 12.5], strict=True):
            self.assertEqual((item['task'], item['retain'], item['status']), (task, 'V2', 'insufficient_evidence'))
            self.assertEqual(item['diagnostic']['shared'], 22)
            self.assertEqual(round(item['diagnostic']['metrics']['candidate']['mae'], 2), expected)
            self.assertIsNone(item['holdout'])
            self.assertIsNone(item['validation']['A']['metrics']['candidate']['mae'])
            self.assertIsNone(item['validation']['A']['shadow']['hit_rate'])
            self.assertFalse(item['training']['A']['ready'])

    def test_read_only_local_and_no_browser_paths(self):
        with patch.object(summary, 'report') as read:
            self.assertEqual(self.http.get(URL + '?days=example').status_code, 422)
            self.assertEqual(self.http.request('GET', URL, content='{}').status_code, 422)
            self.assertEqual(self.http.get(URL, headers={'Origin': 'https://other.example'}).status_code, 403)
            self.assertEqual(self.http.post(URL, json={}, headers={'Origin': 'http://127.0.0.1:8016'}).status_code, 405)
            read.assert_not_called()

    def test_missing_unpinned_or_changed_evidence_is_unavailable(self):
        with patch.object(summary, 'CONTROL', self.root / 'missing'):
            self.assertEqual(self.get(503)['code'], 'research_unavailable')
        with patch.object(research, 'archive_rows', return_value=[row(7)]):
            self.get(503)
        self.fixture_control()
        day = self.root / 'copy'
        day.mkdir()
        self.allow(day)
        self.get(503)
        record = dict(date_et='2026-12-15', batch_id='b'*64, final=True)
        with patch.object(publication, 'audit', return_value=(record, {}, None)), \
                patch.object(research, 'live_rows', return_value=[row(2, record['date_et'])]):
            self.get(503)
            record['batch_id'] = 'a'*64
            body = self.get()
            self.assertEqual(body['batches'], {record['date_et']: record['batch_id']})
            self.assertEqual(body['phases']['train']['games'], 1)
            self.allow(day, day)
            self.get(503)

    def test_mismatched_lock_excludes_only_that_day(self):
        self.fixture_control()
        bad, good = self.root / 'bad', self.root / 'good'
        bad.mkdir()
        good.mkdir()
        self.allow(bad, good)
        day = '2026-12-15'
        record = dict(date_et=day, batch_id='a'*64, final=True)
        with (patch.object(publication, 'audit', side_effect=[
                publication.ReplayMismatch('2026-12-14'), (record, {}, None)]),
              patch.object(research, 'live_rows', return_value=[row(2, day)]) as replay):
            body = self.get()
        self.assertEqual(body['tracking']['excluded_days'], ['2026-12-14'])
        self.assertIsNone(body['tracking']['audit'])
        self.assertEqual(body['batches'], {day: record['batch_id']})
        replay.assert_called_once_with(good, {})

    def test_manifest_rejects_file_overrides_bad_shapes_links_and_oversize(self):
        self.settings.research_inputs = self.manifest
        link = self.root / 'linked'
        link.symlink_to(self.manifest)
        copy = self.root / 'copy'
        copy.mkdir()
        (copy / 'plan-now.json').symlink_to(self.manifest)
        with patch.object(publication, 'audit') as audit, patch.object(summary, 'report') as read:
            for invalid in ('[]', '{', '{"days":[],"days":[]}', '{"days":{}}', '{"control":"other"}',
                            '{"selections":{"spread":false}}', '{"selections":{"other":{}}}',
                            '{"days":["relative"]}', json.dumps({'days': [str(copy)]}), ' ' * 131072 + '{}'):
                self.manifest.write_text(invalid)
                self.get(503)
            self.settings.research_inputs = link
            self.get(503)
            audit.assert_not_called()
            read.assert_not_called()

    def test_partial_then_complete_shadow_day_uses_actual_lab_ledger(self):
        # Reuse the sampler's offline fixture on the registered ET day, not a running directory.
        import test_lab_publication as fixture
        from test_lab_capture import sample

        def shifted(data):
            raw = json.dumps(data).replace('2026-12-01', '2026-12-14').replace('2026-12-02', '2026-12-15')
            return json.loads(raw)

        self.fixture_control()
        day = fixture.PublicationTests()
        self.addCleanup(day.doCleanups)
        self.enterContext(patch.multiple(fixture, DAY='2026-12-14', GAME=shifted(fixture.GAME),
                                         AT=datetime(2026, 12, 15, tzinfo=UTC), sample=lambda: shifted(sample())))
        day.setUp()
        self.allow(day.directory.resolve())
        before = {p.name: p.read_bytes() for p in day.directory.iterdir()}
        partial = self.get()
        self.assertEqual(before, {p.name: p.read_bytes() for p in day.directory.iterdir()})
        self.assertEqual(partial['batches'], {})
        self.assertEqual(partial['phases']['train']['games'], 0)
        tracking = partial['tracking']
        self.assertFalse(tracking['can_start'])
        self.assertEqual(tracking['offsets_minutes'], [1440, 360, 60, 15])
        self.assertEqual(tracking['credit_limit'], 80)
        self.assertIsNone(tracking['actual_cost'])
        self.assertIsNone(tracking['elapsed_ms'])
        audit = tracking['audit']
        self.assertFalse(audit['final'])
        self.assertEqual((audit['expected'], audit['locked'], audit['sampling_coverage']), (4, 2, .5))
        self.assertEqual((audit['attempts'], audit['reserved_credits']), (2, 4))
        self.assertTrue(all(p['late_mae'] is None for p in audit['paired']))
        day.finish()
        body = self.get()
        audit = body['tracking']['audit']
        self.assertTrue(audit['final'])
        self.assertEqual(body['batches'], {'2026-12-14': audit['batch_id']})
        self.assertEqual(body['phases']['train']['games'], 1)
        self.assertEqual([p['games'] for p in audit['paired'] if p['count']], [[42], [42]])
        self.assertTrue(all(m['status'] == 'insufficient_evidence' for m in body['markets']))
        day.plan['protocol'] = dict(day.plan['protocol'], offset_minutes=[240, 60, 15])
        day.save('plan', day.plan)
        self.get(503)

    def test_single_day_authorization_does_not_roll_over_or_mask_excess(self):
        self.fixture_control()
        empty = self.get()['tracking']
        self.assertIsNone(empty['audit'])
        self.assertFalse(empty['can_start'])
        day = self.root / 'copy'
        day.mkdir()
        self.allow(day)
        record = dict(date_et='2026-12-15', task='P0-08', book='fanduel', offsets_minutes=[1440, 360, 60, 15],
                      batch_id='a'*64, final=False, paired=[], sampling_coverage=None, attempts=41, reserved_credits=82,
                      coverage=dict(expected=0, locked=0, pending=0, missed=0, missing=0, unregistered=0,
                                    awaiting_settlement=0, scored=0))
        with patch.object(publication, 'audit', return_value=(record, {}, None)):
            self.assertIsNone(self.get()['tracking']['audit'])
            record.update(date_et='2026-12-14', final=True)
            self.assertIn('缺少', self.get()['tracking']['reason'])
            (day / 'odds-attempts.jsonl').touch()
            result = self.get()
            self.assertIn('超过', result['tracking']['reason'])
            self.assertIsNone(result['tracking']['audit']['sampling_coverage'])
            self.assertEqual(result['batches'], {})
            record.update(attempts=40, reserved_credits=80, final=False)
            self.assertIn('已达', self.get()['tracking']['reason'])
            record['book'] = 'other'
            self.get(503)

    def test_audit_history_is_fresh_private_and_failure_is_local(self):
        self.fixture_control()
        path = self.settings.research_journal = self.root / 'review #1.sqlite3'
        self.assertFalse(self.get()['review']['available'])
        self.assertFalse(path.exists())
        log = review.Journal(path)
        material = review._hypothesis('spread', 'case', '私有假设', [review._reference(row(1))], [], 0, '私有反证')
        key = material['id']
        when = datetime(2026, 12, 15, tzinfo=UTC)
        log.append('propose', key, '私有用户', material, now=when)
        before = path.read_bytes()
        with patch.object(review, 'read_status', wraps=review.read_status) as replay:
            result = self.get()['review']
            replay.assert_called_once_with(path)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(result['items'], [dict(hypothesis_id=key, market='spread', action='propose',
                                                recorded_at=when.isoformat())])
        log.append('withdraw', key, '私有用户', {'reason': '私有理由'}, human=True, now=when)
        events = self.get()['review']['items']
        self.assertEqual([e['action'] for e in events], ['propose', 'withdraw'])
        self.assertNotIn('私有', str(events))
        path.write_text('not a journal')
        damaged = self.get()
        self.assertFalse(damaged['review']['available'])
        self.assertEqual(damaged['review']['items'], [])
        self.assertEqual(damaged['kind'], 'research_only')
