"""Isolated single-game review contract and immutable history."""
import _isolation  # noqa: F401
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from app.api.routes.notes import router
from app.api.wager_boundary import WagerBoundary
from app.db.session import session_scope
from app.models.forecast import AnalysisRun, Prediction, Result
from app.models.forecast_notes import Review
from app.services.forecast import archive, notes, scoring
from test_forecast_archive import tracks
from test_forecast_scoring import CAPTURED, TIP, pregame, schedule
from test_memory_store import temp_database

PATH = '/api/statistics/reviews'
ORIGIN = {'Origin': 'http://127.0.0.1:4173'}


def _game():
    prediction = tracks(pregame())['model']
    return dict(game_id=prediction['game_id'], game_revision=prediction['game_revision'], market='spread')


def _final(*args):
    with patch.object(scoring, 'load_schedule', return_value=schedule(*args)):
        scoring.refresh_results()


def _input(state, **changes):
    params = {field: state[field] for field in ('game_id', 'game_revision', 'market', 'evidence_hash')}
    ids = [row['id'] for row in state['facts']['predictions'] if row['engine'] == 'model']
    return dict(**params, client_request_id=str(uuid4()), expected_version=state['version'],
                evidence_ids=ids, category='unknown', status='confirmed', fact_note='  首次核对  ',
                hypothesis='节奏估计可能偏低', support='本场节奏有变化', counterexample='尚无可核实例子',
                unknowns='伤病影响未知', conclusion=None) | changes


def _save(http, data):
    return http.post(PATH, json=data, headers=ORIGIN)


def check_notes_pg(case):
    """Called only by the disposable PG suite. Never connect to the daily database."""
    from test_wagers_postgres import client

    params = _game()
    _final()
    state = case.http.get(PATH, params=params)
    case.assertEqual(state.status_code, 200, state.text)
    case.assertEqual(state.headers['cache-control'], 'no-store')
    case.assertTrue(state.headers['x-trace-id'])
    data = _input(state.json())
    case.assertEqual(case.http.post(PATH, json=data).status_code, 403)
    gate = Barrier(2, timeout=5)

    def post(body):
        http = client()
        try:
            gate.wait()
            return _save(http, body)
        finally:
            http.close()

    commands = [data, _input(state.json(), conclusion='不同操作者的编辑')]
    with ThreadPoolExecutor(2) as executor:
        results = list(executor.map(post, commands))
    case.assertEqual(sorted(r.status_code for r in results), [200, 409], [r.text for r in results])
    command, saved = next((cmd, r.json()) for cmd, r in zip(commands, results) if r.status_code == 200)
    case.assertEqual(saved['facts'], state.json()['facts'])
    case.assertTrue(saved['evidence_ids'])
    with case.assertRaises(DBAPIError), session_scope() as session:
        session.execute(update(Review).values(conclusion='覆盖'))
    _final(105, 1)
    refreshed = case.http.get(PATH, params=params).json()
    case.assertEqual(refreshed['history'], [saved])
    stale = _input(refreshed, evidence_hash=state.json()['evidence_hash'])
    case.assertEqual(_save(case.http, stale).json()['code'], 'stale_evidence')
    revised = _save(case.http, _input(refreshed, status='draft'))
    case.assertEqual(revised.status_code, 200, revised.text)
    case.assertEqual(revised.json()['version'], 2)
    case.assertEqual(_save(case.http, command).json(), saved)
    case.assertEqual(case.http.get(PATH, params=params).json()['history'], [revised.json(), saved])


class NotesTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (archive, notes, scoring):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        app = FastAPI()
        app.add_middleware(WagerBoundary)
        app.include_router(router)
        self.http = self.enterContext(TestClient(app, base_url='http://127.0.0.1:8016', client=('127.0.0.1', 1234)))
        self.key = _game()

    def state(self, **changes):
        response = self.http.get(PATH, params=self.key | changes)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def save(self, data, status=200):
        response = _save(self.http, data)
        self.assertEqual(response.status_code, status, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        return response.json()

    def test_pending_only_reads_and_origin_is_required(self):
        state = self.state()
        self.assertFalse(state['can_save'])
        self.assertTrue(state['reason'])
        self.assertIsNone(state['facts']['home_score'])
        self.assertEqual(state['history'], [])
        data = _input(state)
        self.assertEqual(self.save(data, 409)['code'], 'review_unavailable')
        self.assertEqual(self.http.post(PATH, json=data).status_code, 403)
        self.assertEqual(self.http.get(PATH, params=self.key | dict(game_revision=2)).status_code, 404)
        self.assertEqual(self.http.get(PATH + '?market=spread&market=total').status_code, 422)
        self.assertEqual(self.http.post(PATH + '?publish=1', json=data, headers=ORIGIN).status_code, 422)
        self.assertEqual(self.http.post(PATH, json={'notes': 'a'*17000}, headers=ORIGIN).status_code, 413)

    def test_confirm_then_draft_replay_returns_original_not_latest(self):
        _final()
        state = self.state()
        facts = state['facts']
        self.assertEqual((facts['home_score'], facts['away_score']), (108, 104))
        model, = [p for p in facts['predictions'] if p['engine'] == 'model']
        self.assertEqual(model['id'], 'prediction:' + model['prediction_id'])
        self.assertEqual(model['verdict'], 'loss')
        self.assertLess(datetime.fromisoformat(model['locked_at']), datetime.fromisoformat(TIP))
        self.assertNotIn('reply', model)
        self.assertNotIn('snapshot', model)
        data = _input(state)
        first = self.save(data)
        self.assertEqual(first['fact_note'], '首次核对')
        self.assertEqual(first['facts'], facts)
        self.assertEqual(first['evidence_ids'], [model['id']])
        self.assertEqual(self.save(data | dict(category='incident'), 409)['code'], 'review_conflict')
        self.assertEqual(self.save(_input(state), 409)['code'], 'stale_review')
        second = self.save(_input(self.state(), category='interaction', status='draft', conclusion='另作检查'))
        self.assertEqual(self.save(data), first)
        self.assertEqual(self.state()['history'], [second, first])
        self.assertEqual(self.state(market='total')['history'], [])
        with session_scope() as session:
            latest, = notes.latest_reviews(session)
            self.assertEqual((latest.status, latest.version), ('draft', 2))
            self.assertTrue(notes.is_current(session, latest))

    def test_corrected_final_changes_evidence_not_saved_facts(self):
        _final()
        first = self.save(_input(self.state()))
        stale = _input(self.state())
        _final(105, 1)
        self.assertEqual(self.save(stale, 409)['code'], 'stale_evidence')
        updated = self.state()
        self.assertNotEqual(updated['evidence_hash'], stale['evidence_hash'])
        self.assertEqual(updated['facts']['result_revision'], 2)
        self.assertEqual(updated['history'], [first])
        with session_scope() as session:
            row, = notes.latest_reviews(session)
            self.assertFalse(notes.is_current(session, row))
        self.assertEqual(self.save(_input(updated))['version'], 2)

    def test_cross_market_or_inactive_reference_is_rejected(self):
        _final()
        spread, total = self.state(), self.state(market='total')
        ref = _input(spread)['evidence_ids']
        self.assertEqual(self.save(_input(total, evidence_ids=ref), 422)['code'], 'invalid_reference')
        with session_scope() as session:
            p = session.get(Prediction, UUID(ref[0].split(':')[1]))
            p.locked_at = datetime.fromisoformat(TIP)
        self.assertEqual(self.save(_input(self.state(), evidence_ids=ref), 422)['code'], 'invalid_reference')
        self.assertEqual(self.save(_input(total, evidence_ids=[]))['version'], 1)

    def test_manual_fields_and_no_publish_or_raw_evidence(self):
        _final()
        state = self.state()
        data = _input(state)
        for edit in ({'expected_version': False}, {'game_revision': True}, {'category': 'other'},
                     {'status': 'approved'}, {'support': ' '}, {'counterexample': None}, {'unknowns': ''},
                     {'evidence_ids': data['evidence_ids'] * 2}, {'fact_note': 'x'*501}, {'fact_note': '\0'},
                     {'fact_note': 'Authorization: invalid'}, {'facts': {}}, {'publish': True}, {'model': 'remote'}):
            with self.subTest(edit=edit):
                self.save(data | edit, 422)
        minimal = {k: v for k, v in data.items() if k not in ('fact_note','hypothesis','support','counterexample','unknowns')}
        self.save(minimal, 422)
        saved = self.save(minimal | dict(conclusion='待'*500, unknowns=' '))
        self.assertIsNone(saved['unknowns'])
        self.assertIsNone(saved['hypothesis'])
        self.assertEqual(len(saved['conclusion']), 500)

    def test_reschedule_preserves_but_invalidates_previous_revision(self):
        _final()
        first = self.save(_input(self.state()))
        with session_scope() as session:
            archive.resolve_game(session, source='odds', source_id='result-game', game_date=CAPTURED.date(),
                                 home_team='BOS', away_team='LAL', commence_time=datetime.fromisoformat(TIP) + timedelta(days=1),
                                 observed_at=CAPTURED + timedelta(minutes=1), allow_reschedule=True)
        state = self.state()
        self.assertEqual(state['history'], [first])
        self.assertFalse(state['can_save'])
        self.assertEqual(self.save(_input(state), 409)['code'], 'review_unavailable')
        self.assertEqual(self.state(game_revision=2)['history'], [])
        with session_scope() as session:
            self.assertFalse(notes.is_current(session, session.scalar(select(Review))))

    def test_corrupt_snapshot_cannot_be_reused_or_confirmed(self):
        _final()
        self.save(_input(self.state()))
        data = _input(self.state())
        for table in (AnalysisRun, Result):
            with self.subTest(table=table), session_scope() as session:
                row = session.scalar(select(table))
                original = row.snapshot
                row.snapshot = {'bad': 1}
                session.flush()
                self.assertFalse(notes.is_current(session, session.scalar(select(Review))))
                row.snapshot = original
        with session_scope() as session:
            session.scalar(select(Result)).snapshot = {'bad': 2}
        self.assertEqual(self.save(data, 409)['code'], 'snapshot_mismatch')
