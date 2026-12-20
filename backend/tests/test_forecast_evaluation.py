"""Exercise the evaluation endpoint against an isolated database and real archives."""
import _isolation  # noqa: F401
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.evaluation import router
from app.db.session import session_scope
from app.models.forecast import PredictionRef
from app.services.forecast import archive, autonomous, evaluation, scoring, slots
from forecast_day import finals
from test_forecast_archive import START, chat_data, tracks
from test_forecast_autonomous import ANSWER, prepare
from test_forecast_scoring import schedule
from test_memory_store import temp_database

PATH = '/api/statistics/evaluation'


def turn(index, decision, side=None, *, point=2.5, model='offline', confidence=None, marked=False):
    data = chat_data(f'eval-{index}')
    data['ended_at'] += timedelta(seconds=index)
    data['summary'].update(session={'id': 'eval', 'round': index})
    data['summary']['sources']['odds']['fetched_at'] = data['ended_at'].isoformat()
    data['payload']['analysis']['a']['consensus_home_point'] = -point
    prices = data['payload']['events'][0]['bookmakers'][0]['markets'][0]['outcomes']
    prices[0]['point'], prices[1]['point'] = -point, point
    line = (-point if side == 'home' else point) if side else None
    item = dict(event_id='a', market='spread', decision=decision, line=line, side=side, confidence=confidence)
    data.update(model=model, judgments=[item], reply=f'让分：{decision} {side} {line}')
    key = tracks(archive.archive_chat(**data))['model']['id']
    if marked:
        with session_scope() as session:
            session.add(PredictionRef(prediction_id=UUID(key), marked_at=START-timedelta(minutes=10)))
    return key


def score(home=108, revision=0):
    data = schedule(home, revision, date='2026-06-06', starts_at=START.isoformat())
    data['dates'] = ['2026-06-06']
    with patch.object(scoring, 'load_schedule', return_value=data):
        scoring.refresh_results()


def check_evaluation_pg(case):
    with session_scope() as session:
        program, model, at = prepare(session)
        autonomous.finish(session, program.id, started_at=at, ended_at=at)
        autonomous.finish(session, model.id, started_at=at, ended_at=model.deadline, reply=ANSWER)
    with patch.object(scoring, 'load_schedule', return_value=finals(1)):
        scoring.refresh_results()
    response = case.http.get(PATH, params=dict(source='daily', phase='60', engine='model', market='spread'))
    case.assertEqual(response.status_code, 200, response.text)
    group, = response.json()['groups']
    case.assertEqual(group['recommendations']['wins'], 1)
    case.assertEqual(group['samples'][0]['slot_id'], str(model.id))
    case.assertEqual(group['coverage']['sampling'], dict(numerator=1, denominator=1, rate=1))
    case.assertAlmostEqual(group['calibration'][0]['lower'], 0.2065493144)
    case.assertEqual(group['stability']['pairs'], 0)
    case.assertEqual(case.http.get(PATH + '?phase=60&phase=15').status_code, 422)


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (archive, evaluation, scoring):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        app = FastAPI()
        app.include_router(router)
        self.http = self.enterContext(TestClient(app))

    def test_disputed_time_keeps_chat_in_manual_review_only(self):
        data = chat_data('check-time')
        snap = schedule(date='2026-06-06', status=(START-timedelta(minutes=11)).isoformat(), starts_at=None)
        snap.update(dates=['2026-06-06'], fetched_at=data['started_at'].isoformat())
        with patch.object(archive, 'load_schedule', return_value=snap):
            stored = archive.archive_chat(**data, keep_conflicts=True)
        self.assertEqual(stored['reply'], data['reply'])
        self.assertEqual(stored['predictions'], [])
        self.assertEqual(archive.archive_chat(**data, keep_conflicts=True), stored)
        body = self.http.get(PATH, params={'source':'chat'}).json()
        self.assertEqual(body['groups'], [])
        self.assertEqual(body['sources']['manual_reviews'], 1)
        self.assertEqual(body['sources']['recent_reviews'][0]['request_id'], 'check-time')

    def test_decision_filter_after_final_selection(self):
        turn(1, 'recommend', 'away')
        turn(2, 'pass')
        query = dict(source='chat', phase='final', engine='model', market='spread')
        result = self.http.get(PATH, params=dict(query, decision='recommend')).json()
        self.assertEqual(result['sources']['chat_runs'], 2)
        self.assertEqual(result['groups'], [])
        self.assertEqual(self.group(decision='pass', **query)['counts']['pass'], 1)

    def group(self, **query):
        defaults = dict(phase='final', market='spread', engine='model')
        response = self.http.get(PATH, params=defaults | query)
        self.assertEqual(response.status_code, 200, response.text)
        group, = response.json()['groups']
        return group

    def test_withdrawal_with_explanation_and_uncertain_update_replace_old_pick(self):
        from app.services.forecast import references
        from app.services.forecast.conversation import public_decisions
        first = turn(1, 'recommend', 'away')
        for i, (reply, expected) in enumerate([
                ('让分：观望。\n独立估计主队赢 2 分，客队首发未定，撤销上一轮的推荐。', 'pass'),
                ('让分的判断留待进一步确认。', 'unrecognized'),
                ('资料不完整。\n最终让分：观望', 'pass')], 2):
            data = chat_data(f'update-{i}')
            data['ended_at'] += timedelta(seconds=i)
            data['summary']['session'] = {'id': 'eval', 'round': i}
            data.update(kind='update', reply=reply, judgments=public_decisions(data['payload'], reply))
            archive.archive_chat(**data)
            score()
            group = self.group()
            self.assertEqual(group['counts'][expected], 1)
            self.assertEqual(group['recommendations']['losses'], 0)
            with patch.object(references, 'transaction', session_scope):
                self.assertFalse(references.lookup(prediction_id=UUID(first))[0]['final'])
        self.assertEqual(self.group(phase='first')['recommendations']['losses'], 1)

    def test_evaluation_http(self):
        check_evaluation_pg(self)

    def test_pair_reversal_lean_reference_and_result_revision(self):
        a = turn(1, 'recommend', 'home', confidence='高', marked=True)
        b = turn(2, 'lean', 'away', point=3.5)
        before = self.group()['stability']
        self.assertEqual((before['pairs'], before['directional_pairs'], before['scored_pairs']), (1, 1, 0))
        self.assertEqual(before['exclusions'], {'pending_score': 1})
        score()
        group = self.group()
        s = group['stability']
        self.assertEqual((s['reversals'], s['to_pass'], s['line_changes'], s['followups'], s['source_changes']),
                         (1, 1, 1, 1, 1))
        self.assertEqual((s['scored_pairs'], s['first']['wins'], s['final']['losses']), (1, 1, 1))
        self.assertEqual(group['leans']['losses'], 1)
        self.assertEqual(group['simulation']['lean'], dict(settled=1, net=-1, roi=-1))
        self.assertIsNone(group['simulation']['recommend']['net'])
        self.assertEqual(group['samples'][0]['decimal_price'], 1.92)
        self.assertIsNone(group['recommendations']['hit_rate'])
        self.assertEqual(group['samples'][0]['prediction_id'], b)
        self.assertEqual(self.group(phase='reference')['samples'][0]['prediction_id'], a)
        self.assertEqual(group['coverage']['direction']['rate'], 1)
        self.assertEqual(group['coverage']['recommendation']['rate'], 0)
        self.assertIsNone(group['coverage']['sampling']['rate'])
        score(105, 1)
        current = self.group()
        self.assertEqual(current['samples'][0]['result_revision'], 2)
        self.assertEqual(current['leans']['wins'], 1)
        self.assertEqual(current['simulation']['lean'], dict(settled=1, net=0.92, roi=0.92))
        self.assertEqual(current['stability']['first']['losses'], 1)

    def test_final_pass_cannot_revert_after_filter_and_no_synthetic_estimate(self):
        turn(1, 'recommend', 'away')
        turn(2, 'pass', model='changed')
        score()
        first = self.group(phase='first')
        self.assertEqual(first['calibration'][-1]['count'], 1)
        self.assertEqual(first['stability']['line_changes'], 0)
        final = self.group()
        self.assertEqual(final['counts']['pass'], 1)
        self.assertEqual(final['stability']['to_pass'], 1)
        self.assertEqual(final['stability']['directional_pairs'], 0)
        self.assertEqual(final['forecast']['margin']['count'], 0)
        self.assertEqual(final['coverage']['direction']['rate'], 0)
        filtered = self.http.get(PATH, params=dict(phase='final', engine='model', market='spread',
                                                 version=first['version'])).json()
        self.assertEqual(filtered['groups'], [])
        self.assertEqual(filtered['available_versions'][0]['version'], final['version'])
        forecast = self.group(engine='program')['forecast']
        self.assertEqual(forecast['margin'], dict(count=1, mae=0.2, bias=0.2))
        self.assertEqual(forecast['paired'], forecast['margin'])
        self.assertEqual(forecast['market'], dict(count=1, mae=1.5, bias=-1.5))
        self.assertEqual(forecast['winner']['rate'], 1)
        self.assertIsNone(forecast['home']['mae'])

    def test_push_and_insufficient_have_distinct_denominators(self):
        turn(1, 'recommend', 'away', point=4)
        turn(2, 'insufficient')
        score()
        first = self.group(phase='first')
        self.assertEqual(first['recommendations']['pushes'], 1)
        self.assertEqual(first['simulation']['recommend'], dict(settled=1, net=0, roi=0))
        self.assertIsNone(first['recommendations']['hit_rate'])
        self.assertIsNone(first['calibration'][-1]['lower'])
        final = self.group()
        self.assertEqual(final['coverage']['direction']['denominator'], 0)
        self.assertEqual(final['coverage']['recommendation']['denominator'], 1)
        self.assertEqual(final['samples'][0]['coverage']['direction']['reason'], 'insufficient')
        self.assertEqual(self.group(market='total')['counts']['unrecognized'], 1)

    def test_sample_is_input_not_engine_completion(self):
        with session_scope() as session:
            program, model, at = prepare(session)
            autonomous.finish(session, model.id, started_at=at, ended_at=at, outcome='timeout')
            autonomous.finish(session, program.id, started_at=at, ended_at=program.deadline + timedelta(microseconds=1))
            slots.expire(session, at=START+timedelta(days=365))
        for engine, state in [('model', 'failed'), ('program', 'late')]:
            group = self.group(phase='60', engine=engine)
            self.assertEqual(group['counts'][state], 1)
            self.assertEqual(group['coverage']['sampling']['rate'], 1)
            self.assertIsNotNone(group['samples'][0]['staged_at'])
            self.assertIsNone(group['coverage']['recommendation']['rate'])
        disabled = self.group(phase='15')
        self.assertIsNone(disabled['coverage']['sampling']['rate'])
        missed = self.group(phase='15', engine='program')
        self.assertEqual(missed['counts']['missing'], 1)
        self.assertEqual(missed['coverage']['sampling'], dict(numerator=0, denominator=1, rate=0))

    def test_scope_validation_and_distinct_games(self):
        turn(1, 'pass')
        self.assertEqual(self.http.get(PATH).json()['game_count'], 1)
        data = self.http.get(PATH + '?from=2026-06-06&to=2026-06-06').json()
        self.assertEqual(data['scope']['timezone'], 'America/New_York')
        self.assertEqual(data['game_count'], 1)
        self.assertEqual(self.http.get(PATH + '?from=2026-06-05&to=2026-06-05').json()['groups'], [])
        for invalid in ['phase=15&source=chat', 'phase=15&protocol=chat-v1', 'market=other', 'version=abc',
                        'from=2026-06-06', 'extra=x', 'start=2026-06-06&to=2026-06-06']:
            self.assertEqual(self.http.get(PATH + '?' + invalid).status_code, 422, invalid)
