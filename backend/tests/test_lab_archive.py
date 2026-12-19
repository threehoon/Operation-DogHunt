"""Offline archive tests against the sampler's synthetic publication fixture."""
import _isolation  # noqa: F401
from contextlib import closing
import fcntl
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import test_lab_publication as fixture
from app.services.strategy_lab import archive, publication, research


def snapshot(directory):
    return {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in directory.iterdir()}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.day = fixture.PublicationTests()
        self.addCleanup(self.day.doCleanups)
        self.day.setUp()
        self.source = self.day.directory
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.destination = Path(scratch.name) / 'archive'

    def test_cli_replays_only_sampler_evidence(self):
        self.day.finish()
        for prefix in ('plan', 'schedule', 'odds', 'scores', 'day-report'):
            old = 'odds-0-1.json' if prefix == 'odds' else f'{prefix}-1.json'
            (self.source / f'{prefix}-20261214T102030123456Z.json').write_bytes((self.source / old).read_bytes())
        expected = snapshot(self.source)
        for name in ('sampler.lock', 'run.log', '.env', 'credentials.json', 'odds-credentials.json',
                     'plan-0-debug.json', 'other.sqlite3', 'attempts.jsonl'):
            (self.source / name).write_text('{}')
        before = snapshot(self.source)
        result = subprocess.run([
            sys.executable, '-B', '-m', 'app.services.strategy_lab.archive',
            '--live-dir', self.source, '--destination', self.destination,
        ], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(snapshot(self.source), before)
        self.assertEqual(self.destination.stat().st_mode & 0o077, 0)
        self.assertEqual({p.name for p in self.destination.iterdir()}, set(expected))
        for name, (_, data) in expected.items():
            target = self.destination / name
            self.assertFalse(target.samefile(self.source / name))
            if not name.endswith('.sqlite3'):
                self.assertEqual(target.read_bytes(), data)
        view = publication.audit(self.source, require_final=True)[0]
        self.assertEqual(json.loads(result.stdout)['batch_id'], view['batch_id'])
        self.assertEqual(publication.audit(self.destination, require_final=True)[0], view)
        row, = research.live_rows(self.destination, {})
        self.assertEqual((row['batch_id'], row['score']), (view['batch_id'], [112, 101]))

    def test_missing_final_or_changed_report_leaves_no_archive(self):
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            archive.save(self.source, self.destination)
        self.day.finish()
        report = json.loads((self.source / 'day-report-1.json').read_bytes())
        report['coverage']['locked'] = 4
        self.day.save('day-report', report)
        before = snapshot(self.source)
        with self.assertRaisesRegex(ValueError, 'day report'):
            archive.save(self.source, self.destination)
        self.assertEqual(snapshot(self.source), before)
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def test_rejects_overlap_and_links(self):
        self.day.finish()
        alias = self.destination.parent / 'alias'
        alias.symlink_to(self.source, target_is_directory=True)
        out = self.destination.parent / 'output'
        out.symlink_to(self.destination.parent, target_is_directory=True)
        for src, dst in ((self.source, self.source / 'archive'), (alias, self.destination),
                         (self.source, out / 'archive')):
            with self.subTest(src=src, dst=dst), self.assertRaises(ValueError):
                archive.save(src, dst)
        self.assertFalse((self.source / 'archive').exists())
        self.assertFalse(self.destination.exists())
        (self.source / 'plan-0.json').symlink_to(self.source / 'plan-1.json')
        with self.assertRaises(ValueError):
            archive.save(self.source, self.destination)
        self.assertFalse(self.destination.exists())

    def test_wal_read_cannot_create_sidecars_in_source(self):
        self.day.finish()
        with closing(sqlite3.connect(self.source / 'strategy-lab-simulation.sqlite3')) as db:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
        before = snapshot(self.source)
        with self.assertRaises(ValueError):
            archive.save(self.source, self.destination)
        self.assertEqual(snapshot(self.source), before)
        self.assertFalse(self.destination.exists())

    def test_rejects_busy_sampler(self):
        self.day.finish()
        with (self.source / 'sampler.lock').open('w') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises((BlockingIOError, ValueError)):
                archive.save(self.source, self.destination)
        self.assertFalse(self.destination.exists())

    def test_existing_archive_is_preserved(self):
        self.day.finish()
        view = archive.save(self.source, self.destination)
        self.assertEqual(view, publication.audit(self.source, require_final=True)[0])
        before = snapshot(self.destination)
        with self.assertRaises(FileExistsError):
            archive.save(self.source, self.destination)
        self.assertEqual(snapshot(self.destination), before)

    def test_different_valid_batches_are_rejected(self):
        self.day.finish()
        # The audit reads this newer plan, but it is outside the sampler filename format.
        self.day.save('plan-z', dict(self.day.plan, note='new revision'))
        self.assertTrue(publication.audit(self.source, require_final=True)[0]['final'])
        with self.assertRaisesRegex(ValueError, 'batch'):
            archive.save(self.source, self.destination)
        self.assertEqual(list(self.destination.parent.iterdir()), [])

    def test_empty_directory_created_during_replay_is_preserved(self):
        self.day.finish()
        audit = publication.audit

        def competing_writer(directory, *, require_final):
            result = audit(directory, require_final=require_final)
            if directory != self.source.resolve():
                self.destination.mkdir()
            return result

        with patch.object(publication, 'audit', competing_writer), self.assertRaises(FileExistsError):
            archive.save(self.source, self.destination)
        self.assertEqual(list(self.destination.iterdir()), [])
        self.assertEqual(list(self.destination.parent.iterdir()), [self.destination])

    def test_symlink_created_during_audit_cannot_redirect_staging(self):
        self.day.finish()
        audit = publication.audit
        parent = self.destination.parent / 'new'

        def redirect(directory, *, require_final):
            result = audit(directory, require_final=require_final)
            if directory == self.source.resolve():
                parent.symlink_to(self.source, target_is_directory=True)
            return result

        before = self.source.stat().st_mtime_ns
        with patch.object(publication, 'audit', redirect), self.assertRaises(ValueError):
            archive.save(self.source, parent / 'archive')
        self.assertEqual(self.source.stat().st_mtime_ns, before)

    def test_source_change_outside_batch_digest_aborts_publish(self):
        self.day.finish()
        audit = publication.audit

        def change_during_replay(directory, *, require_final):
            result = audit(directory, require_final=require_final)
            if directory != self.source.resolve():
                self.day.journal.write_text(' ' + self.day.journal.read_text())
            return result

        with patch.object(publication, 'audit', change_during_replay), self.assertRaises(ValueError):
            archive.save(self.source, self.destination)
        self.assertEqual(list(self.destination.parent.iterdir()), [])
