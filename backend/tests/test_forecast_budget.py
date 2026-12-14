"""Synthetic daily model authorizations, no provider or application startup."""
import _isolation  # noqa: F401
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from app.db.session import dispose_engine, session_scope
from app.models.forecast_budget import BudgetClaim, ProviderBudget, TaskBudget
from app.services.forecast import budget, protocol, slots
from forecast_day import AT, DAY, REGISTER, VERSIONS, manifest, observe
from test_memory_store import temp_database

TICK = timedelta(microseconds=1)


def prepare(session, *, provider='fixture-budget', staged=True, count=2):
    plan = manifest(count)
    rows = slots.register(session, plan, at=REGISTER, versions=dict(VERSIONS, purpose=provider), model_offsets=(60,))
    models = [row for row in rows if row.offset_minutes == 60 and row.engine == 'model']
    board, at = observe(60, count)
    if staged:
        for game, slot in zip(plan['games'], models, strict=True):
            slots.stage(session, slot.id, protocol.capture(game, 60, at, board), at=at)
    common = dict(provider=provider, currency='USD', starts_at=REGISTER, ends_at=AT+timedelta(hours=1),
                  max_calls=5, daily_calls=5, max_cost=Decimal('1'), daily_cost=Decimal('1'), approved=True,
                  approval_ref='offline-test')
    grant = budget.ProviderPolicy(**common)
    task = budget.TaskPolicy(**common, task_id=uuid4(), model='offline', protocol=protocol.PROTOCOL,
                             book=protocol.BOOK, version_hash=models[0].version_hash, game_date=date.fromisoformat(DAY),
                             stages=(60,), slot_ids=tuple(model.id for model in models))
    params = [dict(task_id=task.task_id, slot_id=row.id, request_id=uuid4(), provider=provider, model='offline',
                   stage=60, max_cost=Decimal('0.6'), now=at) for row in models]
    return grant, task, params


def settle(session, params, cost, outcome='success', at=AT):
    return budget.settle(session, request_id=params['request_id'], task_id=params['task_id'],
                         actual_cost=cost, outcome=outcome, now=at)


def check_budget_pg(case):
    """Invoked only from the dedicated disposable PostgreSQL suite."""
    with session_scope() as session:
        grant, task, requests = prepare(session, provider='fixture-budget-pg')
        budget.authorize_provider(session, grant)
        for params in requests:
            params['task_id'] = uuid4()
            budget.authorize_task(session, replace(task, task_id=params['task_id'], slot_ids=(params['slot_id'],)))
    gate = Barrier(2, timeout=10)

    def claim(params):
        gate.wait()
        try:
            with session_scope() as session:
                return budget.reserve(session, **params).dispatch
        except budget.BudgetError:
            return False

    with ThreadPoolExecutor(2) as workers:
        results = list(workers.map(claim, requests))
    case.assertCountEqual(results, [True, False])
    winner = requests[results.index(True)]
    with session_scope() as session:
        case.assertFalse(budget.reserve(session, **winner).dispatch)
        settle(session, winner, Decimal('0.40'))
    with case.assertRaises(DBAPIError), session_scope() as session:
        session.execute(update(BudgetClaim).where(BudgetClaim.request_id == winner['request_id']).values(actual_cost=0))
    with session_scope() as session:
        case.assertEqual(session.get(BudgetClaim, winner['request_id']).actual_cost, Decimal('0.40'))
        case.assertTrue(budget.reserve(session, **requests[results.index(False)]).dispatch)


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        with session_scope() as session:
            self.grant, self.task, (self.first, self.second) = prepare(session)

    def approve(self, session, grant=None, task=None):
        budget.authorize_provider(session, grant or self.grant)
        budget.authorize_task(session, task or self.task)

    def denied(self, session, params, **changes):
        with self.assertRaises(budget.BudgetError):
            budget.reserve(session, **dict(params, **changes))

    def test_explicit_grants_bind_provider_protocol_version_stage_and_slot(self):
        with session_scope() as session:
            self.denied(session, self.first)
            with self.assertRaises(budget.BudgetError):
                budget.authorize_task(session, self.task)
            for changes in (dict(approved=False), dict(approved=1), dict(approval_ref=' '),
                            dict(starts_at=AT.replace(tzinfo=None)), dict(ends_at=REGISTER),
                            dict(daily_calls=0), dict(max_calls=True), dict(max_cost=Decimal('NaN'))):
                with self.subTest(changes=changes), self.assertRaises(budget.BudgetError):
                    budget.authorize_provider(session, replace(self.grant, **changes))
            budget.authorize_provider(session, self.grant)
            self.denied(session, self.first)
            for changes in (dict(approved=False), dict(currency='CNY'), dict(protocol='P0-08'),
                            dict(starts_at=REGISTER-TICK), dict(stages=(15,)), dict(slot_ids=(uuid4(),)),
                            dict(model='other'), dict(book='other'), dict(version_hash='0'*64),
                            dict(game_date=AT.date()), dict(slot_ids=())):
                with self.subTest(changes=changes), self.assertRaises(budget.BudgetError):
                    budget.authorize_task(session, replace(self.task, **changes))
            self.approve(session, task=replace(self.task, slot_ids=(self.first['slot_id'],)))
            self.denied(session, self.second)
            for changes in (dict(provider='other'), dict(stage=15), dict(model='other'),
                            dict(max_cost=None), dict(max_cost=Decimal('-1')), dict(max_cost=Decimal('0.0000001'))):
                with self.subTest(changes=changes):
                    self.denied(session, self.first, **changes)
            self.assertEqual(list(session.scalars(select(BudgetClaim))), [])

    def test_no_grant_replacement_or_reactivation(self):
        with session_scope() as session:
            self.approve(session)
            self.approve(session)
            with self.assertRaises(budget.BudgetError):
                budget.authorize_task(session, replace(self.task, max_calls=6))
            for changes in (dict(max_calls=6), dict(starts_at=REGISTER+TICK)):
                with self.assertRaises(budget.BudgetError):
                    budget.authorize_provider(session, replace(self.grant, **changes))
            budget.stop_task(session, self.task.task_id, now=AT)
            self.denied(session, self.first, now=AT)
            self.assertEqual(session.get(TaskBudget, self.task.task_id).stopped_at, AT)

    def test_reservation_restart_conflicts_settlement_and_exact_ceiling(self):
        with session_scope() as session:
            self.approve(session)
            receipt = budget.reserve(session, **self.first)
            self.assertTrue(receipt.dispatch)
            self.assertEqual((receipt.deadline, receipt.state), (AT, 'reserved'))
        dispose_engine()
        with session_scope() as session:
            self.assertFalse(budget.reserve(session, **self.first).dispatch)
            for change in (dict(request_id=uuid4()), dict(task_id=uuid4()), dict(provider='other'),
                           dict(slot_id=self.second['slot_id']), dict(max_cost=Decimal('0.5'))):
                with self.subTest(change=change):
                    self.denied(session, self.first, **change)
            self.denied(session, self.second)
            with self.assertRaises(budget.BudgetError):
                settle(session, dict(self.first, task_id=uuid4()), Decimal('0'))
            with self.assertRaises(budget.BudgetError):
                settle(session, self.first, Decimal('0.40'), at=REGISTER)
            settle(session, self.first, Decimal('0.40'))
            settle(session, self.first, Decimal('0.40'), at=AT+TICK)
            with self.assertRaises(budget.BudgetError):
                settle(session, self.first, Decimal('0.39'))
            with self.assertRaises(budget.BudgetError):
                settle(session, self.first, Decimal('0.40'), outcome='failed')
            self.assertEqual(budget.reserve(session, **self.first).state, 'success')
            self.assertTrue(budget.reserve(session, **dict(self.second, now=AT)).dispatch)

    def test_cumulative_and_daily_limits_on_each_scope(self):
        for scope in ('provider', 'task'):
            for name, value in [('max_calls', 1), ('daily_calls', 1), ('max_cost', Decimal('0.79')),
                                ('daily_cost', Decimal('0.79'))]:
                provider = f'{scope}-{name}'
                with self.subTest(scope=scope, limit=name), session_scope() as session:
                    grant, task, (first, second) = prepare(session, provider=provider)
                    if scope == 'provider':
                        grant = replace(grant, **{name: value})
                        other = replace(task, task_id=uuid4(), slot_ids=(second['slot_id'],))
                        task = replace(task, slot_ids=(first['slot_id'],))
                        self.approve(session, grant, task)
                        budget.authorize_task(session, other)
                        second['task_id'] = other.task_id
                    else:
                        self.approve(session, grant, replace(task, **{name: value}))
                    self.assertTrue(budget.reserve(session, **first).dispatch)
                    settle(session, first, Decimal('0.2'), outcome='failed', at=AT-TICK)
                    self.denied(session, second, now=AT-TICK)
                    # The window straddles UTC midnight, still the same Eastern budget day.
                    self.denied(session, second, now=AT)

    def test_only_staged_pending_current_models_during_window(self):
        with session_scope() as session:
            self.approve(session)
            self.denied(session, self.first, now=self.first['now']-TICK)
            self.denied(session, self.first, now=AT+TICK)
            self.denied(session, self.first, now=AT.replace(tzinfo=None))
            slots.lock(session, self.first['slot_id'], at=AT)
            self.denied(session, self.first, now=AT)
            grant, task, params = prepare(session, provider='not-staged', staged=False)
            self.approve(session, grant, task)
            self.denied(session, params[0])
        dispose_engine()
        with session_scope() as session:
            slots.expire(session, at=AT+TICK)
            self.denied(session, self.second, now=AT)
            self.assertEqual(list(session.scalars(select(BudgetClaim))), [])

    def test_authorization_end_exclusive_and_unknown_cost_never_released(self):
        with session_scope() as session:
            self.approve(session, task=replace(self.task, ends_at=AT))
            self.denied(session, self.first, now=AT)
            result = budget.reserve(session, **self.first)
            self.assertEqual(result.deadline, AT-TICK)
            settle(session, self.first, None, outcome='timeout', at=self.first['now'])
        with session_scope() as session:
            self.assertEqual(budget.reserve(session, **self.first).state, 'timeout')
            self.assertIsNone(session.get(BudgetClaim, result.request_id).actual_cost)
            self.denied(session, self.second)

    def test_provider_stop_retains_settlement_and_overrun_halts_dispatch(self):
        with session_scope() as session:
            self.approve(session)
            budget.reserve(session, **self.first)
            budget.stop_provider(session, self.grant.provider, self.grant.starts_at, now=self.first['now'])
            self.denied(session, self.second, max_cost=Decimal('0.1'))
            settle(session, self.first, Decimal('0.1'))
            grant, task, (first, second) = prepare(session, provider='overrun')
            self.approve(session, grant, task)
            budget.reserve(session, **first)
            settle(session, first, Decimal('0.61'))
        with session_scope() as session:
            self.assertEqual(session.get(BudgetClaim, first['request_id']).actual_cost, Decimal('0.61'))
            self.assertEqual(session.get(ProviderBudget, (grant.provider, grant.starts_at)).stopped_at, AT)
            self.denied(session, second, now=AT, max_cost=Decimal('0.10'))
