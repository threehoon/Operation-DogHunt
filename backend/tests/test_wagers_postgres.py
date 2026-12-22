"""Exercise real wager SQL on an explicitly disposable PostgreSQL database."""

import _isolation  # noqa: F401 - set offline defaults before importing app

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.config import BACKEND_ROOT, get_settings
from app.db import session as db
from app.main import create_app
from app.models.forecast_daily_progress import DailyProgress
from app.repositories import wagers as repo
from app.services.forecast import daily_progress
from app.services.forecast.daily_progress import reconcile
from test_memory_store import schema_drift

URL = os.environ.get("DOGHUNT_TEST_WAGERS_POSTGRES_URL")
BASE = "/api/wagers"
RECONCILE = BASE + "/reconciliations"
ORIGIN = {"Origin": "http://127.0.0.1:4173"}
DAY = "2026-12-11"
GAME = {"game_date": DAY, "home_team": "BOS", "away_team": "SAS"}


def wager(**overrides):
    return {"client_request_id": str(uuid4()), "game": GAME, **overrides}


def confirmation(row, **overrides):
    return {"id": row["id"], "revision": row["revision"], "status": "win", "actual_net": "100",
            "actual_settled_at": "2026-12-13T00:05:00+08:00", **overrides}


def batch(*items, mode="commit"):
    return {"client_request_id": str(uuid4()), "mode": mode, "items": list(items)}


def client():
    return TestClient(create_app(), base_url="http://127.0.0.1:8016", client=("127.0.0.1", 12345))


@unittest.skipUnless(URL, "real wager suite requires DOGHUNT_TEST_WAGERS_POSTGRES_URL for a disposable database")
class WagersPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        url = make_url(URL)
        prepared = os.environ.get("DOGHUNT_TEST_WAGERS_PREPARED", "0")
        if (url.get_backend_name() != "postgresql" or url.host not in {"127.0.0.1", "localhost", "::1"}
                or not url.database or url.query or prepared not in {"0", "1"}):
            raise RuntimeError("expected explicit disposable loopback PostgreSQL URL and preparation flag 0 or 1")
        cls.prepared = prepared == "1"
        env = patch.dict(os.environ, {
            "DOGHUNT_DATABASE_URL": URL, "DOGHUNT_DB_ECHO": "false", "DOGHUNT_DB_STATEMENT_TIMEOUT_MS": "5000",
        })
        env.start()
        cls.addClassCleanup(get_settings.cache_clear)
        cls.addClassCleanup(env.stop)
        cls.addClassCleanup(db.dispose_engine)
        get_settings.cache_clear()
        db.dispose_engine()
        with db.get_engine().connect() as connection:
            tables = set(inspect(connection).get_table_names())
            if cls.prepared:
                expected = {"alembic_version", "memory_parents", "memory_children", "memory_usage", "memory_events", "memory_extractions"}
                if tables != expected or connection.scalar(text("SELECT version_num FROM alembic_version")) != "0003":
                    raise RuntimeError("prepared database must be the 0002 memory schema stamped at 0003")
            elif tables:
                raise RuntimeError("full migration suite requires an empty disposable database")
        cls.config = Config(str(BACKEND_ROOT / "alembic.ini"))
        cls.config.attributes["configure_logger"] = False
        command.upgrade(cls.config, "head")

    def setUp(self):
        with db.get_engine().begin() as connection:
            # Results refresh scans every eligible prediction. Keep the disposable
            # archive independent for each case, including budget and slot rows.
            connection.execute(text("TRUNCATE wagers, wager_reconciliations, wager_reconciliation_requests, "
                                    "games, analysis_runs, forecast_provider_budgets, forecast_daily_progress "
                                    "CASCADE"))
        self.http = client()
        self.addCleanup(self.http.close)

    def create(self, **overrides):
        response = self.http.post(BASE, headers=ORIGIN, json=wager(**overrides))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def race(self, operation, first, second):
        gate = threading.Barrier(2, timeout=5)
        actual_operation = getattr(repo, operation)

        def together(*args, **kwargs):
            gate.wait()
            return actual_operation(*args, **kwargs)

        def request(call):
            method, path, body = call
            # Do not enter nested lifespans: disposal is shared process state.
            connection = client()
            try:
                return connection.request(method, path, headers=ORIGIN, json=body)
            finally:
                connection.close()

        with patch.object(repo, operation, side_effect=together), ThreadPoolExecutor(2) as workers:
            futures = [workers.submit(request, call) for call in (first, second)]
            return [future.result(timeout=10) for future in futures]

    def test_rule_confirmation_is_revision_specific_and_reversible(self):
        from uuid import UUID
        from app.services.forecast.rules import confirmed_rules

        url = '/api/statistics/comparison/rule'
        item = self.create()
        key = UUID(item['id']), item['revision']
        data = dict(wager_id=item['id'], revision=key[1], confirmed=True, client_request_id=str(uuid4()))

        def post(**changes):
            return self.http.post(url, json={**data, **changes}, headers=ORIGIN)

        def active():
            with db.session_scope() as session:
                return confirmed_rules(session)

        self.assertFalse(active())
        self.assertEqual(post(confirmed='true').status_code, 422)
        self.assertEqual(post(wager_id=str(uuid4())).status_code, 404)
        self.assertEqual(post().status_code, 200)
        self.assertEqual(active(), {key})
        self.assertEqual(post(confirmed=False).status_code, 409)
        self.assertEqual(post(confirmed=False, client_request_id=str(uuid4())).status_code, 200)
        self.assertEqual(post().status_code, 200)  # Old receipt cannot undo withdrawal.
        self.assertFalse(active())
        self.assertEqual(post(client_request_id=str(uuid4())).status_code, 200)
        changed = self.http.patch(f"{BASE}/{item['id']}", headers=ORIGIN, json={'revision': key[1], 'notes': '订正'})
        self.assertEqual(changed.status_code, 200)
        self.assertFalse(active())
        self.assertEqual(post(client_request_id=str(uuid4())).status_code, 409)

    def test_candidate_submission(self):
        from test_forecast_candidates import check_candidates_pg
        check_candidates_pg(self)

    def test_evidence_timeline(self):
        from test_forecast_timeline import check_timeline_pg
        check_timeline_pg(self)

    def test_game_review_append_and_races(self):
        from test_forecast_notes import check_notes_pg
        check_notes_pg(self)

    def test_daily_model_evaluation(self):
        from test_forecast_evaluation import check_evaluation_pg
        check_evaluation_pg(self)

    def test_daily_evaluation_reconciles_the_registered_slate(self):
        from forecast_day import DAY as day, REGISTER, VERSIONS, observe, schedule, finals
        from app.services.forecast import scoring, worker

        policy = dict(versions=VERSIONS, model_offsets=(60,))
        worker.tick(day, {'schedule': schedule()}, clock=lambda: REGISTER, **policy)
        # Skip 240 deliberately, then complete 60 and 15 without model permission.
        for offset in (60, 15):
            board, now = observe(offset)
            worker.tick(day, board, clock=lambda: now, **policy)
        with patch.object(scoring, 'load_schedule', return_value=finals()):
            scoring.refresh_results()
        db.dispose_engine()
        url = '/api/statistics/evaluation'
        response = self.http.get(url, params={'source': 'daily', 'market': 'spread', 'from': day, 'to': day})
        self.assertEqual(response.status_code, 200, response.text[:400])
        result = response.json()
        self.assertEqual(result['game_count'], 11)
        groups = {(g['engine'], g['phase']): g for g in result['groups']}
        self.assertEqual(len(groups), 6)
        for phase, expected in [('240', 0), ('60', 11), ('15', 11)]:
            group = groups['program', phase]
            coverage = group['coverage']['sampling']
            self.assertEqual((coverage['numerator'], coverage['denominator']), (expected, 11))
            self.assertIsNone(group['recommendations']['hit_rate'])
            self.assertEqual(len(group['samples']), 11)
            for metric, values in group['coverage'].items():
                for field in ('numerator', 'denominator'):
                    self.assertEqual(sum(s['coverage'][metric][field] for s in group['samples']), values[field])
        self.assertEqual(groups['model', '60']['counts']['missing'], 11)
        self.assertEqual(groups['model', '15']['counts']['disabled'], 11)
        self.assertEqual(groups['model', '60']['coverage']['recommendation']['denominator'], 0)
        self.assertEqual(self.http.get(url, params={'phase': 'first', 'source': 'daily'}).status_code, 422)
        self.assertEqual(self.http.get(BASE).json()['total'], 0)

    def test_daily_provider_competing_tasks(self):
        from test_forecast_budget import check_budget_pg
        check_budget_pg(self)

    def test_unpriced_daily_calls_compete_for_one_remaining_attempt(self):
        from unittest.mock import Mock
        from app.services.forecast import daily_auto, daily_invoke, worker
        from app.models.forecast_budget import BudgetClaim
        from test_forecast_daily_auto import make_settings, DAILY_ANSWER, observe, DAY

        daily_auto.reset_state()
        self.addCleanup(daily_auto.reset_state)
        settings = make_settings(forecast_daily_max_calls=1, forecast_daily_workers=2)
        data, now = observe(60, count=2)
        invoke = Mock(return_value=worker.Answer(DAILY_ANSWER, None))
        with patch.object(daily_auto, '_utcnow', return_value=now):
            ready = worker.tick(DAY, data, versions=dict(daily_invoke.build_versions(settings), limit_mode='calls'),
                                model_offsets=(60,), clock=lambda: now)['model_ready']
            plans = [daily_auto._plan_call(DAY, settings, slot)[0] for slot in ready]
            self.assertEqual(len(plans), 2)
            self.assertTrue(all(plans))
            gate = threading.Barrier(2, timeout=5)

            def compete(plan):
                gate.wait()
                daily_auto._run_task(plan['slot_id'], plan, settings)

            with patch.object(daily_invoke, 'make_invoke', return_value=invoke), ThreadPoolExecutor(2) as pool:
                list(pool.map(compete, plans))
        invoke.assert_called_once()
        with db.session_scope() as session:
            claim = session.query(BudgetClaim).one()
            self.assertEqual((claim.state, claim.actual_cost), ('success', None))

    def test_daily_dispatch_race(self):
        from decimal import Decimal
        from unittest.mock import Mock
        from app.models.forecast_budget import BudgetClaim
        from test_forecast_worker import configure, worker, ANSWER

        params = configure(provider='parallel-test')
        invoke = Mock(return_value=worker.Answer(ANSWER, Decimal('0.03')))
        barrier = threading.Barrier(2, timeout=5)

        def dispatch():
            barrier.wait()
            return worker.run_model(**params, invoke=invoke)

        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(dispatch) for _ in range(2)]
            results = [job.result(timeout=10) for job in jobs]
        self.assertEqual(results.count('locked'), 1)
        self.assertTrue(set(results) <= {'locked', 'reserved', 'success'})
        invoke.assert_called_once()
        with db.session_scope() as session:
            claim = session.query(BudgetClaim).filter_by(slot_id=params['slot_id']).one()
            self.assertEqual((claim.state, claim.actual_cost), ('success', Decimal('0.03')))

    def test_expiry_respects_active_dispatch_and_recovers_from_crash(self):
        from datetime import timedelta
        from decimal import Decimal
        from app.models.forecast import AnalysisRun
        from app.models.slots import AnalysisSlot
        from app.services.forecast import slots
        from test_forecast_worker import configure, worker, ANSWER

        for crash in (False, True):
            params = configure(provider='crash' if crash else 'inflight')
            now = params['clock']()
            def slow(**kw):
                nonlocal now
                now = kw['deadline'] + timedelta(seconds=1)
                with db.session_scope() as session:
                    slots.expire(session, at=now)
                    self.assertEqual(session.get(AnalysisSlot, params['slot_id']).state, 'pending')
                if crash:
                    raise SystemExit()
                return worker.Answer(ANSWER, Decimal('0.05'))
            params['clock'] = lambda: now
            if crash:
                with self.assertRaises(SystemExit):
                    worker.run_model(**params, invoke=slow)
            else:
                self.assertEqual(worker.run_model(**params, invoke=slow), 'late')
            with db.session_scope() as session:
                slots.expire(session, at=now)
                slot = session.get(AnalysisSlot, params['slot_id'])
                self.assertEqual(slot.state, 'missing' if crash else 'late')
                if not crash:
                    self.assertEqual(session.get(AnalysisRun, slot.run_id).reply, ANSWER)

    def test_daily_worker_committed_dispatch(self):
        from test_forecast_worker import check_worker
        check_worker(self)

    def test_daily_program_and_model_results(self):
        from test_forecast_autonomous import check_dual
        check_dual(self)

    def test_0012_rebuilds_observation_times_from_preserved_history(self):
        from test_forecast_scoring import CAPTURED, pregame, schedule, tracks
        from app.services.forecast import scoring
        from app.models.forecast import Game
        from uuid import UUID

        prediction = tracks(pregame())['model']
        with patch.object(scoring, 'load_schedule', return_value=schedule()):
            self.assertEqual(scoring.refresh_results().added, 1)
        game_id = UUID(str(prediction['game_id']))
        command.downgrade(self.config, '0011')
        try:
            with db.get_engine().connect() as conn:
                recorded = conn.scalar(text('SELECT observed_at FROM game_revisions WHERE game_id=:id'), {'id': game_id})
                self.assertIsNotNone(recorded)
        finally:
            command.upgrade(self.config, 'head')
        with db.session_scope() as session:
            game = session.get(Game, game_id)
            self.assertEqual((game.current_revision, game.schedule_observed_at, game.result_observed_at),
                             (1, recorded, CAPTURED))
        with patch.object(scoring, 'load_schedule', return_value=schedule(105, -1)):
            self.assertEqual(scoring.refresh_results().skipped, 1)

    def test_daily_schedule_order_across_transactions(self):
        from test_forecast_slots import _check_schedule_order
        _check_schedule_order(self)

    def test_daily_slot_freeze_and_late_track(self):
        from test_forecast_slots import check_slots_pg
        check_slots_pg(self)

    def test_reference_lookup_mark_and_link(self):
        from test_forecast_archive import chat_data, tracks
        from app.services.forecast.archive import archive_chat

        run = archive_chat(**chat_data(str(uuid4())))
        key = tracks(run)['program']['id']
        path = '/api/statistics/predictions'
        marker = '/api/statistics/references'
        data = {'prediction_id': key}
        rows = self.http.get(path, params={'request_id': run['request_id']}).json()['items']
        self.assertEqual(len(rows), 4)
        self.assertEqual(self.http.get(path, params={**data, 'request_id': 'x'}).status_code, 422)
        self.assertEqual(self.http.post(marker, json=data).status_code, 403)
        self.assertEqual(self.http.post(marker, json={**data, 'marked_at': 'yesterday'}, headers=ORIGIN).status_code, 422)
        marked = self.http.post(marker, json=data, headers=ORIGIN)
        self.assertEqual(marked.status_code, 200, marked.text)
        self.assertEqual(marked.json(), self.http.post(marker, json=data, headers=ORIGIN).json())
        self.assertEqual(self.http.get(path, params=data).json()['items'], [marked.json()])
        self.assertEqual(self.http.get(BASE).json()['total'], 0)
        self.assertEqual(self.http.post(BASE, json=wager(**data), headers=ORIGIN).status_code, 422)
        self.assertEqual(self.http.post(BASE, json=wager(prediction_id=str(uuid4())), headers=ORIGIN).status_code, 404)
        game = {**GAME, 'game_date': '2026-06-06', 'away_team': 'LAL'}
        row = self.create(game=game, **data)
        change = {'revision': 1, 'market_type': 'total'}
        self.assertEqual(self.http.patch(f"{BASE}/{row['id']}", json=change, headers=ORIGIN).status_code, 422)
        db.dispose_engine()
        self.assertEqual(self.http.get(f"{BASE}/{row['id']}").json()['prediction_id'], key)

    def test_stream_to_wager_and_final_without_trace_files(self):
        from contextlib import ExitStack
        from app.api.routes.model_settings import effective_chat_settings
        from app.schemas.chat import ChatResponse
        from app.schemas.odds import OddsBoard
        from app.services.chat import service
        from app.services.forecast import archive, scoring
        from test_forecast_chat import snapshot

        record = snapshot()
        board = OddsBoard(**record, message='隔离样例')
        request = {'messages': [{'role': 'user', 'content': '分析这场'}], 'odds_selection': record['selection']}
        event = record['events'][0]
        stamp = '2026-12-11T16:59:00Z'
        card = {
            'version': 'match_analysis_v2', 'home': event['home_team'], 'away': event['away_team'],
            'commence_time': event['commence_time'],
            'sources': {'odds': stamp, 'spread_quote': stamp, 'total_quote': stamp}, 'checks': [],
            'spread': {'status': 'lean', 'side': event['away_team'], 'estimate': 1, 'point': 3.5,
                       'book': 'alpha', 'scenarios': [{'label': '近况', 'value': 0}, {'label': '轮换', 'value': 2}]},
            'total': {'status': 'pass', 'side': 'Pass', 'estimate': 225, 'point': 220.5,
                      'book': 'alpha', 'scenarios': [{'label': '慢', 'value': 222}, {'label': '快', 'value': 228}]},
        }
        from app.core.config import Settings
        settings = Settings(_env_file=None, forecast_archive=True, chat_agent_mode=False, chat_analyst_pass=False, model_name='offline',
                            model_api_key='test', model_base_url='http://localhost', memory_mode='off', memory_write=False)
        self.http.app.dependency_overrides[effective_chat_settings] = lambda: settings

        async def answer(*args):
            yield ChatResponse(reply='最终让分：倾向客队 +3.5\n最终大小分：观望', model='stub')

        with ExitStack() as stack:
            for key in ('schedule', 'injuries', 'season', 'team_stats', 'history'):
                stack.enter_context(patch.object(service, 'load_' + key, return_value=[] if key == 'history' else None))
            stack.enter_context(patch.object(service, 'read_board', return_value=board))
            stack.enter_context(patch.object(service, 'stream_model', answer))
            stack.enter_context(patch.object(service.applog, 'now_text', return_value='2026-12-11T17:01:00Z'))
            stack.enter_context(patch.object(service, 'datetime')).now.return_value = datetime(
                2026, 12, 11, 17, 1, tzinfo=timezone.utc)
            original_build = service.build_payload

            def build_with_card(*args, **kwargs):
                return {**original_build(*args, **kwargs), 'analysis': {'ev': card}}

            stack.enter_context(patch.object(service, 'build_payload', side_effect=build_with_card))
            response = self.http.post('/api/v1/chat/stream', json=request)
        self.assertIn('event: done', response.text)
        trace = response.headers['x-trace-id']
        path = '/api/statistics/predictions'
        lookup = self.http.get(path, params={'request_id': trace})
        self.assertEqual(lookup.status_code, 200, lookup.text)
        items = lookup.json()['items']
        self.assertEqual(len(items), 4)
        pick, = [i for i in items if i['engine'] == 'model' and i['market'] == 'spread']
        self.assertTrue(pick['eligible'], pick)
        self.assertEqual((pick['decision'], pick['side']), ('lean', 'away'))
        reference = {'prediction_id': pick['id']}
        marked = self.http.post('/api/statistics/references', json=reference, headers=ORIGIN)
        self.assertEqual(marked.status_code, 200, marked.text)
        self.assertEqual(self.http.get(BASE).json()['total'], 0)
        wager_row = self.create(**reference, market_type='spread', side='away', line='3.5',
                                placed_at='2026-12-11T17:05:00Z', odds='-110', stake='110', amount_basis='risk')
        final = dict(id=81234, date=DAY, home='Boston Celtics', away='San Antonio Spurs', home_score=106,
                     away_score=104, status='Final', starts_at=record['events'][0]['commence_time'])
        saved = dict(provider='BALLDONTLIE', dates=[DAY], games=[final], fetched_at='2026-12-11T21:00:00Z')
        with patch.object(scoring, 'load_schedule', return_value=saved):
            refresh = self.http.post('/api/statistics/results/refresh', json={}, headers=ORIGIN)
            self.assertEqual(refresh.json()['added'], 1, refresh.text)
            db.dispose_engine()
            with patch('app.core.applog.trace_dir', side_effect=AssertionError('不应读取轮换日志')):
                stored = self.http.get(BASE + '/' + wager_row['id']).json()
                self.assertEqual(stored['prediction_id'], pick['id'])
                self.assertEqual(self.http.get(path, params=reference).json()['items'], [marked.json()])
                self.assertEqual(archive.get_run(trace)['model'], 'stub')
                advice = self.http.get('/api/statistics/suggestions/' + stored['id'], params={'rule': 'full_game_ot'})
                self.assertEqual((advice.json()['status'], advice.json()['calculated_net']), ('win', '100'))
                self.assertEqual(stored['status'], 'pending')
                result = self.http.get('/api/statistics/evaluation', params={
                    'source': 'chat', 'engine': 'model', 'market': 'spread', 'phase': 'final', 'preset': 'all'})
                self.assertEqual(result.status_code, 200, result.text[:300])
                group, = result.json()['groups']
                self.assertIsNone(group['recommendations']['hit_rate'])
                self.assertEqual(group['counts']['lean'], 1)
                self.assertEqual(group['leans']['hit_rate'], 1)
                self.assertEqual(group['samples'][0]['prediction_id'], pick['id'])
                self.assertEqual(group['calibration'][-1]['wins'], 0)
                self.assertEqual(group['coverage']['sampling']['denominator'], 0)
                self.assertEqual(group['coverage']['direction']['numerator'], 1)
                self.assertEqual(group['coverage']['recommendation']['denominator'], 1)
                self.assertEqual(group['coverage']['recommendation']['rate'], 0)
                self.assertEqual(group['stability']['pairs'], 0)
                self.check_linked_comparison(reference, stored)

    def check_linked_comparison(self, reference, original):
        url = '/api/statistics/comparison'
        linked = dict(**reference, market_type='spread', side='home', decision_source='personal',
                      placed_at='2026-12-11T17:07:00Z')
        opposite = self.create(**linked, line='-3.5')
        changed = self.create(**linked, line='-2.5')
        for ticket in (original, opposite, changed):
            receipt = self.http.post(url + '/rule', headers=ORIGIN, json=dict(wager_id=ticket['id'],
                revision=ticket['revision'], confirmed=True, client_request_id=str(uuid4())))
            self.assertEqual(receipt.status_code, 200, receipt.text)
        res = self.http.get(url, params={'preset': 'all'})
        self.assertEqual(res.status_code, 200, res.text[:350])
        summary = res.json()['summary']
        self.assertEqual([summary[k] for k in ('wagers', 'strict', 'ai_games', 'both_right', 'ai_only', 'excluded')],
                         [3, 0, 0, 0, 0, 3])
        rows = {r['wager_id']: r for r in res.json()['items']}
        self.assertEqual(rows[original['id']]['decision_source'], 'unmarked')
        for row in rows.values():
            self.assertEqual(row['relation'], 'watch')
            self.assertTrue(any('未明确推荐' in r for r in row['reasons']))
        self.assertEqual(self.http.get(BASE + '/' + original['id']).json(), original)

    def test_research_and_cash_corrections_do_not_change_each_other(self):
        from app.services.strategy_lab import summary
        from app.services.forecast import archive
        from test_forecast_archive import chat_data

        if not summary.CONTROL.is_file():
            self.skipTest('requires local r4 control')
        request_id = str(uuid4())
        archive.archive_chat(**chat_data(request_id))
        run = archive.get_run(request_id)
        row = self.create(market_type='spread', side='home', amount_basis='risk', stake='110', odds='-110')
        self.reconcile(batch(confirmation(row, risk_amount='110')))
        path = BASE + '/' + row['id']
        initial = self.http.get(path).json()
        digest = summary.report()['digest']
        endpoint = '/api/statistics/evolution'
        result = self.http.get(endpoint)
        self.assertEqual(result.status_code, 200, result.text[:300])
        self.assertEqual(result.json()['digest'], digest)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        with patch.object(summary, 'report', side_effect=ValueError('invalid copy')):
            self.assertEqual(self.http.get(endpoint).status_code, 503)
            self.assertEqual(self.statistics()['summary']['net'], '100.00')
        self.assertEqual(self.http.get(path).json(), initial)
        self.assertEqual(archive.get_run(request_id), run)
        self.reconcile(batch(confirmation(initial, actual_net='98', risk_amount='110', reason='手续费')))
        self.assertEqual(self.statistics()['summary']['net'], '98.00')
        self.assertEqual(summary.report()['digest'], digest)
        self.assertEqual(archive.get_run(request_id), run)

    def test_scoring_revisions_and_advice(self):
        from test_forecast_scoring import check_scoring_pg
        check_scoring_pg(self)

    def test_bankroll_account_and_races(self):
        from test_bankroll import check_bankroll_pg
        check_bankroll_pg(self)

    def test_forecast_archive_concurrent_restart_and_append_only(self):
        from sqlalchemy.exc import IntegrityError
        from app.services.forecast import archive
        from test_forecast_archive import chat_data, tracks

        data = chat_data(str(uuid4()))
        gate = threading.Barrier(2, timeout=5)

        def save():
            gate.wait()
            return archive.archive_chat(**data)

        with ThreadPoolExecutor(2) as workers:
            requests = [workers.submit(save) for _ in range(2)]
            first, second = (f.result(timeout=10) for f in requests)
        self.assertEqual(first, second)
        self.assertEqual(len(first['predictions']), 4)
        self.assertEqual(tracks(first)['program']['decision'], 'lean')
        self.assertEqual(tracks(first)['model']['decision'], 'pass')
        with self.assertRaises(IntegrityError), db.get_engine().begin() as conn:
            conn.execute(text('UPDATE analysis_runs SET reply=:new WHERE request_id=:id'),
                         {'id': data['request_id'], 'new': '修改'})
        db.dispose_engine()
        with patch('app.core.applog.trace_dir', side_effect=AssertionError('不应回读轮换日志')):
            self.assertEqual(archive.get_run(data['request_id']), first)
        self.assertEqual(self.http.get(BASE).json()['total'], 0)

    def test_0004_upgrade_rollback_and_schema(self):
        self.assertEqual(db.check_database().revision, "0015")
        with db.get_engine().connect() as connection:
            self.assertEqual(schema_drift(connection), ([], {}))
            columns = {column["name"]: str(column["type"]) for column in inspect(connection).get_columns("wagers")}
            self.assertEqual((columns["id"], columns["line"], columns["commence_time"]),
                             ("UUID", "NUMERIC(18, 6)", "TIMESTAMP"))
            self.assertTrue(next(c for c in inspect(connection).get_columns("wagers")
                                 if c["name"] == "commence_time")["type"].timezone)
        command.downgrade(self.config, "0003")
        try:
            self.assertEqual(db.check_database().revision, "0003")
            self.assertFalse(inspect(db.get_engine()).has_table("wagers"))
            self.assertTrue(inspect(db.get_engine()).has_table("memory_parents"))
            response = self.http.get(BASE)
            self.assertEqual((response.status_code, response.json()["code"]), (503, "storage_unavailable"))
            self.assertEqual(self.http.get(BASE + "/games", params={"game_date": DAY}).status_code, 200)
        finally:
            command.upgrade(self.config, "head")
        self.assertEqual(db.check_database().revision, "0015")
        self.assertEqual(self.http.get(BASE).json(), {"items": [], "total": 0})

    def test_0014_daily_progress_migration_constraints_and_round_trip(self):
        self.assertEqual(db.check_database().revision, "0015")
        with db.get_engine().connect() as connection:
            self.assertTrue(inspect(connection).has_table("forecast_daily_progress"))
        command.downgrade(self.config, "0013")
        try:
            self.assertEqual(db.check_database().revision, "0013")
            self.assertFalse(inspect(db.get_engine()).has_table("forecast_daily_progress"))
        finally:
            command.upgrade(self.config, "head")
        self.assertEqual(db.check_database().revision, "0015")
        now = datetime(2026, 12, 2, 4, 45, tzinfo=timezone.utc)
        with db.session_scope() as session:
            session.add(DailyProgress(id=1, active_day=date(2026, 12, 1),
                                      closed_through=date(2026, 11, 30), updated_at=now,
                                      detail={"source": "postgres-round-trip"}))
        with db.session_scope() as session:
            saved = session.get(DailyProgress, 1)
            self.assertEqual((saved.active_day, saved.closed_through, saved.detail),
                             (date(2026, 12, 1), date(2026, 11, 30),
                              {"source": "postgres-round-trip"}))
        with self.assertRaises(IntegrityError), db.session_scope() as session:
            session.add(DailyProgress(id=2, active_day=None, closed_through=None,
                                      updated_at=now, detail={}))
        with self.assertRaises(IntegrityError), db.session_scope() as session:
            session.get(DailyProgress, 1).active_day = date(2026, 11, 30)

    def test_forecast_daily_progress_reconcile_waits_for_row_lock(self):
        with db.session_scope() as session:
            session.add(DailyProgress(id=1, active_day=date(2026, 12, 1), closed_through=date(2026, 11, 30),
                                      updated_at=datetime(2026, 12, 2, 4, tzinfo=timezone.utc), detail={}))
        stale = {
            "provider": "BALLDONTLIE", "dates": ["2026-12-01"], "postponements": [],
            "games": [
                {"id": 9711, "date": "2026-12-01", "home": "Boston Celtics", "away": "New York Knicks",
                 "status": "7:00 PM ET"},
                {"id": 9712, "date": "2026-12-01", "home": "Chicago Bulls", "away": "Miami Heat",
                 "status": "7:00 PM ET"},
            ],
            "fetched_at": "2026-12-02T04:29:59Z", "capture_completed_at": "2026-12-02T04:30:00Z",
        }
        now = datetime(2026, 12, 2, 5, tzinfo=timezone.utc)
        writer = db.get_sessionmaker()()
        try:
            row = writer.get(DailyProgress, 1, with_for_update=True)
            row.active_day, row.closed_through = date(2026, 12, 2), date(2026, 12, 1)
            row.updated_at = now
            writer.flush()
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(self.read_locked_progress, stale, now)
                blocked = False
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not future.done():
                    with db.get_engine().connect() as connection:
                        blocked = connection.scalar(text(
                            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                            "AND pid <> pg_backend_pid() AND wait_event_type = 'Lock'"
                        )) > 0
                    if blocked:
                        break
                    time.sleep(0.01)
                self.assertTrue(blocked, "the second reconciler must wait on the progress row lock")
                writer.commit()
                result = future.result(timeout=10)
        finally:
            writer.rollback()
            writer.close()
        self.assertEqual((result["phase"], result["active_day"], result["closed_through"],
                          result["waiting_reason"]),
                         ("active", "2026-12-02", "2026-12-01", "schedule_missing"))
        with db.session_scope() as session:
            saved = session.get(DailyProgress, 1)
            self.assertEqual((saved.active_day, saved.closed_through), (date(2026, 12, 2), date(2026, 12, 1)))
            self.assertEqual(daily_progress.read(session, now)["active_day"], "2026-12-02")

    def read_locked_progress(self, schedule, now):
        with db.session_scope() as session:
            return reconcile(session, schedule, now)

    def test_0005_preserves_legacy_values_hash_and_nulls_across_round_trip(self):
        legacy_id, request_id = uuid4(), uuid4()
        legacy = wager(client_request_id=str(request_id), market="让分", selection="客", notes="旧单",
                       stake="100.0", line="-3.50", odds="-110")
        # Literal digest from 0004's canonical JSON (including absent currency as null).
        digest = "9aeb335f8a2da28f86b87b69f2d3af96c593db90d05f50647f722c550db14c22"
        engine = db.get_engine()
        command.downgrade(self.config, "0004")
        try:
            with engine.begin() as conn:
                conn.execute(text("""
                    INSERT INTO wagers (id,client_request_id,request_hash,game_date,home_team,away_team,
                        market,selection,notes,stake,line,odds,status,revision,created_at,updated_at,settled_at)
                    VALUES (:id,:request,:digest,'2026-12-11','BOS','SAS','让分','客','旧单',100,-3.5,-110,
                        'win',7,'2026-12-10T10:00Z','2026-12-12T10:00Z','2026-12-12T09:00Z')
                """), {"id": legacy_id, "request": request_id, "digest": digest})
                before = dict(conn.execute(text("SELECT * FROM wagers")).mappings().one())
            command.upgrade(self.config, "0005")
            with engine.begin() as conn:
                after = dict(conn.execute(text("SELECT * FROM wagers")).mappings().one())
                self.assertEqual({key: after[key] for key in before}, before)
                self.assertEqual(set(after) - set(before), {"placed_at", "amount_basis", "odds_format", "market_type",
                                                           "side", "decision_source", "prediction_id", "reconciliation_version"})
                self.assertTrue(all(after[key] is None for key in after.keys() - before.keys()))
                self.assertEqual(conn.scalar(text("SELECT count(*) FROM wager_reconciliations")), 0)
                conn.execute(text("""
                    INSERT INTO wager_reconciliation_requests VALUES (:request,:digest,'{}');
                """), {"request": request_id, "digest": digest})
                conn.execute(text("""
                    INSERT INTO wager_reconciliations (wager_id,version,client_request_id,action,status,actual_net,
                        risk_amount,actual_settled_at,discrepancy,actor,confirmed_at,snapshot)
                    VALUES (:id,7,:request,'confirm','win',90.91,100,'2026-12-12T06:00Z',false,'local',now(),'{}')
                """), {"id": legacy_id, "request": request_id})
                conn.execute(text("""
                    UPDATE wagers SET placed_at='2026-12-10T05:00Z', amount_basis='risk', odds_format='american',
                        market_type='spread', side='away', decision_source='personal', reconciliation_version=7
                """))
            with engine.connect() as conn:
                saved = conn.execute(text("""
                    SELECT w.placed_at, w.amount_basis, w.settled_at, r.actual_settled_at, r.actual_net, r.version
                    FROM wagers w JOIN wager_reconciliations r ON (w.id,w.reconciliation_version)=(r.wager_id,r.version)
                """)).one()
                times = (saved.placed_at, saved.settled_at, saved.actual_settled_at)
                self.assertEqual([value.astimezone(timezone.utc).hour for value in times], [5, 9, 6])
                self.assertEqual((saved.amount_basis, str(saved.actual_net), saved.version), ("risk", "90.910000", 7))
            command.downgrade(self.config, "0004")
            with engine.connect() as conn:
                self.assertEqual(dict(conn.execute(text("SELECT * FROM wagers")).mappings().one()), before)
                self.assertFalse(inspect(conn).has_table("wager_reconciliations"))
                self.assertFalse(inspect(conn).has_table("wager_reconciliation_requests"))
        finally:
            command.upgrade(self.config, "head")
        replay = self.http.post(BASE, headers=ORIGIN, json=legacy)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["id"], str(legacy_id))
        self.assertIsNone(replay.json()["currency"])
        self.assertEqual(self.http.post(BASE, headers=ORIGIN, json={**legacy, "stake": "101"}).status_code, 409)

    def test_concurrent_normalized_idempotency_and_distinct_wagers(self):
        body = wager(notes="  exact  ", line="+01.25000")
        same = {**body, "notes": "exact", "line": "1.25", "stake": None}
        replies = self.race("insert_once", ("POST", BASE, body), ("POST", BASE, same))
        self.assertEqual(sorted(reply.status_code for reply in replies), [200, 201], [r.text for r in replies])
        self.assertEqual(replies[0].json(), replies[1].json())
        self.assertEqual(self.http.get(BASE).json()["total"], 1)
        another = self.create(notes="exact", line="1.25")
        self.assertNotEqual(another["id"], replies[0].json()["id"])
        self.assertEqual(self.http.get(BASE).json()["total"], 2)

    def test_concurrent_different_intents_use_one_key(self):
        body = wager(notes="first")
        replies = self.race("insert_once", ("POST", BASE, body), ("POST", BASE, {**body, "notes": "second"}))
        self.assertEqual(sorted(reply.status_code for reply in replies), [201, 409], [r.text for r in replies])
        failure = next(r for r in replies if r.status_code == 409)
        self.assertEqual(failure.json()["code"], "idempotency_conflict")
        self.assertEqual(self.http.get(BASE).json()["total"], 1)

    def test_correction_and_settlement_share_compare_and_swap(self):
        initial = self.create(notes="before", line="-0.0", stake="999999999999.123456")
        path = f"{BASE}/{initial['id']}"
        settlement = path + "/settlement"
        replies = self.race("compare_and_swap", ("PATCH", path, {"revision": 1, "notes": "after"}),
                            ("PATCH", settlement, {"revision": 1, "status": "win"}))
        self.assertEqual(sorted(reply.status_code for reply in replies), [200, 409], [r.text for r in replies])
        success = next(r.json() for r in replies if r.status_code == 200)
        conflict = next(r.json() for r in replies if r.status_code == 409)
        self.assertEqual((conflict["code"], conflict["current"], success["revision"]), ("revision_conflict", success, 2))
        self.assertEqual(success["stake"], "999999999999.123456")
        if replies[0].status_code == 200:
            self.assertEqual((success["notes"], success["status"]), ("after", "pending"))
        else:
            self.assertEqual((success["notes"], success["status"]), ("before", "win"))
        self.assertEqual(self.http.get(path).json(), success)
        for status in ("win", "loss", "push", "void", "pending"):
            response = self.http.patch(settlement, headers=ORIGIN, json={"revision": success["revision"], "status": status})
            self.assertEqual(response.status_code, 200, response.text)
            success = response.json()
            self.assertEqual(success["status"], status)
            self.assertEqual(success["settled_at"] is None, status == "pending")
            repeated = self.http.patch(settlement, headers=ORIGIN, json={"revision": success["revision"], "status": status})
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()["settled_at"], success["settled_at"])
            success = repeated.json()
        response = self.http.patch(path, headers=ORIGIN, json={"revision": success["revision"], "notes": None})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIsNone(response.json()["notes"])
        self.assertEqual(response.json()["line"], "0")

    def test_rollback_does_not_consume_key_or_expose_input(self):
        body = wager(notes="do not expose this parameter")
        real_insert = repo.insert_once

        def failed_insert(session, values):
            real_insert(session, values)
            raise OperationalError("simulated after insert", values, RuntimeError("private DSN"))

        with patch.object(repo, "insert_once", side_effect=failed_insert), self.assertLogs("app.services.wagers", "WARNING") as log:
            failed = self.http.post(BASE, headers=ORIGIN, json=body)
        self.assertEqual((failed.status_code, failed.json()["code"]), (503, "storage_unavailable"))
        for secret in (body["notes"], "private DSN"):
            self.assertNotIn(secret, failed.text + str(log.output))
        self.assertEqual(self.http.get(BASE).json(), {"items": [], "total": 0})
        self.assertEqual(self.http.post(BASE, headers=ORIGIN, json=body).status_code, 201)

    def test_filters_pagination_and_tie_break(self):
        first, second = self.create(), self.create()
        earlier = self.create(game={**GAME, "game_date": "2026-05-01"})
        with db.get_engine().begin() as connection:
            connection.execute(text("UPDATE wagers SET created_at = :at"), {"at": datetime(2026, 1, 1, tzinfo=timezone.utc)})
        page = self.http.get(BASE, params={"limit": 1, "offset": 1}).json()
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["items"][0]["id"], min(first["id"], second["id"]))
        self.assertEqual(self.http.get(BASE, params={"offset": 2}).json()["items"][0]["id"], earlier["id"])
        self.assertEqual(self.http.get(BASE, params={"offset": 4}).json(), {"total": 3, "items": []})
        response = self.http.patch(f"{BASE}/{first['id']}/settlement", headers=ORIGIN, json={"revision": 1, "status": "void"})
        self.assertEqual(response.status_code, 200, response.text)
        filtered = self.http.get(BASE, params={"game_date": DAY, "status": "void"}).json()
        self.assertEqual((filtered["total"], [row["id"] for row in filtered["items"]]), (1, [first["id"]]))
        self.assertEqual(self.http.get(f"{BASE}/{uuid4()}").json()["code"], "not_found")

    def reconcile(self, body, expected=200):
        response = self.http.post(RECONCILE, headers=ORIGIN, json=body)
        self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def test_revision_marks_confirmed_wager_without_changing_cash(self):
        from test_forecast_scoring import DAY as date, schedule, scoring
        row = self.create(game=dict(game_date=date, home_team='BOS', away_team='LAL'),
                          odds='-110', stake='110', amount_basis='risk', market_type='spread', side='home', line='-2.5')
        with patch.object(scoring, 'load_schedule', return_value=schedule()) as local:
            scoring.refresh_results()
            self.reconcile(batch(confirmation(row, full_game_ot=True)))
            local.return_value = schedule(105, 3)
            scoring.refresh_results()
            detail = self.http.get(BASE+'/'+row['id']).json()
            self.assertEqual((detail['reconciliation_state'], detail['reconciliation']['actual_net']), ('discrepancy', '100'))

    def test_wrong_result_blocks_batch_before_and_after_import(self):
        from test_forecast_scoring import DAY as date, schedule, scoring
        rows = [self.create(game=dict(game_date=date, home_team='BOS', away_team='LAL'),
                            odds='-110', stake='110', amount_basis='risk',
                            market_type='spread', side='home', line='-2.5') for _ in range(2)]
        body = batch(*(confirmation(row, status='loss', actual_net='-110', full_game_ot=True) for row in rows))
        with patch.object(scoring, 'load_schedule', return_value=schedule()):
            for imported in (False, True):
                if imported:
                    scoring.refresh_results()
                receipt = self.reconcile(dict(body, mode='preview'))
                self.assertTrue(all(item['discrepancy'] and item['score_warning'] for item in receipt['items']))
                self.assertEqual(self.reconcile(body, 422)['code'], 'single_required')
                self.assertTrue(all(self.http.get(BASE+'/'+row['id']).json()['status'] == 'pending' for row in rows))

    def test_trade_fields_preview_confirmation_and_immutable_history(self):
        from test_forecast_archive import chat_data, tracks
        from app.services.forecast.archive import archive_chat

        run = archive_chat(**chat_data(str(uuid4())))
        prediction_id = tracks(run)['program']['id']
        request = wager(game=dict(game_date='2026-06-06', home_team='BOS', away_team='LAL'),
                        placed_at="2026-12-12T11:30:00+08:00", amount_basis="to_win", market_type="spread",
                        side="home", odds="-110", stake="100", prediction_id=prediction_id, decision_source="joint")
        row = self.create(**request)
        self.assertEqual((row["currency"], row["odds_format"], row["placed_at"]),
                         ("CNY", "american", "2026-12-12T03:30:00Z"))
        for key in ("market_type", "side", "amount_basis", "decision_source", "prediction_id"):
            self.assertEqual(row[key], request[key])
        self.assertEqual(self.http.post(BASE, json={**request, "side": "away"}, headers=ORIGIN).status_code, 409)
        path = f"{BASE}/{row['id']}"
        body = batch(confirmation(row, risk_amount="110.0", reason=None))
        for reason in (None, "  ", "x" * 500, "x" * 501):
            probe = batch(confirmation(row, risk_amount="110.0", reason=reason))
            result = self.reconcile({**probe, "mode": "preview"}, 422 if reason and len(reason) > 500 else 200)
            if reason is None or not reason.strip():
                self.assertIsNone(result["items"][0]["reason"])
        preview = self.reconcile({**body, "mode": "preview"})
        self.assertEqual((preview["count"], preview["total_net"], preview["currency"]), (1, "100", "CNY"))
        self.assertEqual(self.http.get(path).json(), row)
        receipt = self.reconcile(body)
        self.assertEqual(receipt["items"][0]["revision"], 2)
        current = self.http.get(path).json()
        event = current["reconciliation"]
        self.assertEqual(current["history"], [event])
        self.assertEqual((event["version"], event["calculated_net"], event["calculated_risk"], event["difference"],
                          event["actual_settled_at"], event["discrepancy"], event["actor"]),
                         (2, "100", "110", "0", "2026-12-12T16:05:00Z", False, "local"))
        self.assertEqual(self.http.get(BASE, params={"reconciled": "true"}).json()["items"][0]["reconciliation"], event)
        self.assertEqual(self.http.get(BASE, params={"unchecked": "true"}).json()["total"], 0)
        updated = self.http.patch(path, headers=ORIGIN, json={"revision": 2, "notes": "保留", "stake": "100.00"}).json()
        self.assertEqual(updated["reconciliation"], event)
        same = self.http.patch(path + "/settlement", headers=ORIGIN, json={"revision": 3, "status": "win"}).json()
        self.assertEqual(same["reconciliation"], event)
        correction = confirmation(same, actual_net="98", reason="实际手续费")
        self.reconcile(batch(correction))
        revised = self.http.get(path).json()
        self.assertEqual(revised["history"][1], event)
        self.assertEqual(revised["reconciliation"]["difference"], "-2")
        self.assertTrue(revised["reconciliation"]["discrepancy"])
        revoke = {"id": row["id"], "revision": 5, "action": "revoke"}
        self.assertEqual(self.reconcile(batch(revoke), 422)["code"], "reason_required")
        self.reconcile(batch({**revoke, "reason": "等待复核"}))
        revoked = self.http.get(path).json()
        self.assertIsNone(revoked["reconciliation"])
        self.assertEqual([x["action"] for x in revoked["history"]], ["revoke", "confirm", "confirm"])
        self.assertEqual(self.http.get(BASE, params={"unchecked": "true"}).json()["total"], 1)
        self.assertEqual(self.reconcile(body), receipt)  # Replay returns the original receipt, not a fresh posting.
        self.assertEqual(self.http.get(path).json(), revoked)
        self.reconcile(batch(confirmation(revoked)))
        changed = self.http.patch(path, headers=ORIGIN, json={"revision": 7, "odds": "-120"}).json()
        self.assertIsNone(changed["reconciliation"])
        self.assertEqual(changed["history"][0]["action"], "invalidate")
        self.assertEqual(changed["history"][0]["snapshot"]["odds"], "-110")
        self.reconcile(batch(confirmation(changed)))
        pending = self.http.patch(path + "/settlement", headers=ORIGIN, json={"revision": 9, "status": "pending"}).json()
        self.assertIsNone(pending["reconciliation"])
        self.assertIsNone(pending["settled_at"])
        self.assertEqual(pending["history"][0]["action"], "invalidate")

    def test_unrepresentable_beijing_dates_do_not_poison_statistics(self):
        row = self.create()
        for value in ("9999-12-31T20:00:00Z", "0001-01-01T00:01:00Z", "0001-01-01T00:00:00+08:00"):
            self.reconcile(batch(confirmation(row, actual_settled_at=value)), 422)
        self.assertEqual(self.http.get(BASE).json()["items"][0]["revision"], 1)
        self.assertEqual(self.http.get("/api/statistics/overview?preset=all").status_code, 200)

    def test_manual_net_empty_amount_and_batch_difference_guard(self):
        first, second = self.create(), self.create(odds="-110", stake="100", amount_basis="risk")
        self.assertEqual(first["reconciliation_state"], "insufficient")
        self.assertEqual(self.http.get(BASE, params={"unchecked": "true"}).json()["total"], 0)
        self.assertEqual(self.http.get(BASE, params={"reconciled": "false"}).json()["total"], 2)
        single = confirmation(second, actual_net="92")
        self.assertEqual(self.reconcile(batch(single), 422)["code"], "reason_required")
        mixed = batch(confirmation(first, actual_net="30"), {**single, "reason": "实际净额"})
        self.assertEqual(self.reconcile(mixed, 422)["code"], "single_required")
        mixed["items"][1] = confirmation(second, actual_net="90.91")
        receipt = self.reconcile(mixed)
        self.assertEqual((receipt["total_net"], receipt["count"]), ("120.91", 2))
        self.assertIsNone(receipt["items"][0]["risk_amount"])
        self.assertIsNone(receipt["items"][0]["calculated_net"])
        self.assertIsNone(receipt["items"][1]["risk_amount"])
        self.assertEqual(receipt["items"][1]["calculated_risk"], "100")
        outcome_only = self.create(currency=None)
        receipt = self.reconcile(batch(confirmation(outcome_only, actual_net=None, actual_settled_at=None)))
        self.assertIsNone(receipt["total_net"])
        self.assertIsNone(receipt["currency"])
        self.assertIsNone(receipt["items"][0]["actual_settled_at"])

    def test_preview_preserves_unknowns_and_rejects_impossible_or_stale_trades(self):
        row = self.create(placed_at="2026-12-12T00:00:00Z", amount_basis="to_win", odds="+150", stake="100")
        other = self.create(currency="USD")
        suggestion = {"id": row["id"], "revision": 1, "status": "loss"}
        preview = self.reconcile(batch(suggestion, mode="preview"))
        self.assertIsNone(preview["total_net"])
        self.assertEqual((preview["items"][0]["calculated_net"], preview["items"][0]["calculated_risk"]),
                         ("-66.67", "66.666667"))
        self.assertIsNone(preview["items"][0]["actual_net"])
        mixed = self.reconcile(batch(confirmation(row), confirmation(other), mode="preview"))
        self.assertIsNone(mixed["currency"])
        self.assertIsNone(mixed["total_net"])
        self.reconcile(batch(confirmation(row, actual_settled_at="2026-12-11T23:59:59Z")), 422)
        self.reconcile(batch(confirmation(row, risk_amount="66")), 422)
        self.reconcile(batch(confirmation(row, status="push", actual_net="1")), 422)
        self.reconcile(batch({"id": row["id"], "revision": 1, "action": "revoke", "reason": "未确认"}), 409)
        path = f"{BASE}/{row['id']}"
        result = self.http.patch(path + "/settlement", headers=ORIGIN, json={"revision": 1, "status": "loss"})
        self.assertEqual(result.status_code, 200)
        self.assertIsNone(result.json()["reconciliation"])
        self.assertEqual(result.json()["history"], [])
        self.reconcile(batch(confirmation(row)), 409)
        self.reconcile(batch(confirmation(result.json())), 422)
        self.assertEqual(self.http.get(path).json(), result.json())

    def test_reconciliation_same_key_replays_exactly_once(self):
        row = self.create()
        request = batch(confirmation(row))
        call = ("POST", RECONCILE, request)
        replies = self.race("reserve_request", call, call)
        self.assertEqual([r.status_code for r in replies], [200, 200], [r.text for r in replies])
        self.assertEqual(replies[0].json(), replies[1].json())
        request["items"][0]["actual_net"] = "101"
        self.assertEqual(self.reconcile(request, 409)["code"], "idempotency_conflict")
        self.assertEqual(len(self.http.get(f"{BASE}/{row['id']}").json()["history"]), 1)

    def test_overlapping_reversed_batches_lock_in_stable_order_and_report_all_conflicts(self):
        a, b, c = self.create(), self.create(), self.create()
        first = batch(confirmation(a), confirmation(b))
        second = batch(confirmation(c), confirmation(b), confirmation(a))
        replies = self.race("batch_rows", ("POST", RECONCILE, first), ("POST", RECONCILE, second))
        self.assertEqual(sorted(r.status_code for r in replies), [200, 409], [r.text for r in replies])
        conflict = next(r.json() for r in replies if r.status_code == 409)
        self.assertEqual({x["id"]: x["revision"] for x in conflict["conflicts"]}, {a["id"]: 2, b["id"]: 2})
        self.assertEqual(self.http.get(f"{BASE}/{c['id']}").json()["revision"], 2 if replies[1].status_code == 200 else 1)
        missing = str(uuid4())
        conflict = self.reconcile(batch(confirmation(a), confirmation(c, id=missing)), 409)
        self.assertEqual(conflict["conflicts"], [{"id": a["id"], "revision": 2}, {"id": missing, "revision": None}])

    def test_second_write_failure_rolls_back_events_receipt_and_first_update(self):
        a, b = self.create(), self.create()
        request = batch(confirmation(a), confirmation(b))
        swap = repo.compare_and_swap

        def inject(session, wager_id, *args):
            if str(wager_id) == b["id"]:
                raise OperationalError("private", {}, RuntimeError("simulated"))
            return swap(session, wager_id, *args)

        with patch.object(repo, "compare_and_swap", side_effect=inject):
            self.assertEqual(self.reconcile(request, 503)["code"], "storage_unavailable")
        for row in (a, b):
            self.assertEqual(self.http.get(f"{BASE}/{row['id']}").json(), row)
        self.assertEqual(self.reconcile(request)["total_net"], "200")

    def statistics(self, endpoint="overview", *, expected=200, day="2026-12-13", **params):
        response = self.http.get(f"/api/statistics/{endpoint}", params={"from": day, "to": day, **params})
        self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("x-trace-id", response.headers)
        return response.json()

    def test_statistics_tracks_settlement_then_undated_and_dated_confirmation(self):
        row = self.create()
        path = f"{BASE}/{row['id']}/settlement"
        for revision, status in enumerate(("loss", "pending", "win"), 1):
            result = self.http.patch(path, headers=ORIGIN, json={"revision": revision, "status": status})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["statistics"]["counted"], status != "pending")
            s = self.statistics(day=DAY)["summary"]
            self.assertEqual((s["wins"], s["losses"], s["confirmed_net"]),
                             (int(status == "win"), int(status == "loss"), None))
        self.reconcile(batch(confirmation(row, revision=4, actual_settled_at=None)))
        report = self.statistics(day=DAY)
        s = report["summary"]
        self.assertEqual((s["confirmed_net"], s["net"], s["fallback_count"]), ("100.00", None, 1))
        item, = self.statistics("samples", day=DAY, version=report["version"], metric="confirmed_net")["items"]
        self.assertEqual((item["date_source"], item["numerator"]), ("game", "100.00"))
        self.reconcile(batch(confirmation(row, revision=5, reason="补齐时间")))
        self.assertEqual(self.statistics(day=DAY)["summary"]["count"], 0)
        moved = self.statistics()["summary"]
        self.assertEqual((moved["count"], moved["fallback_count"], moved["net"]), (1, 0, "100.00"))

    def test_statistics_drilldown_tracks_only_current_confirmation_after_revision_and_revoke(self):
        row = self.create(market_type="spread", side="home", amount_basis="risk", stake="110", odds="-110")
        self.reconcile(batch(confirmation(row, risk_amount="110")))
        report = self.statistics()
        summary = report["summary"]
        self.assertEqual((summary["net"], summary["risk"], summary["roi_count"], summary["wins"], summary["hit_rate"]),
                         ("100.00", "110.00", 1, 1, 1))
        query = {"version": report["version"], "metric": "net", "inclusion": "included"}
        samples = self.statistics("samples", **query)
        self.assertEqual((samples["total"], samples["items"][0]["id"]), (1, row["id"]))
        self.assertEqual((samples["items"][0]["stat_date"], samples["items"][0]["date_source"]),
                         ("2026-12-13", "settlement"))
        self.reconcile(batch(confirmation(row, revision=2, actual_net="98", risk_amount="110", reason="手续费")))
        self.statistics("samples", expected=409, **query)
        revised = self.statistics()
        self.assertEqual((revised["summary"]["net"], revised["summary"]["net_count"]), ("98.00", 1))
        self.reconcile(batch({"id": row["id"], "revision": 3, "action": "revoke", "reason": "待核实"}))
        self.statistics("samples", version=revised["version"], metric="net", expected=409)
        removed = self.statistics()
        self.assertIsNone(removed["summary"]["net"])
        self.assertEqual(removed["pending"]["unchecked_count"], 1)
        fallback = self.statistics(day=DAY)["summary"]
        self.assertEqual((fallback["wins"], fallback["confirmed_net"], removed["summary"]["count"]), (1, None, 0))

    def test_statistics_exact_cash_cohort_unknown_risk_and_true_zero(self):
        self.create(amount_basis="risk", stake="200")
        rows = [self.create() for _ in range(4)]
        self.reconcile(batch(*[
            confirmation(row, status=status, actual_net=net, risk_amount=risk)
            for row, (status, net, risk) in zip(rows, (
                ("win", "100", "110"), ("loss", "-100", "100"), ("push", "0", "50"), ("void", "0", "80"),
            ), strict=True)
        ]))
        report = self.statistics()
        summary = report["summary"]
        self.assertEqual((summary["net"], summary["risk"], summary["roi"], summary["hit_rate"], summary["pushes"]),
                         ("0.00", "260.00", 0, 0.5, 1))
        self.assertEqual(report["pending"]["risk"], "200.00")
        self.create()
        missing = self.create()
        self.reconcile(batch(confirmation(missing, actual_net="30")))
        report = self.statistics()
        summary = report["summary"]
        self.assertEqual((summary["net"], summary["roi_net"], summary["risk"], summary["roi_count"], summary["roi"]),
                         ("30.00", "0.00", "260.00", 3, 0))
        self.assertEqual((summary["missing_risk_count"], summary["missing_risk_net"]), (1, "30.00"))
        excluded = self.statistics("samples", metric="roi", version=report["version"], inclusion="excluded")
        item = next(x for x in excluded["items"] if x["id"] == missing["id"])
        self.assertFalse(item["included"])
        self.assertTrue(item["reasons"])

    def test_statistics_101_confirmed_rows_across_pages_and_beijing_midnight(self):
        rows = [self.create() for _ in range(101)]
        self.reconcile(batch(*(confirmation(row, actual_net="1", risk_amount="1") for row in rows[:100])))
        self.reconcile(batch(confirmation(rows[-1], actual_net="1", risk_amount="1",
                                          actual_settled_at="2026-12-12T16:00:00Z")))
        before = self.create()
        self.reconcile(batch(confirmation(before, status="loss", actual_net="-5", risk_amount="5",
                                          actual_settled_at="2026-12-12T15:59:59.999999Z")))
        self.assertEqual(self.statistics(day="2026-12-12")["summary"]["net"], "-5.00")
        report = self.statistics()
        self.assertEqual(report["scope"]["timezone"], "Asia/Shanghai")
        self.assertEqual((report["summary"]["net"], report["summary"]["net_count"]), ("101.00", 101))
        query = {"version": report["version"], "metric": "net", "limit": 100, "inclusion": "included"}
        first = self.statistics("samples", **query)
        self.assertEqual((len(first["items"]), first["total"]), (100, 101))
        self.assertTrue(first["next_cursor"])
        second = self.statistics("samples", cursor=first["next_cursor"], **query)
        self.assertEqual((len(second["items"]), second["total"], second["next_cursor"]), (1, 101, None))
        self.assertEqual(first["summary"], second["summary"])
        self.assertEqual({item["id"] for item in first["items"] + second["items"]}, {row["id"] for row in rows})

    def test_statistics_dst_fold_groups_and_recovery_follow_actual_instants(self):
        # The second 01:15 in New York is later than the first 01:45. Insert in
        # reverse order as well: neither wall time nor insertion order is a clock.
        game = dict(GAME, game_date="2026-10-31")
        rounds = [
            ("01:45:00-04:00", "spread", "win", "20.01"),
            ("01:15:00-05:00", "total", "loss", "-12.27"),
            ("01:30:00-05:00", "spread", "push", "0"),
            ("01:45:00-05:00", "total", "loss", "-7.73"),
            ("02:00:00-05:00", "total", "void", "0"),
            ("02:05:00-05:00", "spread", "win", "20"),
        ]
        proposals = []
        for when, market, outcome, amount in reversed(rounds):
            row = self.create(game=game, market_type=market, side="home" if market == "spread" else "over")
            proposals.append(confirmation(row, status=outcome, actual_net=amount, risk_amount="25",
                                          actual_settled_at="2026-11-01T" + when))
        self.reconcile(batch(*proposals))
        report = self.statistics(day="2026-11-01")
        self.assertEqual(report["summary"]["net"], "20.01")
        self.assertEqual(report["series"][-1]["cumulative"], "20.01")
        self.assertEqual([g["summary"]["count"] for g in report["games"]], [6])
        self.assertEqual({g["key"]: g["summary"]["net"] for g in report["markets"]},
                         {"spread": "40.01", "total": "-20.00"})
        self.assertEqual(report["streak"], {"wins": 1, "losses": 2, "current": "win", "length": 1})
        drawdown = report["drawdown"]
        self.assertEqual(drawdown["amount"], "20.00")
        for key, index in (("peak_at", 0), ("trough_at", 3), ("recovered_at", 5)):
            self.assertEqual(datetime.fromisoformat(drawdown[key]),
                             datetime.fromisoformat("2026-11-01T" + rounds[index][0]))
        market = self.statistics(day="2026-11-01", market="total")
        self.assertEqual(market["summary"]["net"], "-20.00")
        self.assertEqual(market["today"], report["today"])
        self.assertEqual(market["version"], report["version"])
        details = self.statistics("samples", day="2026-11-01", metric="net", version=report["version"],
                                  game=report["games"][0]["key"], market="total", inclusion="included")
        self.assertEqual(details["summary"], market["summary"])
        self.assertEqual(details["total"], 3)
        self.assertEqual({r["game_date"] for r in details["items"]}, {game["game_date"]})

    def test_restart_reads_saved_record_in_fresh_process(self):
        body = wager(notes="survives restart")
        with client() as first:
            response = first.post(BASE, headers=ORIGIN, json=body)
            self.assertEqual(response.status_code, 201, response.text)
            created = response.json()
            request = batch(confirmation(created, risk_amount="110"))
            receipt = self.reconcile(request)
            saved = first.get(f"{BASE}/{created['id']}").json()
            self.assertEqual(saved["reconciliation"]["actual_net"], "100")
        worker = """
import _isolation
import json, os, sys
os.environ['DOGHUNT_DATABASE_URL'] = os.environ['DOGHUNT_TEST_WAGERS_POSTGRES_URL']
from fastapi.testclient import TestClient
from app.main import create_app
with TestClient(create_app(), base_url='http://127.0.0.1:8016', client=('127.0.0.1', 12345)) as http:
    replay = http.post('/api/wagers/reconciliations', headers={'Origin': 'http://127.0.0.1:4173'}, json=json.load(sys.stdin))
    assert replay.status_code == 200, replay.text
    response = http.get('/api/wagers/' + sys.argv[1])
    assert response.status_code == 200, response.text
    print(json.dumps([response.json(), replay.json()], ensure_ascii=False))
"""
        result = subprocess.run([sys.executable, "-c", worker, saved["id"]], cwd=BACKEND_ROOT,
                                env={**os.environ, "PYTHONPATH": str(BACKEND_ROOT / "tests")},
                                input=json.dumps(request), capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, "fresh process could not load the stored wager")
        self.assertEqual(json.loads(result.stdout.splitlines()[-1]), [saved, receipt])
