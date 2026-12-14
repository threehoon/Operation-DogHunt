"""Isolated rehearsals with synthetic operator attestations, never production configuration."""
import _isolation  # noqa: F401

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.services.strategy_lab import releases

V2 = dict(algorithm='V2', market='total', confidence='c1', model='local', prompt='p1')
NEXT = dict(V2, algorithm='offline-test', prompt='p2')
HASH = releases.digest({'scenario': 'synthetic', 'candidate': NEXT})


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())).resolve() / 'test #1.sqlite'
        self.event(0, 'baseline', V2)

    def event(self, seq, action, bundle, **kwargs):
        options = dict(actor='test-operator', reason='离线演练', human=True, expected_sequence=seq,
                       evidence_hash=HASH if action in ('approve', 'activate') else None)
        return releases.record(self.path, action, bundle, **(options | kwargs))

    def test_no_implicit_approval_or_reuse_after_rollback(self):
        with self.assertRaises(ValueError):
            self.event(1, 'activate', NEXT)
        for override in ({'human': False}, {'human': 1}, {'actor': ' '}, {'reason': ''}, {'evidence_hash': None}):
            with self.assertRaises(ValueError):
                self.event(1, 'approve', NEXT, **override)
        self.assertEqual(self.event(1, 'approve', NEXT)['current'], V2)
        for key in V2:
            with self.subTest(field=key), self.assertRaises(ValueError):
                self.event(2, 'activate', {**NEXT, key: 'spread' if key == 'market' else 'other'})
        with self.assertRaises(ValueError):
            self.event(2, 'activate', NEXT, evidence_hash='f' * 64)
        self.assertEqual(self.event(2, 'activate', NEXT)['current'], NEXT)
        with self.assertRaises(ValueError):
            self.event(3, 'rollback', dict(V2, model='other'))
        self.event(3, 'rollback', V2)
        with self.assertRaises(ValueError):
            self.event(4, 'activate', NEXT)
        result = releases.read(self.path)
        self.assertEqual(result['current'], V2)
        self.assertEqual([e['action'] for e in result['events']], ['baseline', 'approve', 'activate', 'rollback'])

    def test_concurrent_compare_and_swap(self):
        self.event(1, 'approve', NEXT)
        def activate(_):
            try:
                self.event(2, 'activate', NEXT)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(activate, range(2))), 1)
        self.assertEqual(len(releases.read(self.path)['events']), 3)

    def test_read_only_api_rejects_unverified_or_missing_history(self):
        url = '/api/statistics/releases'
        settings = SimpleNamespace(research_releases=None)
        http = TestClient(create_app(), base_url='http://127.0.0.1:8016', client=('127.0.0.1', 4431))
        self.addCleanup(http.close)
        self.enterContext(patch('app.api.routes.evolution.get_settings', return_value=settings))
        self.assertEqual(http.get(url).json(), releases.read(None))
        settings.research_releases = self.path
        self.assertEqual(http.get(url).json()['current'], V2)
        self.assertEqual(http.get(url + '?path=other').status_code, 422)
        self.assertNotEqual(http.post(url, json=NEXT).status_code, 200)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE rehearsal_events SET body = '{}' WHERE seq = 1")
        with self.assertRaises(ValueError):
            self.event(1, 'approve', NEXT)
        for path in (self.path, self.path.with_suffix('.missing')):
            settings.research_releases = path
            res = http.get(url)
            self.assertEqual(res.status_code, 503, res.text)
            self.assertNotIn(str(path), res.text)
        self.assertFalse(settings.research_releases.exists())
