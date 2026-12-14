import _isolation  # noqa: F401
import unittest
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import uuid4

from app.db.session import session_scope, dispose_engine
from app.models.forecast_budget import BudgetClaim
from app.models.slots import AnalysisSlot
from app.services.forecast import budget, protocol, worker
from forecast_day import AT, DAY, REGISTER
from test_forecast_autonomous import ANSWER, prepare
from test_memory_store import temp_database


def configure(*, approved=True, provider='fixture-worker'):
    with session_scope() as session:
        _, slot, at = prepare(session, purpose=provider)
        task_id = uuid4()
        if approved:
            common = dict(provider=provider, currency='USD', starts_at=REGISTER, ends_at=AT+timedelta(hours=1),
                          max_calls=11, daily_calls=11, max_cost=Decimal('1'), daily_cost=Decimal('1'),
                          approved=True, approval_ref='offline-test')
            budget.authorize_provider(session, budget.ProviderPolicy(**common))
            budget.authorize_task(session, budget.TaskPolicy(**common, task_id=task_id, model='offline',
                protocol=protocol.PROTOCOL, book=protocol.BOOK, version_hash=slot.version_hash,
                game_date=date.fromisoformat(DAY), stages=(60,), slot_ids=(slot.id,)))
    return dict(task_id=task_id, slot_id=slot.id, request_id=uuid4(), provider=provider, model='offline',
                stage=60, max_cost=Decimal('0.1'), clock=lambda: at)


def check_worker(case):
    params = configure()
    def model(**kwargs):
        with session_scope() as session:
            case.assertEqual(session.get(BudgetClaim, kwargs['request_id']).state, 'reserved')
        return worker.Answer(ANSWER, Decimal('0.05'))
    invoke = Mock(side_effect=model)
    case.assertEqual(worker.run_model(**params, invoke=invoke), 'locked')
    dispose_engine()
    case.assertEqual(worker.run_model(**params, invoke=invoke), 'success')
    invoke.assert_called_once()
    with session_scope() as session:
        case.assertEqual(session.get(BudgetClaim, params['request_id']).actual_cost, Decimal('0.05'))
        case.assertIsNotNone(session.get(AnalysisSlot, params['slot_id']).run_id)


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        self.enterContext(patch.object(worker, 'transaction', session_scope))

    def test_local_once_no_model_and_ten_minute_later_board(self):
        from app.services.forecast import local_day
        from app.services.strategy_lab.sampling import stamp, instant
        from forecast_day import observe, schedule
        local_day.run(DAY, {'schedule': schedule(1)}, clock=lambda: REGISTER)
        snapshots, at = observe(60, 1)
        event = snapshots['odds']['raw_events'][0]
        event['commence_time'] = stamp(instant(event['commence_time']) + timedelta(minutes=10))
        result = local_day.run(DAY, snapshots, clock=lambda: at)
        self.assertEqual((len(result['completed']), result['model_ready']), (1, []))
        with session_scope() as session:
            self.assertEqual(session.query(BudgetClaim).count(), 0)

    def test_three_windows_retry_missing_data_and_recover(self):
        from forecast_day import observe, schedule, VERSIONS
        policy = dict(versions=VERSIONS, model_offsets=(60,))
        report = worker.tick(DAY, {'schedule': schedule()}, clock=lambda: REGISTER, **policy)
        self.assertEqual((report['registered'], report['completed']), (66, []))
        for offset in protocol.OFFSETS:
            snapshots, at = observe(offset)
            incomplete = worker.tick(DAY, {'schedule': schedule()}, clock=lambda: at, **policy)
            self.assertEqual(len(incomplete['incomplete']), 11)
            report = worker.tick(DAY, snapshots, clock=lambda: at, **policy)
            self.assertEqual(len(report['completed']), 11)
            self.assertEqual(len(report['model_ready']), 11 if offset == 60 else 0)
            dispose_engine()
            replay = worker.tick(DAY, snapshots, clock=lambda: at, **policy)
            self.assertEqual(replay['completed'], [])
            self.assertEqual(replay['model_ready'], report['model_ready'])
        self.assertEqual((incomplete['expired'], report['expired'], replay['expired']), (11, 0, 0))
        with session_scope() as session:
            self.assertEqual(session.query(AnalysisSlot).filter_by(state='locked').count(), 33)
            self.assertEqual(session.query(AnalysisSlot).filter_by(reason='engine_not_completed').count(), 11)
            self.assertEqual(session.query(BudgetClaim).count(), 0)

    def test_committed_before_call_and_no_repeat_after_restart(self):
        check_worker(self)

    def test_expiry_during_inflight_dispatch_cannot_erase_the_answer(self):
        from app.services.forecast import slots
        from app.models.forecast import AnalysisRun
        params = configure()
        now = params['clock']()
        def slow(**kwargs):
            nonlocal now
            now = kwargs['deadline'] + timedelta(seconds=1)
            with session_scope() as session:
                slots.expire(session, at=now)
            return worker.Answer(ANSWER, Decimal('0.05'))
        params['clock'] = lambda: now
        self.assertEqual(worker.run_model(**params, invoke=slow), 'late')
        with session_scope() as session:
            slot = session.get(AnalysisSlot, params['slot_id'])
            self.assertEqual(session.get(AnalysisRun, slot.run_id).reply, ANSWER)
            self.assertEqual(session.get(BudgetClaim, params['request_id']).state, 'success')

    def test_expiration_while_waiting_for_archive_lock(self):
        from app.services.forecast import slots
        params = configure()
        now = params['clock']()
        late = now + timedelta(minutes=1)
        def times():
            yield from [now]*3
            with session_scope() as session:
                slots.expire(session, at=late)
            yield now
            yield late
        params['clock'] = Mock(side_effect=times())
        self.assertEqual(worker.run_model(**params, invoke=lambda **kw: worker.Answer(ANSWER, Decimal('0.05'))), 'late')
        with session_scope() as session:
            self.assertIsNotNone(session.get(AnalysisSlot, params['slot_id']).run_id)

    def test_missing_grant_and_over_limit(self):
        invoke = Mock()
        for params in [configure(approved=False, provider='no-policy'), dict(configure(), max_cost=Decimal('2'))]:
            with self.assertRaises(budget.BudgetError):
                worker.run_model(**params, invoke=invoke)
        invoke.assert_not_called()

    def test_stopped_between_reservation_and_send(self):
        params = configure()
        invoke = Mock()
        @contextmanager
        def stop_after_commit():
            with session_scope() as session:
                yield session
            if not getattr(stop_after_commit, 'done', False):
                stop_after_commit.done = True
                with session_scope() as session:
                    budget.stop_task(session, params['task_id'], now=params['clock']())
        with patch.object(worker, 'transaction', stop_after_commit):
            self.assertEqual(worker.run_model(**params, invoke=invoke), 'stopped')
        invoke.assert_not_called()

    def test_crash_and_timeout_never_repeat_dispatch(self):
        params = configure()
        invoke = Mock(side_effect=SystemExit)
        with self.assertRaises(SystemExit):
            worker.run_model(**params, invoke=invoke)
        dispose_engine()
        self.assertEqual(worker.run_model(**params, invoke=invoke), 'reserved')
        invoke.assert_called_once()
        params = configure(provider='timeout-worker')
        invoke = Mock(side_effect=TimeoutError)
        self.assertEqual(worker.run_model(**params, invoke=invoke), 'failed')
        self.assertEqual(worker.run_model(**params, invoke=invoke), 'timeout')
        invoke.assert_called_once()

    def test_late_result_and_expired_before_send(self):
        for index, state in [(3, 'late'), (2, 'expired')]:
            params = configure(provider='late-'+str(index))
            now = params['clock']()
            params['clock'] = Mock(side_effect=[now]*index+[now+timedelta(minutes=1)])
            invoke = Mock(return_value=worker.Answer(ANSWER, Decimal('0.1')))
            self.assertEqual(worker.run_model(**params, invoke=invoke), state)
            self.assertEqual(invoke.call_count, int(state == 'late'))
