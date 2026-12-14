"""No daily DB, remote provider or real review journal. PG helper uses the disposable harness only."""
import _isolation  # noqa: F401
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import candidates as candidate_api, notes as notes_api
from app.api.wager_boundary import WagerBoundary
from app.db.session import session_scope
from app.services.forecast import archive, candidates, notes, scoring
from app.services.strategy_lab import review
from test_forecast_archive import chat_data, tracks
from test_forecast_notes import ORIGIN, PATH as REVIEWS, _game, _input, _save
from test_forecast_scoring import DAY, TIP, schedule
from test_memory_store import temp_database

PATH = '/api/statistics/candidates'
POST = PATH + '/propose'


def _fixtures():
    first = _game()
    data = chat_data(str(uuid4()))
    event = data['payload']['events'][0]
    event.update(home_team='Miami Heat', away_team='New York Knicks', commence_time=TIP)
    home, away = event['bookmakers'][0]['markets'][0]['outcomes']
    home.update(selection=event['home_team'])
    away.update(selection=event['away_team'])
    data['payload']['analysis']['a']['spread']['side'] = event['home_team']
    data.update(reply='让分：推荐客队 +2.5', judgments=[dict(event_id='a', market='spread', decision='recommend',
                                                    side='away', line=2.5)])
    p = tracks(archive.archive_chat(**data))['model']
    second = dict(game_id=p['game_id'], game_revision=p['game_revision'], market='spread')
    board = schedule()
    board['games'].append(dict(id=7251, date=DAY, home=event['home_team'], away=event['away_team'],
                               home_score=105, away_score=104, status='Final', starts_at=TIP))
    with patch.object(scoring, 'load_schedule', return_value=board):
        scoring.refresh_results()
    return first, second


def _review(case, params, **edits):
    state = case.http.get(REVIEWS, params=params)
    case.assertEqual(state.status_code, 200, state.text)
    saved = _save(case.http, _input(state.json(), **edits))
    case.assertEqual(saved.status_code, 200, saved.text)
    return saved.json()


def _proposal(case, games):
    for game in games:
        _review(case, game)
    response = case.http.get(PATH)
    case.assertEqual(response.status_code, 200, response.text)
    group, = response.json()['groups']
    case.assertTrue(group['can_submit'], group)
    case.assertEqual(group['sample_n'], 2)
    case.assertEqual({c['role'] for c in group['cases']}, {'support', 'counterexample'})
    return dict(hypothesis_id=group['hypothesis_id'], actor='记录员', confirm=True)


def check_candidates_pg(case):
    from test_wagers_postgres import client

    with TemporaryDirectory() as tmp, patch.object(candidates, 'get_settings') as settings:
        path = Path(tmp) / 'review #1.db'
        settings.return_value.research_journal = path
        log = review.Journal(path)
        body = _proposal(case, _fixtures())
        gate = Barrier(2, timeout=5)

        def post(_):
            http = client()
            try:
                gate.wait()
                return http.post(POST, json=body, headers=ORIGIN)
            finally:
                http.close()

        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(post, range(2)))
        case.assertEqual([r.status_code for r in responses], [200, 200], [r.text for r in responses])
        case.assertEqual(sorted(r.json()['created'] for r in responses), [False, True])
        case.assertEqual(len(log.events()), 1)
        case.assertEqual(log.active(), [])


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (archive, notes, scoring, candidates):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = self.enterContext(patch.object(candidates, 'get_settings')).return_value
        self.config.research_journal = self.root / 'review #1.db'
        self.log = review.Journal(self.config.research_journal)
        app = FastAPI()
        app.add_middleware(WagerBoundary)
        app.include_router(notes_api.router)
        app.include_router(candidate_api.router)
        self.http = self.enterContext(TestClient(app, base_url='http://127.0.0.1:8016', client=('127.0.0.1', 1234)))
        self.games = _fixtures()

    def group(self):
        response = self.http.get(PATH, params={'market': 'spread'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        group, = response.json()['groups']
        return group

    def post(self, data, expected=200):
        response = self.http.post(POST, json=data, headers=ORIGIN)
        self.assertEqual(response.status_code, expected, response.text)
        return response.json()

    def test_evidence_and_annotation_are_separate(self):
        first, second = self.games
        _review(self, first, hypothesis='节奏估计  可能偏低')
        self.assertIsNone(self.group()['hypothesis_id'])
        _review(self, second, hypothesis='节奏估计 可能偏低', support='人工判断为失误')
        _review(self, second | dict(market='total'), hypothesis='节奏估计 可能偏低')
        self.assertEqual(len(self.http.get(PATH).json()['groups']), 2)
        group = self.group()
        self.assertTrue(group['can_submit'])
        contrary, = [c for c in group['cases'] if c['role'] == 'counterexample']
        self.assertEqual(contrary['support'], '人工判断为失误')
        self.assertEqual(self.log.events(), [])
        _review(self, second, category='model', hypothesis='节奏估计 可能偏低')
        self.assertEqual(len(self.http.get(PATH).json()['groups']), 3)
        _review(self, second, status='draft')
        self.assertEqual(self.group()['sample_n'], 1)
        _review(self, first, hypothesis=None, conclusion='只保存备注')
        self.assertFalse(self.http.get(PATH + '?market=spread').json()['groups'])

    def test_missing_mixed_and_corrected_evidence(self):
        first, second = self.games
        body = _proposal(self, self.games)
        _review(self, second, evidence_ids=[])
        self.assertEqual(self.group()['unavailable'], 1)
        self.post(body, 409)
        state = self.http.get(REVIEWS, params=second).json()
        _review(self, second, evidence_ids=[p['id'] for p in state['facts']['predictions']])
        self.assertEqual(self.group()['unavailable'], 1)
        with patch.object(scoring, 'load_schedule', return_value=schedule(105, 1)):
            scoring.refresh_results()
        self.assertEqual(self.group()['unavailable'], 2)
        self.post(body, 409)
        self.assertFalse(self.log.events())

    def test_explicit_proposal_only_and_retries_deduplicate(self):
        body = _proposal(self, self.games)
        self.assertEqual(self.http.post(POST, json=body).status_code, 403)
        for params in ('?market=spread&market=spread', '?market=other', '?journal=x'):
            self.assertEqual(self.http.get(PATH + params).status_code, 422)
        for edit in (dict(confirm=False), dict(confirm=1), dict(confirm='true'), dict(actor=' '), dict(actor='x'*65),
                     dict(actor='Authorization: invalid'), dict(actor='a\nb'), dict(hypothesis_id='A'*64),
                     dict(payload={}), dict(action='approve'), dict(human=True), dict(now=TIP), dict(path='file')):
            self.post(body | edit, 422)
        self.assertEqual(self.http.post(POST + '?approve=1', json=body, headers=ORIGIN).status_code, 422)
        self.post(body | dict(hypothesis_id='0'*64), 409)
        self.assertFalse(self.log.events())
        result = self.post(body)
        self.assertTrue(result['created'])
        self.assertEqual(result['status']['state'], 'proposed')
        self.assertFalse(self.group()['can_submit'])
        _review(self, self.games[0], fact_note='修订私有备注')
        self.assertFalse(self.post(body)['created'])
        event, = self.log.events()
        self.assertEqual(event['action'], 'propose')
        self.assertEqual(event['payload']['status'], 'insufficient_evidence')
        self.assertEqual(len(event['payload']['counterexamples']), 1)
        for field in ('fact_note', 'conclusion', '首次核对', 'reply', '未知', '修订私有备注'):
            self.assertNotIn(field, str(event))
        self.assertFalse(self.log.active())

    def test_manual_key_uses_category_and_never_interprets_free_text(self):
        for game in self.games:
            _review(self, game, category='interaction', hypothesis='轮换否决是否过严')
        self.post(dict(hypothesis_id=self.group()['hypothesis_id'], actor='复盘员', confirm=True))
        event, = self.log.events()
        self.assertEqual(event['payload']['key'], 'forecast_interaction')

    def test_status_replays_lab_verification_approval_and_withdrawal(self):
        self.enterContext(patch.object(review, 'require_evidence'))
        from app.services.strategy_lab import batch
        from test_lab_research import row

        now = datetime.now(UTC)
        start = now - timedelta(days=35)
        reference = review._reference(row(1, start.date().isoformat()))
        origin = review._hypothesis('spread', 'forecast_data', '待核实', [reference], [], 0, '复验未见差异则放弃')
        key = origin['id']
        url = PATH + '/' + key
        self.assertEqual(self.http.get(url).json()['state'], 'absent')
        self.assertEqual(self.http.get(url + '?path=local').status_code, 422)
        self.assertEqual(self.http.get(PATH + '/invalid').status_code, 422)
        self.assertEqual(self.http.post(url, json={'action': 'approve'}, headers=ORIGIN).status_code, 405)
        self.log.append('propose', key, '提议人', origin, now=start + timedelta(days=1))
        cases = [review._reference(row(i+2, (start + timedelta(days=2+i//10)).date().isoformat()))
                 for i in range(120)]
        evidence = dict(hypothesis_id=key, market='spread', protocol=origin['protocol'], result='supported',
                        mode='prospective', method='independent replay', result_ref='private-test-reference',
                        cases=cases, counterexamples=[], rotation_veto=True, settled_directions=40)
        self.log.append('verify', key, '复验人', evidence, human=True, now=now-timedelta(days=2))
        verified = self.http.get(url).json()
        self.assertEqual(verified['state'], 'verified')
        self.assertIsNone(verified['approval_hash'])
        self.log.append('approve', key, '批准人', dict(reason='临时测试', verification_hash=batch.digest(evidence)),
                        human=True, now=now-timedelta(days=1))
        approved = self.http.get(url)
        self.assertEqual(approved.headers['cache-control'], 'no-store')
        self.assertEqual(approved.json()['state'], 'approved')
        self.assertEqual(approved.json()['approval_hash'], batch.digest(self.log.active()[0]))
        self.assertNotIn('private-test-reference', approved.text)
        self.log.append('withdraw', key, '批准人', dict(reason='撤回测试'), human=True)
        withdrawn = self.http.get(url).json()
        self.assertEqual(withdrawn['state'], 'withdrawn')
        self.assertIsNone(withdrawn['approval_hash'])
        self.assertEqual([e['action'] for e in withdrawn['events']], ['propose', 'verify', 'approve', 'withdraw'])
        self.assertEqual(set(withdrawn['events'][-1]), {'sequence', 'actor', 'action', 'recorded_at'})

    def test_proposal_stays_withdrawn_and_damaged_history_blocks_use(self):
        import sqlite3
        from contextlib import closing

        body = _proposal(self, self.games)
        key = body['hypothesis_id']
        url = PATH + '/' + key
        self.post(body)
        self.log.append('withdraw', key, '审核员', dict(reason='人工撤回'), human=True)
        self.assertEqual(self.post(body), dict(created=False, status=self.http.get(url).json()))
        self.assertEqual(self.group()['status']['state'], 'withdrawn')
        self.assertFalse(self.group()['can_submit'])
        self.assertEqual(len(self.log.events()), 2)
        with closing(sqlite3.connect(self.log.path)) as db, db:
            db.execute("UPDATE review_events SET payload='{}' WHERE action='propose'")
        self.assertEqual(self.http.get(url).status_code, 503)
        self.assertEqual(self.http.get(PATH + '/' + '0'*64).status_code, 503)
        self.assertIsNone(self.group()['status'])
        self.post(body, 503)

    def test_unavailable_journal_never_created(self):
        body = _proposal(self, self.games)
        missing = self.root / 'missing.db'
        broken = self.root / 'broken.db'
        broken.write_bytes(b'not a database')
        for path in (None, Path('relative.db'), missing, broken):
            self.config.research_journal = path
            report = self.http.get(PATH).json()
            self.assertFalse(report['journal_available'])
            self.assertFalse(report['groups'][0]['can_submit'])
            self.assertIsNone(report['groups'][0]['status'])
            self.assertEqual(self.post(body, 503)['code'], 'journal_unavailable')
        self.assertFalse(missing.exists())
        self.assertFalse(self.log.events())
