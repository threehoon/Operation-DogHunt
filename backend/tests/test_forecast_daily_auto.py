"""每日自动预测：窗口、预算、模型失败、归档与 API 的离线回归。"""
import _isolation  # noqa: F401
import unittest
import threading
import json
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
from sqlalchemy import select
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.evaluation import router as evaluation_router
from app.api.routes.predictions import router as predictions_router
from app.core.config import Settings
from app.db.session import session_scope
from app.models.forecast import AnalysisRun, Prediction
from app.models.forecast_budget import BudgetClaim, ProviderBudget, TaskBudget
from app.models.slots import AnalysisSlot
from app.services.forecast import archive, conversation, daily_auto, daily_invoke, evaluation, pregame, scoring, worker
from forecast_day import AT, DAY, finals, observe, schedule
from test_forecast_autonomous import ANSWER
from test_memory_store import temp_database

EVAL_PATH = '/api/statistics/evaluation'
DAILY_ANSWER = ('理由：规则引擎未识别出优势。\n反证：样本与盘口可能变化。\n不确定项：资料未提供。\n'
                '最终让分：观望\n最终大小分：观望')


def make_settings(**overrides):
    values = dict(
        _env_file=None, environment='test', forecast_daily_auto=True,
        forecast_daily_approval_ref='offline daily test approval',
        forecast_daily_max_calls=20,
        forecast_daily_interval_seconds=25, forecast_daily_workers=1,
        model_base_url='https://model.example/v1', model_api_key='test-key', model_name='offline-model',
        chat_price_input_per_million=0, chat_price_output_per_million=0,
    )
    values.update(overrides)
    return Settings(**values)


class DailyAutoBase(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        daily_auto.reset_state()
        self.addCleanup(daily_auto.reset_state)
        for module in (daily_auto, worker, archive, scoring, evaluation):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        self.settings = make_settings()
        self.now = [AT - timedelta(seconds=30)]
        self.enterContext(patch.object(daily_auto, '_utcnow', lambda: self.now[0]))

    def run_tick(self, count=1, *, settings=None, now=None):
        settings = settings or self.settings
        if now is not None:
            self.now[0] = now
        records, at = observe(60, count=count)
        with patch.object(daily_auto.local_day, 'inputs', return_value=records):
            result = daily_auto.tick_once(settings)
        self.assertTrue(daily_auto.wait_idle(10))
        return result



class DailyAutoTickTests(DailyAutoBase):
    def test_loader_reads_official_events_and_respects_fallback_switch(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.schemas.odds import OddsExtras
        from app.services.forecast import local_day
        records, _ = observe(60, count=1)
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / 'board').mkdir()
        (root / 'board/snapshot.json').write_text(json.dumps(records['odds']))
        extras = OddsExtras(status='running', started_at=AT.isoformat(), steps={'injuries': {'status': 'pending'}})
        for key, value in dict(load_schedule=records['schedule'], load_team_stats=None, load_season=None,
                               read_extras=extras, get_settings=make_settings(injury_fallback=False)).items():
            self.enterContext(patch.object(local_day, key, return_value=value))
        with patch.object(local_day, 'SNAPSHOT_ROOT', root), patch.object(local_day, 'load_injuries') as backup, \
                patch.object(local_day, 'load_reports', return_value={'day-9700': {}}) as official:
            inputs = local_day.inputs()
        backup.assert_not_called()
        self.assertIsNone(inputs['injuries'])
        self.assertEqual(inputs['injuries_pending_since'], AT.isoformat())
        self.assertEqual(official.call_args.args[0][0].id, 'day-9700')
        self.assertEqual(inputs['official_reports'], {'day-9700': {}})

    def test_manual_refresh_waits_for_background_report_only_with_time_to_retry(self):
        from app.services.strategy_lab.sampling import stamp
        records, _ = observe(60, count=1)
        board = records['odds']
        self.now[0] = AT - timedelta(seconds=200)
        records['injuries_pending_since'] = stamp(self.now[0])
        board['fetched_at'] = board['capture_completed_at'] = stamp(AT - timedelta(seconds=220))
        for market in board['raw_events'][0]['bookmakers'][0]['markets']:
            market['last_update'] = board['fetched_at']
        daily_auto.set_scheduler_running(True)
        settings = make_settings(forecast_daily_approval_ref='', injury_fallback=False)
        with patch.object(daily_auto.local_day, 'inputs', return_value=records), \
                patch.object(worker, 'tick', wraps=worker.tick) as tick:
            result = daily_auto.tick_once(settings, refresh_allowed=False)
            self.assertEqual(result['tick']['completed'], [])
            self.assertIsNone(tick.call_args.args[1]['injuries'])
            self.assertEqual(tick.call_args.kwargs['poll_seconds'], 25)
            self.now[0] += timedelta(seconds=25)
            records['injuries_pending_since'] = None
            result = daily_auto.tick_once(settings, refresh_allowed=False)
            self.assertEqual(len(result['tick']['completed']), 1)

    def test_wait_never_loses_expiring_quote_or_deadline(self):
        from app.services.strategy_lab.sampling import stamp
        now = AT - timedelta(seconds=240)
        records = dict(injuries_pending_since=stamp(now))
        quotes = dict(spreads=dict(age_seconds=5), totals=dict(age_seconds=5))
        evidence = dict(quotes={worker.protocol.BOOK: quotes})
        self.assertTrue(worker._awaiting_report(records, evidence, now, AT, 30))
        self.assertFalse(worker._awaiting_report(records, evidence, now, AT, None))
        self.assertFalse(worker._awaiting_report(records, evidence, now, now+timedelta(seconds=120), 30))
        self.assertFalse(worker._awaiting_report(records, evidence, now+timedelta(seconds=60), AT, 30))
        quotes['totals']['age_seconds'] = 890
        self.assertFalse(worker._awaiting_report(records, evidence, now, AT, 30))

    def test_before_window_registers_without_calling_model(self):
        invoke = Mock()
        with patch.object(daily_auto.daily_invoke, 'make_invoke', return_value=invoke):
            result = self.run_tick(now=AT - timedelta(hours=2))
        self.assertEqual(result['dispatched'], [])
        self.assertEqual(result['skipped'], [])
        self.assertEqual(int(result['tick']['registered']), 6)
        invoke.assert_not_called()
        with session_scope() as session:
            self.assertEqual(len(list(session.scalars(select(AnalysisSlot)))), 6)
            self.assertEqual(len(list(session.scalars(select(BudgetClaim)))), 0)
            self.assertEqual(len(list(session.scalars(select(ProviderBudget)))), 1)

    def test_window_locks_program_and_dispatches_model_once_with_daily_budget(self):
        records, at = observe(60, count=1)
        invoke = Mock(return_value=worker.Answer(DAILY_ANSWER, None))
        calls = []

        def fake_make(settings):
            def spy(**kwargs):
                calls.append(kwargs)
                with session_scope() as session:
                    claim = session.get(BudgetClaim, kwargs['request_id'])
                    self.assertIsNotNone(claim)
                    self.assertEqual(claim.state, 'reserved')
                    self.assertEqual(claim.provider, 'daily-chat')
                return invoke(**kwargs)
            return spy

        with patch.object(daily_auto.local_day, 'inputs', return_value=records), \
                patch.object(daily_auto, 'load_schedule', return_value=schedule(1)), \
                patch.object(daily_auto.daily_invoke, 'make_invoke', side_effect=fake_make):
            result = daily_auto.tick_once(self.settings)
            self.assertTrue(daily_auto.wait_idle(10))
            self.assertEqual(len(result['dispatched']), 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]['provider'], 'daily-chat')
            self.assertEqual(calls[0]['model'], 'offline-model')

            report = daily_auto.today(DAY, settings=self.settings)
            self.assertTrue(report['schedule_available'])
            self.assertEqual(report['day'], DAY)
            game = report['games'][0]
            self.assertEqual(game['status'], 'completed')
            self.assertEqual(game['rules']['markets']['spread']['decision'], 'pass')
            self.assertEqual(game['ai']['state'], 'done')
            self.assertEqual(game['ai']['answer'], DAILY_ANSWER)
            self.assertEqual(game['ai']['model'], 'offline-model')
            # 同窗口重复 tick 不再发请求，也不重复扣费。
            second = daily_auto.tick_once(self.settings)
            self.assertTrue(daily_auto.wait_idle(10))
            self.assertEqual(second['tick']['model_ready'], [])
            self.assertEqual(len(calls), 1)

        with session_scope() as session:
            slots_ = list(session.scalars(select(AnalysisSlot).order_by(AnalysisSlot.offset_minutes)))
            program = next(s for s in slots_ if s.engine == 'program' and s.offset_minutes == 60)
            model = next(s for s in slots_ if s.engine == 'model' and s.offset_minutes == 60)
            self.assertEqual(program.state, 'locked')
            self.assertEqual(model.state, 'locked')
            self.assertIsNotNone(model.run_id)
            runs = list(session.scalars(select(AnalysisRun).where(AnalysisRun.id == model.run_id)))
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0].outcome, 'done')
            self.assertEqual(runs[0].reply, DAILY_ANSWER)
            self.assertTrue(runs[0].versions['prompt_sha256'])
            self.assertTrue(runs[0].versions['knowledge']['sha256'])
            claims = list(session.scalars(select(BudgetClaim)))
            self.assertEqual(len(claims), 1)
            self.assertEqual(claims[0].state, 'success')
            self.assertIsNone(claims[0].actual_cost)
            self.assertEqual(len(list(session.scalars(select(ProviderBudget)))), 1)
            self.assertEqual(len(list(session.scalars(select(TaskBudget)))), 1)
            preds = list(session.scalars(select(Prediction).where(Prediction.engine == 'model')))
            self.assertTrue(preds)

        # status 展示预算用量与计数
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            status = daily_auto.status(settings=self.settings)
        self.assertEqual(status['today']['planned'], 1)
        self.assertEqual(status['today']['ai_done'], 1)
        self.assertEqual(status['model']['used_calls'], 1)
        self.assertTrue(status['model']['enabled'], status['model'])

    def test_daily_call_limit_allows_only_one_model_request(self):
        settings = make_settings(forecast_daily_max_calls=1)
        invoke = Mock(return_value=worker.Answer(DAILY_ANSWER, None))
        with patch.object(daily_auto.daily_invoke, 'make_invoke', return_value=invoke):
            result = self.run_tick(count=2, settings=settings)
        self.assertEqual(result['day'], DAY)
        self.assertEqual(invoke.call_count, 1)
        with session_scope() as session:
            claims = list(session.scalars(select(BudgetClaim)))
            self.assertEqual(len(claims), 1)
            self.assertEqual(claims[0].state, 'success')
            model_slots = [s for s in session.scalars(select(AnalysisSlot)) if s.engine == 'model' and s.offset_minutes == 60]
            self.assertEqual(len(model_slots), 2)
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(2)):
            report = daily_auto.today(DAY, settings=settings)
        states = sorted(g['ai']['state'] for g in report['games'])
        self.assertEqual(states, ['done', 'limit'])
        limited = next(g for g in report['games'] if g['ai']['state'] == 'limit')
        self.assertIn('每日模型调用次数上限', limited['ai']['message'])
        self.assertEqual(limited['rules']['status'], 'completed')
        self.assertTrue(limited['rules']['markets']['spread']['decision'])

    def test_count_mode_replaces_disabled_track_before_window_and_deduplicates_versions(self):
        self.run_tick(now=AT - timedelta(hours=5), settings=make_settings(forecast_daily_approval_ref=''))
        self.run_tick(now=AT - timedelta(hours=4))
        with session_scope() as session:
            rows = list(session.scalars(select(AnalysisSlot)))
            self.assertEqual(len(rows), 8)
            self.assertEqual([r.offset_minutes for r in rows if r.state == 'superseded'], [60])
            self.assertEqual(sum(r.state == 'pending' for r in rows), 4)
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            self.assertEqual(daily_auto.today(DAY, settings=self.settings)['games'][0]['ai']['state'], 'waiting')
        invoke = Mock(return_value=worker.Answer(DAILY_ANSWER, None))
        with patch.object(daily_invoke, 'make_invoke', return_value=invoke):
            self.run_tick(now=AT - timedelta(seconds=30))
            daily_auto.reset_state()
            self.run_tick(now=AT - timedelta(seconds=20), settings=make_settings(model_name='changed'))
        invoke.assert_called_once()
        with session_scope() as session:
            self.assertEqual(len(list(session.scalars(select(BudgetClaim)))), 1)
            states = list(session.scalars(select(AnalysisSlot.state).filter_by(engine='model', offset_minutes=60)))
            self.assertIn('disabled', states)
            self.assertIn('locked', states)
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            self.assertEqual(daily_auto.today(DAY, settings=self.settings)['games'][0]['ai']['state'], 'done')

    def test_timeout_consumes_daily_attempt_after_restart_until_et_midnight(self):
        settings = make_settings(forecast_daily_max_calls=1)
        invoke = Mock(side_effect=TimeoutError())
        with patch.object(daily_invoke, 'make_invoke', return_value=invoke):
            self.run_tick(settings=settings)
            daily_auto.reset_state()
            self.run_tick(count=2, settings=settings)
        invoke.assert_called_once()
        _, midnight = daily_auto._day_bounds(DAY)
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(2)):
            today = daily_auto.status(settings=settings, now=midnight-timedelta(seconds=1))['model']
            tomorrow = daily_auto.status(settings=settings, now=midnight)['model']
        self.assertEqual((today['limit_mode'], today['used_calls'], today['remaining_calls']), ('calls', 1, 0))
        self.assertTrue(today['limit_reached'])
        self.assertIsNone(today['used_cost'])
        self.assertEqual((tomorrow['used_calls'], tomorrow['remaining_calls']), (0, 1))

    def test_missing_approval_or_model_never_calls_model(self):
        for overrides, reason in (
            (dict(forecast_daily_approval_ref=''), 'no_approval'),
            (dict(model_api_key=''), 'model_not_configured'),
        ):
            with self.subTest(reason=reason):
                daily_auto.reset_state()
                settings = make_settings(**overrides)
                invoke = Mock()
                with patch.object(daily_auto.daily_invoke, 'make_invoke', return_value=invoke):
                    result = self.run_tick(now=AT - timedelta(seconds=30), settings=settings)
                invoke.assert_not_called()
                self.assertEqual(result['dispatched'], [])
                with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
                    report = daily_auto.today(DAY, settings=settings)
                ai = report['games'][0]['ai']
                self.assertEqual(ai['state'], 'disabled')
                self.assertEqual(ai['blocked_reason'], reason)
                self.assertEqual(ai['ready'], False)
                with session_scope() as session:
                    self.assertEqual(len(list(session.scalars(select(BudgetClaim)))), 0)

    def test_model_timeout_still_shows_program_conclusion_and_settles_usage(self):
        def fail(**kwargs):
            raise TimeoutError('model timeout')

        with patch.object(daily_auto.daily_invoke, 'make_invoke', return_value=fail):
            self.run_tick()
        with session_scope() as session:
            claims = list(session.scalars(select(BudgetClaim)))
            self.assertEqual(len(claims), 1)
            self.assertEqual(claims[0].state, 'timeout')
            self.assertIsNone(claims[0].actual_cost)
            model = next(s for s in session.scalars(select(AnalysisSlot)) if s.engine == 'model' and s.offset_minutes == 60)
            self.assertEqual(model.state, 'failed')
            self.assertEqual(model.reason, 'timeout')
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            report = daily_auto.today(DAY, settings=self.settings)
        game = report['games'][0]
        self.assertEqual(game['rules']['status'], 'completed')
        self.assertTrue(game['rules']['markets']['spread'])
        self.assertEqual(game['ai']['state'], 'timeout')
        self.assertIsNone(game['ai']['answer'])
        self.assertIn('超时', game['ai']['message'])

    def test_reply_changing_rule_decision_is_rejected(self):
        with patch.object(daily_auto.daily_invoke, 'make_invoke',
                          return_value=Mock(return_value=worker.Answer(DAILY_ANSWER, None))):
            self.run_tick()
        with session_scope() as session:
            model = next(s for s in session.scalars(select(AnalysisSlot))
                         if s.engine == 'model' and s.offset_minutes == 60)
            snapshot = model.snapshot
        daily_invoke._verify_reply(snapshot, DAILY_ANSWER)
        with self.assertRaises(ValueError):
            daily_invoke._verify_reply(snapshot, ANSWER)

    def test_lean_reply_must_copy_card_side_line_and_confidence(self):
        with patch.object(daily_auto.daily_invoke, 'make_invoke',
                          return_value=Mock(return_value=worker.Answer(DAILY_ANSWER, None))):
            self.run_tick()
        with session_scope() as session:
            model = next(s for s in session.scalars(select(AnalysisSlot))
                         if s.engine == 'model' and s.offset_minutes == 60)
            snapshot = deepcopy(model.snapshot)
        event = snapshot['events'][0]
        card = snapshot['analysis'][event['id']]
        card['spread'] = {'status': 'lean', 'side': event['home_team'], 'point': -2.5, 'confidence': '高'}
        card['total'] = {'status': 'lean', 'side': 'Under', 'point': 220, 'confidence': '中'}
        lean = ('理由：规则引擎倾向主队让分与小分。\n反证：样本与盘口可能变化。\n不确定项：资料未提供。\n'
                '最终让分：倾向 主队 -2.5，把握高\n最终大小分：倾向 小分 220，把握中')
        daily_invoke._verify_reply(snapshot, lean)
        changed = (
            lean.replace('主队 -2.5', '客队 -2.5'),
            lean.replace('主队 -2.5', '主队 -3.5'),
            lean.replace('把握高', '把握中'),
            lean.replace('倾向 主队 -2.5，把握高', '推荐 主队 -2.5，把握高'),
            lean.replace('小分 220', '大分 220'),
            lean.replace('\n最终大小分：倾向 小分 220，把握中', ''),
        )
        for text in changed:
            with self.subTest(text=text), self.assertRaises(ValueError):
                daily_invoke._verify_reply(snapshot, text)

        snapshot['analysis'][event['id']] = {}
        daily_invoke._verify_reply(snapshot, DAILY_ANSWER.replace(
            '最终大小分：观望', '最终大小分：资料不足').replace('最终让分：观望', '最终让分：资料不足'))
        with self.assertRaises(ValueError):
            daily_invoke._verify_reply(snapshot, DAILY_ANSWER)

    def test_make_invoke_checks_reply_before_returning_an_answer(self):
        with patch.object(daily_auto.daily_invoke, 'make_invoke',
                          return_value=Mock(return_value=worker.Answer(DAILY_ANSWER, None))):
            self.run_tick()
        with session_scope() as session:
            model = session.scalars(select(AnalysisSlot)
                                    .where(AnalysisSlot.engine == 'model')
                                    .where(AnalysisSlot.offset_minutes == 60)).one()
            snapshot, versions, deadline = model.snapshot, model.versions, model.deadline

        def request(reply):
            async def send(settings, messages, system):
                return SimpleNamespace(reply=reply,
                                       usage=SimpleNamespace(input_tokens=100, output_tokens=20))
            return send

        def invoke_for(reply):
            call = daily_invoke.make_invoke(self.settings, clock=lambda: self.now[0], request=request(reply))
            return call(provider='daily-chat', model=versions['model'], request_id=uuid4(),
                        snapshot=snapshot, versions=versions, deadline=deadline, max_cost=Decimal(0))

        answer = invoke_for(DAILY_ANSWER)
        self.assertEqual(answer.reply, DAILY_ANSWER)
        self.assertIsNone(answer.cost)
        with self.assertRaisesRegex(ValueError, 'changed the rule decision'):
            invoke_for(ANSWER)

    def test_scheduled_refresh_obeys_cooldown(self):
        with patch.object(daily_auto.board, 'refresh_board') as refresh:
            first = daily_auto._scheduled_refresh(self.settings)
            second = daily_auto._scheduled_refresh(self.settings)
        self.assertEqual(first['status'], 'ok')
        self.assertEqual(second['status'], 'cooldown')
        self.assertEqual(refresh.call_count, 1)

    def test_one_day_from_scheduler_to_corrected_learning_report(self):
        from datetime import date
        from app.models.learning import LearningDay
        from app.services.forecast.learning import job, reflection

        invoke = Mock(return_value=worker.Answer(DAILY_ANSWER, None))
        final = finals(1)
        self.settings.forecast_learning = True
        with (patch.object(daily_auto.daily_invoke, 'make_invoke', return_value=invoke),
              patch.object(job, 'transaction', session_scope),
              patch.object(reflection, 'transaction', session_scope),
              patch.object(job, 'load_schedule', return_value=final)):
            self.run_tick()
            self.run_tick()
            invoke.assert_called_once()
            job.tick(self.settings)
            job.tick(self.settings)
            day = date.fromisoformat(DAY)
            with session_scope() as s:
                row = s.get(LearningDay, day)
                self.assertTrue(row.report['complete'])
                self.assertEqual((row.report['games'], row.report['finals'], row.report['missed']), (1, 1, 0))
                before = row.digest
            final['games'][0]['home_score'] += 1
            final['capture_completed_at'] = (AT + timedelta(hours=6)).isoformat()
            job.tick(self.settings)
            with session_scope() as s:
                row = s.get(LearningDay, day)
                self.assertNotEqual(row.digest, before)
                self.assertEqual(row.report['finals'], 1)

    def test_daily_snapshot_enters_evaluation_report(self):
        with patch.object(daily_auto.daily_invoke, 'make_invoke',
                          return_value=Mock(return_value=worker.Answer(DAILY_ANSWER, None))):
            self.run_tick()
        with patch.object(scoring, 'load_schedule', return_value=finals(1)):
            scoring.refresh_results()
        app = FastAPI()
        app.include_router(evaluation_router)
        with TestClient(app) as http:
            response = http.get(EVAL_PATH, params=dict(source='daily', phase='60', engine='model', market='spread'))
        self.assertEqual(response.status_code, 200, response.text)
        groups = response.json()['groups']
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group['counts']['expected'], 1)
        self.assertEqual(group['counts']['pass'], 1)
        self.assertEqual(group['counts']['completed'], 1)
        self.assertEqual(group['coverage']['sampling']['numerator'], 1)
        self.assertEqual(group['coverage']['sampling']['denominator'], 1)
        self.assertEqual(group['coverage']['sampling']['rate'], 1)
        self.assertEqual(group['recommendations']['wins'], 0)
        sample = group['samples'][0]
        self.assertEqual(sample['decision'], 'pass')
        self.assertIsNotNone(sample['slot_id'])
        self.assertEqual(sample['state'], 'locked')


class DailyAutoReviewFixTests(DailyAutoBase):
    def test_scheduled_cooldown_keeps_last_result_and_manual_rejection_does_not_burn_cooldown(self):
        with patch.object(daily_auto.board, 'refresh_board', return_value=Mock()) as refresh:
            first = daily_auto._scheduled_refresh(self.settings)
            second = daily_auto._scheduled_refresh(self.settings)
            self.assertEqual((first['status'], first['source']), ('ok', 'auto'))
            self.assertEqual((second['status'], second['source']), ('cooldown', 'auto'))
            self.assertEqual(refresh.call_count, 1)
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            status = daily_auto.status(settings=self.settings, now=self.now[0])
        self.assertEqual(status['last_refresh']['status'], 'ok')
        self.assertEqual(status['last_refresh']['source'], 'auto')

        daily_auto.reset_state()
        calls = 0

        def flaky_board():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise daily_auto.board.OddsRefreshError('no key', 503)
            return Mock()

        with patch.object(daily_auto.board, 'refresh_board',
                          side_effect=flaky_board) as refresh:
            failed = daily_auto._scheduled_refresh(self.settings)
            self.assertEqual(failed['status'], 'failed')
            self.assertIsNone(daily_auto._state['last_refresh_attempt_at'])
            retried = daily_auto._scheduled_refresh(self.settings)
            self.assertEqual(retried['status'], 'ok')
            self.assertEqual(refresh.call_count, 2)

        daily_auto.reset_state()
        with patch.object(daily_auto.board, 'refresh_board',
                          side_effect=daily_auto.board.OddsRefreshError('wait', 429)):
            rejected = daily_auto._scheduled_refresh(self.settings)
        self.assertEqual(rejected['status'], 'cooldown')
        self.assertIsNone(daily_auto._state['last_refresh'])
        self.assertIsNone(daily_auto._state['last_refresh_attempt_at'])

        daily_auto.reset_state()
        with patch.object(daily_auto.board, 'refresh_board',
                          side_effect=[daily_auto.board.OddsRefreshError('busy', 409), Mock()]) as refresh:
            with self.assertRaises(daily_auto.DailyRefreshError) as caught:
                daily_auto.refresh(self.settings)
            self.assertEqual(caught.exception.status_code, 409)
            self.assertIsNone(daily_auto._state['last_refresh_attempt_at'])
            self.assertEqual(daily_auto._state['last_refresh']['source'], 'manual')
            self.assertEqual(daily_auto._state['last_refresh']['status'], 'cooldown')
            self.assertEqual(refresh.call_count, 1)
            result = daily_auto._scheduled_refresh(self.settings)
            self.assertEqual(result['status'], 'ok')
            self.assertEqual(refresh.call_count, 2)

    def test_unverifiable_inputs_do_not_trigger_automatic_refresh_but_window_incomplete_does(self):
        with patch.object(daily_auto.local_day, 'inputs', side_effect=ValueError('missing schedule')), \
                patch.object(daily_auto.board, 'refresh_board') as refresh:
            blocked = daily_auto.tick_once(self.settings)
        self.assertEqual(blocked['problem'], '等待赛程与盘口快照。')
        self.assertIsNone(blocked['refresh'])
        self.assertFalse(blocked['refreshed'])
        refresh.assert_not_called()
        self.assertIsNone(daily_auto._state['last_refresh'])

        daily_auto.reset_state()
        incomplete = {'incomplete': [('slot', 'missing')], 'model_ready': [], 'registered': [],
                      'expired': [], 'completed': []}
        complete = {'incomplete': [], 'model_ready': [], 'registered': [], 'expired': [], 'completed': []}
        with patch.object(daily_auto.local_day, 'inputs', return_value={'schedule': schedule(1)}), \
                patch.object(daily_auto.worker, 'tick', side_effect=[incomplete, complete]) as tick_call, \
                patch.object(daily_auto.board, 'refresh_board') as refresh:
            result = daily_auto.tick_once(self.settings)
        refresh.assert_called_once_with()
        self.assertEqual(tick_call.call_count, 2)
        self.assertTrue(result['refreshed'])
        self.assertEqual((result['refresh']['status'], result['refresh']['source']), ('ok', 'auto'))
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            status = daily_auto.status(settings=self.settings)
        self.assertEqual((status['last_refresh']['status'], status['last_refresh']['source']), ('ok', 'auto'))

    def test_successful_auto_refresh_reloads_odds_before_the_deadline(self):
        fresh, captured_at = observe(60, count=1)
        self.now[0] = captured_at + timedelta(seconds=30)
        inputs = dict(fresh, odds=None)

        def get_inputs():
            return dict(inputs)

        def refresh():
            inputs['odds'] = fresh['odds']

        with (patch.object(daily_auto.local_day, 'inputs', side_effect=get_inputs) as read,
              patch.object(daily_auto.board, 'refresh_board', side_effect=refresh)):
            result = daily_auto.tick_once(make_settings(forecast_daily_approval_ref=''))
        self.assertTrue(result['refreshed'])
        self.assertEqual(read.call_count, 2)
        self.assertEqual(result['tick']['incomplete'], [])
        with session_scope() as session:
            slot = session.scalar(select(AnalysisSlot).filter_by(offset_minutes=60, engine='program'))
            self.assertEqual(slot.state, 'locked')

    def test_version_change_after_deadline_keeps_locked_prediction_visible(self):
        records, _ = observe(60, count=1)
        invoke = Mock(return_value=worker.Answer(DAILY_ANSWER, None))
        with patch.object(daily_auto.local_day, 'inputs', return_value=records), \
                patch.object(daily_auto, 'load_schedule', return_value=schedule(1)), \
                patch.object(daily_auto.daily_invoke, 'make_invoke', return_value=invoke):
            first = daily_auto.tick_once(self.settings)
            self.assertTrue(daily_auto.wait_idle(10))
        self.assertEqual(len(first['dispatched']), 1)
        with session_scope() as session:
            rows = list(session.scalars(select(AnalysisSlot).where(
                AnalysisSlot.offset_minutes == 60, AnalysisSlot.engine == 'program')))
            self.assertEqual(len(rows), 1)
            changed_versions = {**deepcopy(rows[0].versions), 'knowledge': 'changed-after-lock'}

        self.now[0] = AT + timedelta(seconds=1)
        with patch.object(daily_auto, '_versions_now', return_value=changed_versions), \
                patch.object(daily_auto.local_day, 'inputs', return_value=records), \
                patch.object(daily_auto.board, 'refresh_board') as refresh:
            second = daily_auto.tick_once(self.settings)
        refresh.assert_not_called()
        self.assertIsNone(second['problem'])
        with session_scope() as session:
            rows = list(session.scalars(select(AnalysisSlot).where(
                AnalysisSlot.offset_minutes == 60, AnalysisSlot.engine == 'program')))
            self.assertEqual(len(rows), 2)
            latest_slot = max(rows, key=lambda slot: slot.registered_at)
            self.assertEqual((latest_slot.state, latest_slot.reason), ('missing', 'registered_after_deadline'))
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            report = daily_auto.today(DAY, settings=self.settings, now=self.now[0])
        self.assertEqual(len(report['games']), 1)
        game = report['games'][0]
        self.assertEqual(game['status'], 'completed')
        self.assertEqual(game['rules']['status'], 'completed')
        self.assertEqual(game['rules']['markets']['spread']['decision'], 'pass')
        self.assertEqual(game['ai']['state'], 'done')
        self.assertEqual(game['ai']['answer'], DAILY_ANSWER)

    def test_shutdown_rejects_new_ticks_and_waits_for_inflight_tick(self):
        settings = make_settings(forecast_daily_approval_ref='')
        records, _ = observe(60, count=1)
        started = threading.Event()
        release = threading.Event()

        def slow_inputs():
            started.set()
            release.wait(2)
            return records

        tick_result: list[dict] = []
        with patch.object(daily_auto.local_day, 'inputs', side_effect=slow_inputs):
            worker_thread = threading.Thread(target=lambda: tick_result.append(daily_auto.tick_once(settings)))
            worker_thread.start()
            try:
                self.assertTrue(started.wait(2))
                self.assertFalse(daily_auto.shutdown(timeout=0.0))
            finally:
                release.set()
                worker_thread.join(5)
            self.assertFalse(worker_thread.is_alive())
            self.assertNotIn('stopped', tick_result[0])
            self.assertTrue(daily_auto.shutdown(timeout=2.0))
            with patch.object(daily_auto.local_day, 'inputs') as inputs:
                stopped = daily_auto.tick_once(settings)
            inputs.assert_not_called()
            self.assertTrue(stopped['stopped'])


class DailyApiTests(DailyAutoBase):
    def setUp(self):
        super().setUp()
        app = FastAPI()
        app.include_router(predictions_router, prefix='/api/v1')
        app.dependency_overrides[__import__('app.core.config', fromlist=['get_settings']).get_settings] = \
            lambda: self.settings
        self.http = self.enterContext(TestClient(app))

    def test_preview_and_automatic_review_compare_the_same_game(self):
        early, early_at = observe(240, count=2)
        current, current_at = observe(60, count=2)
        total = current['odds']['raw_events'][0]['bookmakers'][0]['markets'][1]
        old_line = total['outcomes'][0]['point']
        for row in total['outcomes']:
            row['point'] = old_line + 2
        path = '/api/v1/predictions/preview/9700'
        with patch.object(daily_auto, 'load_schedule', return_value=early['schedule']), \
                patch.object(daily_auto.local_day, 'inputs', return_value=early), \
                patch.object(daily_auto.board, 'refresh_board') as refresh:
            self.now[0] = early_at
            initial = self.http.post(path, params={'day': DAY})
            self.assertEqual(initial.status_code, 200, initial.text)
            self.assertEqual(initial.headers['cache-control'], 'no-store')
            self.assertEqual(initial.json()['markets']['total']['line'], old_line)
            self.assertEqual(self.http.post(path, params={'day': DAY}).json(), initial.json())
            early_day = self.http.get('/api/v1/predictions/today').json()
            self.assertEqual(early_day['games'][0]['preview'], initial.json())
            self.assertEqual(early_day['games'][0]['status'], 'waiting')
            self.assertIsNone(early_day['games'][1]['preview'])
            refresh.assert_not_called()
        with session_scope() as session:
            run = session.scalar(select(AnalysisRun).where(AnalysisRun.source == pregame.SOURCE))
            self.assertEqual(len(session.scalars(select(AnalysisRun)).all()), 1)
            self.assertEqual(session.scalars(select(Prediction)).all(), [])
            snapshot = deepcopy(run.snapshot)
            snapshot.update(stale=False)
        chat_at = early_at + timedelta(seconds=1)
        reply = '最终大小分：观望'
        archive.archive_chat(request_id='before-final', payload=snapshot, reply=reply, outcome='done',
                             started_at=early_at, ended_at=chat_at, model='test', summary={}, kind='analysis',
                             judgments=conversation.public_decisions(snapshot, reply))
        self.now[0] = current_at
        model = Mock(return_value=worker.Answer(DAILY_ANSWER, None))
        with patch.object(daily_auto.local_day, 'inputs', return_value=current), \
                patch.object(daily_auto, 'load_schedule', return_value=current['schedule']), \
                patch.object(daily_invoke, 'make_invoke', return_value=model):
            tick = daily_auto.tick_once(self.settings)
            self.assertTrue(daily_auto.wait_idle(10))
            self.assertEqual(len(tick['dispatched']), 2)
            cards = self.http.get('/api/v1/predictions/today').json()['games']
        comparison = cards[0]['comparison']
        self.assertEqual(comparison['initial']['markets']['total']['line'], old_line)
        self.assertEqual(comparison['current']['markets']['total']['line'], old_line + 2)
        self.assertEqual(comparison['chat']['markets']['total']['decision'], 'pass')
        self.assertIsNone(cards[1]['comparison'])
        with_comparison = next(call.kwargs['snapshot'] for call in model.call_args_list
                               if call.kwargs['snapshot'].get('pregame_comparison'))
        self.assertEqual(json.loads(daily_invoke.facts_text(with_comparison))['pregame_comparison'], comparison)

    def test_preview_without_odds_and_after_tip(self):
        records, at = observe(240, count=1)
        records['odds'] = None
        with patch.object(daily_auto, 'load_schedule', return_value=records['schedule']), \
                patch.object(daily_auto.local_day, 'inputs', return_value=records):
            self.now[0] = at
            path = '/api/v1/predictions/preview/9700'
            response = self.http.post(path, params={'day': DAY})
            self.assertEqual(response.status_code, 200, response.text)
            result = response.json()
            self.assertIsNone(result['selection'])
            self.assertEqual(result['markets']['spread']['decision'], 'insufficient')
            self.assertTrue(result['missing'])
            self.now[0] = AT + timedelta(hours=1)
            rejected = self.http.post(path, params={'day': DAY})
            self.assertEqual(rejected.status_code, 409)
            self.assertIn('已开赛', rejected.json()['detail'])

    def test_today_defaults_and_invalid_day(self):
        records, at = observe(60, count=2)
        self.now[0] = AT - timedelta(seconds=20)
        with patch.object(daily_auto.local_day, 'inputs', return_value=records), \
                patch.object(daily_auto, 'load_schedule', return_value=schedule(2)):
            response = self.http.get('/api/v1/predictions/today')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        body = response.json()
        self.assertEqual(body['day'], DAY)
        self.assertEqual(body['timezone'], 'America/New_York')
        self.assertEqual(len(body['games']), 2)
        self.assertTrue(body['games'][0]['rules']['status'] in ('waiting', 'analyzing', 'not_generated'))
        bad = self.http.get('/api/v1/predictions/today', params={'day': '2026/12/01'})
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()['detail'], '日期格式应为 YYYY-MM-DD。')

    def test_status_and_refresh_endpoint(self):
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            response = self.http.get('/api/v1/predictions/status')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIn('model', body)
        self.assertIn('today', body)
        self.assertEqual(body['model']['provider'], 'daily-chat')
        with patch.object(daily_auto, 'refresh',
                          side_effect=daily_auto.DailyRefreshError(409, '已有更新任务正在进行，请稍后再试。')):
            busy = self.http.post('/api/v1/predictions/refresh')
        self.assertEqual(busy.status_code, 409)
        self.assertEqual(busy.json()['detail'], '已有更新任务正在进行，请稍后再试。')
        self.assertEqual(busy.headers['cache-control'], 'no-store')

    def test_refresh_success_reports_manual_source_through_api(self):
        with patch.object(daily_auto.board, 'refresh_board', return_value=Mock()), \
                patch.object(daily_auto, 'tick_once', return_value={'ok': True}):
            response = self.http.post('/api/v1/predictions/refresh')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['refreshed'])
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(1)):
            status = self.http.get('/api/v1/predictions/status')
        self.assertEqual(status.status_code, 200, status.text)
        refresh = status.json()['last_refresh']
        self.assertEqual((refresh['source'], refresh['status']), ('manual', 'ok'))


if __name__ == '__main__':
    unittest.main()
