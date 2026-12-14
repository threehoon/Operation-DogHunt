"""Replay the sampler's actual disk formats with a synthetic clock and no network."""
import _isolation  # noqa: F401
from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.services.strategy_lab import day, publication, research, sampling, settle
from app.services.strategy_lab.sandbox import Sandbox
from test_lab_capture import AT, DAY, GAME, sample


class PublicationTests(unittest.TestCase):
    def save(self, name, data):
        (self.directory / f'{name}-1.json').write_text(json.dumps(data))

    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.clock = AT - timedelta(days=2)
        self.sandbox = Sandbox(self.directory, lambda: self.clock)
        self.sandbox.register(GAME, 'schedule-0-1.json', self.clock)
        original = sample()
        self.save('schedule-0', dict(original['schedule'], fetched_at=self.clock.isoformat(),
                                     capture_completed_at=self.clock.isoformat()))
        self.plan = sampling.plan(DAY, original['schedule'], None)
        self.save('plan', self.plan)
        self.save('schedule', original['schedule'])
        self.journal = self.directory / 'odds-attempts.jsonl'
        for n, shift in enumerate((0, 45)):
            self.clock = AT + timedelta(minutes=shift)
            records = sample()
            board = records['odds']
            board['requested_at'] = (self.clock - timedelta(seconds=65)).isoformat()
            board['fetched_at'] = board['capture_completed_at'] = (self.clock - timedelta(seconds=30)).isoformat()
            for market in board['raw_events'][0]['bookmakers'][0]['markets']:
                market['last_update'] = (self.clock - timedelta(seconds=70)).isoformat()
            with self.journal.open('a') as stream:
                stream.write(json.dumps(dict(at=board['requested_at'], target=self.clock.isoformat())) + '\n')
            self.save(f'odds-{n}', board)
            self.sandbox.tick(lambda *_: records)
        self.clock += timedelta(hours=4)

    def finish(self):
        history = self.sandbox.history()
        scores = {42: dict(score=[112, 101], status='final', revision=1, observed_at=self.clock.isoformat())}
        self.save('scores', scores)
        settled = settle.Settler(self.directory, lambda: self.clock).apply(history, scores)
        view = day.report(DAY, self.plan, history, settled)
        self.report = dict(view, settlement=settled, unfinished=[], offsets=day.offsets_summary(view),
                           schedule_coverage=self.plan['coverage'])
        self.save('day-report', self.report)

    def test_partial_audit_cannot_feed_research(self):
        before = self.sandbox.history()
        view, _, _ = publication.audit(self.directory)
        self.assertFalse(view['final'])
        self.assertEqual(view['sampling_coverage'], .5)
        self.assertEqual(view['reserved_credits'], 4)
        self.assertEqual(view['gaps'], {'window_elapsed': 2})
        self.assertEqual(self.sandbox.history(), before)
        self.assertFalse((self.directory / 'strategy-lab-settlement.sqlite3').exists())
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            list(research.live_rows(self.directory, {}))

    def test_final_recomputes_actual_pairs_and_keeps_one_primary(self):
        self.finish()
        view, _, _ = publication.audit(self.directory, require_final=True)
        self.assertEqual(view, publication.audit(self.directory)[0])
        self.assertEqual(view['coverage']['locked'], 2)
        self.assertEqual(len(view['decisions']), 8)
        self.assertEqual(sum(group['locked'] for group in view['decisions']), 4)
        for group in view['decisions']:
            self.assertEqual(group['directed_games'], [])
            self.assertIsNone(group['hit_rate'])
            self.assertEqual(group['decision_coverage'], 0 if group['eligible_games'] else None)
        self.assertEqual(len(view['paired']), 12)
        self.assertEqual([p['games'] for p in view['paired'] if p['count']], [[42], [42]])
        self.assertIsNone(view['paired'][0]['late_mae'])
        row, = research.live_rows(self.directory, {})
        self.assertEqual(row['batch_id'], view['batch_id'])
        self.assertEqual(row['score'], [112, 101])
        self.assertEqual(sampling.instant(row['as_of']), AT)
        self.assertEqual(row['cohort'], 'out_of_scope')

    def test_edited_evidence_is_rejected(self):
        self.finish()
        self.report['coverage']['locked'] = 4
        self.save('day-report', self.report)
        with self.assertRaisesRegex(ValueError, 'day report'):
            list(research.live_rows(self.directory, {}))
        self.report['settlement']['rows'][0]['score'] = [120, 119]
        self.save('day-report', self.report)
        with self.assertRaisesRegex(ValueError, 'settlement'):
            publication.audit(self.directory)

    def test_duplicate_attempt_and_unmatched_board_are_rejected(self):
        original = self.journal.read_text()
        self.journal.write_text(original + original)
        with self.assertRaisesRegex(ValueError, 'attempt'):
            publication.audit(self.directory)
        self.journal.write_text(original)
        self.save('odds-0', {})
        with self.assertRaisesRegex(ValueError, 'original snapshot'):
            publication.audit(self.directory)

    def test_settlement_ledger_and_schedule_are_independent_evidence(self):
        import sqlite3
        from contextlib import closing
        self.finish()
        with closing(sqlite3.connect(self.directory / 'strategy-lab-settlement.sqlite3')) as db, db:
            db.execute('UPDATE settlements SET score_revision = 3')
        with self.assertRaisesRegex(ValueError, 'settlement ledger'):
            publication.audit(self.directory)
        self.save('schedule-0', sample()['schedule'])
        with self.assertRaisesRegex(ValueError, 'schedule revision'):
            publication.audit(self.directory)

    def test_unknown_schedule_scope_cannot_count_as_a_completed_day(self):
        self.plan['coverage']['status'] = 'unknown'
        self.save('plan', self.plan)
        self.finish()
        self.assertFalse(publication.audit(self.directory)[0]['final'])
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            list(research.live_rows(self.directory, {}))

    def test_missing_slot_or_omitted_fixture_is_not_a_normal_sampling_gap(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.directory / 'strategy-lab-simulation.sqlite3')) as db, db:
            db.execute('DELETE FROM slots WHERE offset=1440')
        with self.assertRaisesRegex(ValueError, 'missing registered'):
            publication.audit(self.directory)
        source = sample()['schedule']
        source['games'].append(dict(source['games'][0], id=88, date=DAY, home='Denver Nuggets'))
        self.save('schedule-z', source)
        with self.assertRaisesRegex(ValueError, 'manifest'):
            publication.audit(self.directory)

    def test_last_schedule_cannot_silently_move_tip(self):
        source = sample()['schedule']
        source['games'][0]['status'] = '2026-12-02T02:00:00Z'
        self.save('schedule-z', source)
        with self.assertRaisesRegex(ValueError, 'latest schedule revision'):
            publication.audit(self.directory)
        source['games'][0]['status'] = 'In Progress'
        self.save('schedule-z', source)
        self.assertEqual(publication.audit(self.directory)[0]['coverage']['locked'], 2)

    def test_daily_protocol_cannot_replace_research(self):
        self.plan['protocol'] = dict(self.plan['protocol'], offset_minutes=[240, 60, 15])
        self.save('plan', self.plan)
        with self.assertRaisesRegex(ValueError, 'protocol'):
            publication.audit(self.directory)

    def test_reject_relabelled_days_and_duplicate_rescheduled_game(self):
        from test_lab_research import row
        with self.assertRaisesRegex(ValueError, 'cohort'):
            research.run([row(2, cohort='validate')], 'spread')
        with self.assertRaisesRegex(ValueError, 'duplicate game'):
            research.run([row(1), row(1, day='2026-12-15')], 'spread')
