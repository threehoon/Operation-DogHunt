"""History comes from local archives only. HTTP checks are also callable by the isolated PG harness."""
import _isolation  # noqa: F401
import unittest
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.routes.notes import ReviewInput, ReviewQuery
from app.api.routes.timeline import router
from app.db.session import session_scope
from app.models.forecast import AnalysisRun, PredictionRef
from app.models.wagers import ReconciliationRequest, Wager, WagerReconciliation
from app.services.forecast import archive, autonomous, notes, scoring, timeline
from test_forecast_archive import START, chat_data, tracks
from test_forecast_autonomous import ANSWER, prepare
from test_forecast_scoring import CAPTURED, DAY, pregame, schedule
from test_memory_store import temp_database

PATH = '/api/statistics/games'


def check_timeline_pg(case):
    prediction = tracks(pregame())['model']
    key = prediction['game_id']
    path = PATH + '/' + key
    params = dict(game_revision=prediction['game_revision'], prediction_id=prediction['id'], origin='evaluation')
    with patch.object(scoring, 'load_schedule', return_value=schedule()) as local:
        scoring.refresh_results()
        local.return_value = schedule(105, 1)
        scoring.refresh_results()
    listing = case.http.get(PATH, params={'from': DAY, 'to': DAY, 'team': 'BOS', 'result': 'final'})
    case.assertEqual(listing.status_code, 200, listing.text)
    game, = listing.json()['items']
    case.assertEqual(game['result'], 'home_win')
    reply = case.http.get(path, params=params)
    case.assertEqual(reply.status_code, 200, reply.text)
    body = reply.json()
    case.assertEqual(body['game'], game)
    case.assertEqual(body['origin'], 'evaluation')
    selected, = [e for e in body['events'] if e['kind'] == 'prediction' and e['prediction_id'] == prediction['id']]
    case.assertEqual((selected['verdict'], selected['result_revision']), ('win', 2))
    results = [e for e in body['events'] if e['kind'] == 'result']
    case.assertEqual([(e['home_score'], e['current']) for e in results], [(108, False), (105, True)])
    case.assertEqual(case.http.get(path, params=dict(params, prediction_id=str(uuid4()))).status_code, 404)
    case.assertEqual(case.http.get(path, params=dict(params, game_revision=2)).status_code, 404)
    case.assertEqual(case.http.get(path + '?game_revision=1&game_revision=2').status_code, 422)
    case.assertEqual(case.http.get(path).status_code, 422)
    case.assertEqual(case.http.get(path, params=params).json()['events'], body['events'])


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (archive, timeline, scoring):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        app = FastAPI()
        app.include_router(router)
        self.http = self.enterContext(TestClient(app))

    def test_full_result_history(self):
        check_timeline_pg(self)

    def test_daily_stage_program_and_model_evidence(self):
        with session_scope() as session:
            program, model, at = prepare(session)
            autonomous.finish(session, program.id, started_at=at, ended_at=at)
            autonomous.finish(session, model.id, started_at=at, ended_at=model.deadline, reply=ANSWER)
        filters = dict(source='daily', engine='model', market='spread', result='pending')
        item, = self.http.get(PATH, params=filters).json()['items']
        self.assertEqual(item['prediction_count'], 4)
        detail = self.http.get(PATH + '/' + item['game_id'], params=dict(game_revision=1)).json()
        self.assertEqual(item, detail['game'])
        events = detail['events']
        self.assertEqual(len({e['id'] for e in events}), len(events))
        self.assertEqual(sum(e['kind'] == 'slot' for e in events), 6)
        self.assertEqual(sum(e['kind'] == 'snapshot' for e in events), 2)
        rec, = [e for e in events if e.get('decision') == 'recommend']
        self.assertEqual((rec['basis'], rec['phase'], rec['confidence']), ([ANSWER.splitlines()[0]], '60', '高'))
        self.assertEqual(rec['version'], model.version_hash)
        self.assertFalse(rec['first'])
        self.assertEqual(self.http.get(PATH, params=dict(filters, source='chat')).json()['total'], 0)

    def test_reference_wager_history_no_prose_or_fabricated_timestamp(self):
        data = chat_data()
        data.update(reply='PRIVATE_ANSWER', judgments=[dict(event_id='a', market='spread', decision='pass',
                                                        basis=['PRIVATE_BASIS'])])
        data['summary']['session'] = dict(id='PRIVATE_SESSION')
        p = tracks(archive.archive_chat(**data))['model']
        wid = uuid4()
        with session_scope() as session:
            session.add(PredictionRef(prediction_id=UUID(p['id']), marked_at=START - timedelta(minutes=1)))
            w = Wager(id=wid, client_request_id=uuid4(), request_hash='a'*64, game_date=date(2026, 6, 6),
                      home_team='BOS', away_team='LAL', revision=3, created_at=CAPTURED, updated_at=CAPTURED,
                      status='win', settled_at=CAPTURED, market_type='spread', side='away', line=Decimal('2.5'),
                      prediction_id=UUID(p['id']), selection='PRIVATE_SELECTION', notes='PRIVATE_NOTES')
            session.add(w)
            session.flush()
            for version in (1, 2):
                request = uuid4()
                session.add(ReconciliationRequest(client_request_id=request, request_hash='b'*64, receipt={}))
                session.flush()
                session.add(WagerReconciliation(wager_id=wid, version=version, action='confirm', status='win',
                            client_request_id=request,
                            reason='PRIVATE_REASON', actor='local', actual_net=Decimal('20.50'), discrepancy=False,
                            confirmed_at=CAPTURED+timedelta(minutes=version), snapshot={'notes': 'PRIVATE_SNAPSHOT'}))
            session.flush()
            w.reconciliation_version = 2
        game, = self.http.get(PATH + '?source=wager&market=spread').json()['items']
        self.assertEqual(game['wager_count'], 1)
        path = PATH + '/' + p['game_id']
        response = self.http.get(path, params=dict(game_revision=1, origin='comparison', prediction_id=p['id']))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('PRIVATE', response.text)
        events = response.json()['events']
        self.assertTrue(next(e['marked_pregame'] for e in events if e['kind'] == 'reference'))
        self.assertEqual([(e['version'], e['current'], e['actual_net']) for e in events if e['kind']=='reconciliation'],
                         [(1, False, '20.5'), (2, True, '20.5')])
        self.assertEqual((events[-1]['kind'], events[-1]['at'], events[-1]['relation']), ('wager', None, 'watch'))
        self.assertIn('缺少实际成交时间。', events[-1]['reasons'])

    def test_reschedule_pagination_and_scope(self):
        empty = self.http.get(PATH).json()
        self.assertEqual(empty['scope'], {'from': None, 'to': None, 'timezone': 'America/New_York'})
        self.assertTrue(all(v is None for v in empty['filters'].values()))
        prior = tracks(archive.archive_chat(**chat_data()))['model']
        newer = chat_data('new')
        newer['payload']['events'][0]['commence_time'] = (START+timedelta(days=1)).isoformat()
        newer['payload']['fetched_at'] = newer['ended_at'].isoformat()
        archive.archive_chat(**newer)
        page = self.http.get(PATH + '?limit=1').json()
        self.assertEqual((page['total'], page['next_offset'], page['items'][0]['game_revision']), (2, 1, 2))
        old, = self.http.get(PATH + '?offset=1').json()['items']
        self.assertEqual((old['current_revision'], old['game_revision']), (2, 1))
        path = PATH + '/' + prior['game_id']
        wrong = self.http.get(path, params=dict(game_revision=2, prediction_id=prior['id']))
        self.assertEqual(wrong.status_code, 404)
        events = self.http.get(path + '?game_revision=1').json()['events']
        self.assertEqual({e['reason'] for e in events if e['kind'] == 'prediction'}, {'rescheduled'})
        for param in ('source=wager&source=chat', 'result=other', 'from=2026-06-06', 'offset=-1', 'limit=101'):
            self.assertEqual(self.http.get(PATH + '?' + param).status_code, 422)

    def _review(self, game_id, market, category, status):
        key = ReviewQuery(game_id=game_id, game_revision=1, market=market)
        with patch.object(notes, 'transaction', session_scope):
            state = notes.history(key)
            notes.append(ReviewInput(**key.model_dump(), category=category, status=status, client_request_id=uuid4(),
                                     expected_version=state['version'], evidence_hash=state['evidence_hash'],
                                     evidence_ids=[], fact_note='PRIVATE_NOTE'))

    def test_latest_review_same_market_and_no_private_notes(self):
        game_id = tracks(pregame())['model']['game_id']
        with patch.object(scoring, 'load_schedule', return_value=schedule()):
            scoring.refresh_results()
        self._review(game_id, 'spread', 'incident', 'confirmed')
        self._review(game_id, 'spread', 'data', 'draft')
        self.assertEqual(self.http.get(PATH + '?review_status=none').json()['total'], 0)
        self.assertEqual(self.http.get(PATH + '?review_status=none&market=total').json()['total'], 1)
        self._review(game_id, 'total', 'algorithm', 'confirmed')
        for args in ('review_category=incident', 'review_category=data&review_status=confirmed',
                     'review_status=draft&market=total', 'review_status=confirmed&market=spread'):
            self.assertEqual(self.http.get(PATH + '?' + args).json()['total'], 0, args)
        filters = dict(review_status='draft', review_category='data', source='chat', engine='model', team='BOS')
        response = self.http.get(PATH, params=filters)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('PRIVATE', response.text)
        item, = response.json()['items']
        for key in ('review_category', 'review_status'):
            self.assertEqual(response.json()['filters'][key], filters[key])
            self.assertEqual(item[key], filters[key])
        selected, = self.http.get(PATH + '?review_status=confirmed').json()['items']
        self.assertEqual(selected['review_category'], 'algorithm')
        ambiguous, = self.http.get(PATH).json()['items']
        self.assertEqual((ambiguous['review_category'], ambiguous['review_status']), (None, None))

    def test_review_only_market_does_not_invent_a_source(self):
        with patch.object(scoring, 'load_schedule', return_value=schedule()):
            scoring.refresh_results()
        final, = self.http.get(PATH).json()['items']
        self._review(final['game_id'], 'spread', 'data', 'draft')
        url = PATH + '?market=spread&review_status=draft'
        item, = self.http.get(url).json()['items']
        self.assertEqual((item['review_category'], item['sources']), ('data', []))
        for condition in ('source=wager', 'source=chat', 'engine=program'):
            self.assertEqual(self.http.get(url + '&' + condition).json()['total'], 0)

    def test_review_filters_revision_pagination_and_validation(self):
        game_id = tracks(pregame())['model']['game_id']
        with patch.object(scoring, 'load_schedule', return_value=schedule()):
            scoring.refresh_results()
        self._review(game_id, 'spread', 'unknown', 'confirmed')
        with session_scope() as session:
            archive.resolve_game(session, source='odds', source_id='result-game', game_date=date(2026, 6, 8),
                                 home_team='BOS', away_team='LAL', commence_time=CAPTURED + timedelta(hours=20),
                                 observed_at=CAPTURED + timedelta(minutes=1), allow_reschedule=True)
        page = self.http.get(PATH + '?review_status=all&limit=1').json()
        self.assertEqual((page['total'], page['next_offset'], page['filters']['review_status']), (2, 1, 'all'))
        for arg, revision in [('review_status=none', 2), ('review_category=unknown', 1)]:
            page = self.http.get(PATH + '?limit=1&' + arg).json()
            self.assertEqual((page['total'], page['next_offset'], page['items'][0]['game_revision']), (1, None, revision))
        for arg in ('review_category=other', 'review_status=approved', 'review_status=none&review_category=data',
                    'review_category=data&review_category=model', 'review_status=none&review_status=all'):
            self.assertEqual(self.http.get(PATH + '?' + arg).status_code, 422, arg)

    def test_digest_mismatch_rejected(self):
        p = tracks(pregame())['model']
        with session_scope() as session:
            session.scalar(select(AnalysisRun)).snapshot_hash = '0'*64
        reply = self.http.get(PATH + '/' + p['game_id'] + '?game_revision=1')
        self.assertEqual(reply.status_code, 409)
        self.assertEqual(reply.json()['code'], 'snapshot_mismatch')
