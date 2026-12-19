"""每日预测手动回看：只读已保存的结论，不取数、不调用模型或写状态。"""

import _isolation  # noqa: F401
import unittest
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes.predictions import router as predictions_router
from app.db.session import get_engine, session_scope
from app.models.forecast import AnalysisRun, Game, GameRevision, Prediction
from app.models.forecast_budget import BudgetClaim, ProviderBudget, TaskBudget
from app.models.slots import AnalysisSlot
from app.services.forecast import archive, daily_auto, daily_history, protocol
from test_memory_store import temp_database

START = datetime(2026, 12, 2, 1, 0, tzinfo=UTC)  # 12 月 1 日晚，美东比赛日
DAY = '2026-12-01'
OTHER_DAY = '2026-12-02'
PRIMARY = protocol.PRIMARY
HASH = 'a' * 64


MATCHUPS = [('BOS', 'LAL'), ('NYK', 'CHI'), ('MIA', 'MIL'), ('DEN', 'GSW'), ('PHX', 'DAL'),
            ('MIN', 'OKC'), ('CLE', 'PHI'), ('SAC', 'MEM'), ('IND', 'ATL'), ('TOR', 'ORL'),
            ('HOU', 'SAS'), ('UTA', 'POR'), ('BKN', 'WAS')]


def add_game(source_id='1001', *, start=START, home=None, away=None, game_date=None):
    if home is None or away is None:
        home, away = MATCHUPS[int(source_id) % len(MATCHUPS)]
    with session_scope() as session:
        revision = archive.resolve_game(
            session, source='bdl', source_id=source_id, game_date=game_date or date.fromisoformat(DAY),
            home_team=home, away_team=away, commence_time=start,
        )
        return revision.game_id, revision.revision


def add_slot(game_id, revision, engine, *, key='slot', state='pending', run_id=None, deadline,
             registered_at=None, locked_at=None, version_hash=HASH, offset=PRIMARY,
             protocol_name=protocol.PROTOCOL, versions=None, reason=None):
    at = registered_at or (deadline or START) - timedelta(minutes=5)
    frozen = state in ('locked', 'late', 'failed') or run_id is not None
    slot = AnalysisSlot(
        id=uuid4(), game_id=game_id, game_revision=revision, protocol=protocol_name, book='offline',
        offset_minutes=offset, engine=engine, versions=versions or {'model': 'offline-model'},
        version_hash=version_hash, registered_at=at, schedule_completed_at=at - timedelta(seconds=1),
        deadline=deadline, captured_at=at if frozen else None, staged_at=at if frozen else None,
        locked_at=locked_at if locked_at is not None else (at if frozen else None),
        snapshot_hash=HASH if frozen else None, snapshot={'key': key} if frozen else None,
        evidence={}, run_id=run_id, state=state, reason=reason,
    )
    with session_scope() as session:
        session.add(slot)
    return slot.id


def add_run(engine, *, outcome='done', ended_at=None, reply='理由：已保存的复核。', game_id=None,
            revision=None, requests=None):
    at = ended_at or (START - timedelta(minutes=55))
    run_id = uuid4()
    run = AnalysisRun(
        id=run_id, request_id=f'history-{run_id}', request_hash=HASH, source='daily', kind='analysis',
        outcome=outcome, started_at=at - timedelta(seconds=10), ended_at=at, model='offline-model',
        reply=reply if outcome == 'done' else '', versions={'prompt_version': 'daily-v1'},
        snapshot={'saved': True}, snapshot_hash=HASH,
    )
    with session_scope() as session:
        session.add(run)
        session.flush()
        if game_id is not None:
            for request in requests or ():
                market, decision, side, line = request
                session.add(Prediction(
                    id=uuid4(), run_id=run_id, game_id=game_id, game_revision=revision,
                    event_id=f'event-{game_id}', market=market, engine=engine, decision=decision,
                    side=side, line=line, estimate=Decimal('2.5') if market == 'spread' else None,
                    confidence='中' if decision == 'lean' else None, probability=Decimal('0.57'),
                    book='offline', basis=None, detail={}, locked_at=at, eligible=True, exclusion=None,
                ))
    return run_id


def add_claim(slot_id, *, state='reserved', deadline=None):
    provider = 'daily-chat'
    starts = datetime(2026, 11, 30, tzinfo=UTC)
    task_id = uuid4()
    reserved = (deadline or START - timedelta(minutes=60)) - timedelta(minutes=10)
    with session_scope() as session:
        session.add(ProviderBudget(
            provider=provider, starts_at=starts, ends_at=starts + timedelta(days=1), currency='USD',
            max_calls=10, daily_calls=10, max_cost=Decimal('10'), daily_cost=Decimal('10'), approval_ref='offline',
        ))
        session.flush()
        session.add(TaskBudget(
            task_id=task_id, provider=provider, provider_start=starts, starts_at=starts, ends_at=starts + timedelta(days=1),
            currency='USD', max_calls=10, daily_calls=10, max_cost=Decimal('10'), daily_cost=Decimal('10'),
            approval_ref='offline', model='offline-model', protocol=protocol.PROTOCOL, book='offline',
            version_hash=HASH, game_date=date.fromisoformat(DAY), stages=[PRIMARY], slot_ids=[str(slot_id)],
        ))
        session.flush()
        session.add(BudgetClaim(
            request_id=uuid4(), task_id=task_id, slot_id=slot_id, provider=provider, model='offline-model',
            stage=PRIMARY, snapshot_hash=HASH, state=state, max_cost=Decimal('1'),
            actual_cost=Decimal('0.1') if state in ('success', 'timeout', 'failed') else None,
            reserved_at=reserved, deadline=deadline or (START - timedelta(minutes=60)),
            settled_at=reserved + timedelta(minutes=1) if state in ('success', 'timeout', 'failed') else None,
        ))


class DailyHistoryServiceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        self.engine = get_engine()

    def test_saved_runs_are_read_without_touching_live_services_or_writing(self):
        game_id, revision = add_game()
        rules = add_run('program', game_id=game_id, revision=revision, requests=[
            ('spread', 'recommend', 'home', Decimal('-3.5')), ('total', 'pass', None, None)])
        model = add_run('model', ended_at=START - timedelta(minutes=54), game_id=game_id, revision=revision,
                        requests=[('spread', 'lean', 'away', Decimal('3.5'))])
        add_slot(game_id, revision, 'program', state='locked', run_id=rules, deadline=START - timedelta(minutes=60))
        add_slot(game_id, revision, 'model', state='locked', run_id=model,
                 registered_at=START - timedelta(minutes=65),
                 deadline=START - timedelta(minutes=50), versions={
                     'model': 'offline-model', 'prompt_version': 'daily-v1',
                     'prompt_sha256': HASH, 'knowledge': {'version': 3}})
        before_counts = self.counts()
        guard = AssertionError('历史回看触达了自动服务')
        with patch.object(daily_auto, 'today', side_effect=guard), \
                patch.object(daily_auto, 'status', side_effect=guard), \
                patch.object(daily_auto, 'refresh', side_effect=guard), \
                patch.object(daily_auto, 'load_schedule', side_effect=guard), \
                patch.object(daily_auto.board, 'refresh_board', side_effect=guard), \
                patch.object(daily_auto.daily_invoke, 'make_invoke', side_effect=guard), \
                patch.object(daily_auto, '_current_block', side_effect=guard), \
                patch.object(daily_auto, '_read_progress', side_effect=guard):
            report = daily_history.day(DAY)
        self.assertTrue(report['read_only'])
        self.assertEqual(report['day'], DAY)
        self.assertEqual(report['timezone'], 'America/New_York')
        self.assertIsNone(report['message'])
        game = report['games'][0]
        self.assertEqual(game['source_id'], 1001)
        self.assertEqual((game['home'], game['away'], game['home_code'], game['away_code']), ('Boston Celtics', 'Los Angeles Lakers', 'BOS', 'LAL'))
        self.assertEqual(game['commence_time'], '2026-12-02T01:00:00+00:00')
        self.assertEqual((game['status'], game['status_label'], game['message']), ('completed', '已完成', None))
        self.assertEqual(game['rules']['markets']['spread']['decision'], 'recommend')
        self.assertEqual(game['rules']['markets']['spread']['line_display'], '主队 -3.5')
        self.assertEqual(game['rules']['markets']['total']['decision'], 'pass')
        self.assertEqual(game['rules']['generated_at'], '2026-12-02T00:05:00+00:00')
        self.assertEqual(game['ai']['state'], 'done')
        self.assertEqual(game['ai']['answer'], '理由：已保存的复核。')
        self.assertEqual(game['ai']['prompt_version'], 'daily-v1')
        self.assertEqual(game['ai']['knowledge'], {'version': 3})
        self.assertEqual(game['ai']['markets']['spread']['decision'], 'lean')
        self.assertEqual(game['has_eligible'], True)
        self.assertEqual(self.counts(), before_counts)

    def test_pending_claim_and_missing_program_slots_are_not_reported_as_done(self):
        game_id, revision = add_game('1002')
        deadline = START - timedelta(minutes=60)
        add_slot(game_id, revision, 'program', state='pending', deadline=deadline)
        model_slot = add_slot(game_id, revision, 'model', state='pending', deadline=deadline)
        add_claim(model_slot, state='reserved', deadline=deadline)
        report = daily_history.day(DAY)
        game = report['games'][0]
        self.assertEqual((game['status'], game['status_label']), ('not_generated', '未生成'))
        self.assertEqual((game['ai']['state'], game['ai']['state_label']), ('pending', '尚无结果'))
        self.assertFalse(game['ai']['will_use_ai'])
        self.assertFalse(game['ai']['ready'])
        self.assertIsNone(game['ai']['answer'])
        self.assertIsNone(game['rules']['markets']['spread'])
        self.assertFalse(game['has_eligible'])

    def test_disabled_ai_and_missing_or_superseded_slots_keep_stored_reason(self):
        deadline = START - timedelta(minutes=60)
        ids = [add_game('1003')[0], add_game('1004')[0], add_game('1005')[0]]
        revs = [1, 1, 1]
        add_slot(ids[0], revs[0], 'program', state='locked', deadline=deadline)
        add_slot(ids[0], revs[0], 'model', state='disabled', deadline=deadline)
        add_slot(ids[1], revs[1], 'program', state='missing', deadline=None, reason='unknown_start')
        add_slot(ids[1], revs[1], 'model', state='missing', deadline=None, reason='unknown_start')
        add_slot(ids[2], revs[2], 'program', state='superseded', deadline=None)
        add_slot(ids[2], revs[2], 'model', state='superseded', deadline=None)
        report = daily_history.day(DAY)
        games = {g['source_id']: g for g in report['games']}
        self.assertEqual(games[1003]['ai']['state'], 'disabled')
        self.assertEqual(games[1003]['ai']['state_label'], '已停用')
        self.assertIn('未启用', games[1003]['ai']['message'])
        self.assertEqual(games[1004]['status'], 'not_generated')
        self.assertEqual(games[1004]['ai']['state'], 'missed')
        self.assertEqual(games[1004]['rules']['reason'], 'unknown_start')
        self.assertEqual(games[1005]['rules']['status'], 'not_generated')
        self.assertIn('赛程已变更', games[1005]['rules']['message'])
        self.assertEqual(games[1005]['ai']['state'], 'missed')

    def test_other_dates_protocols_and_offsets_are_excluded(self):
        deadline = START - timedelta(minutes=60)
        game_id, revision = add_game('1006')
        add_slot(game_id, revision, 'program', state='pending', deadline=deadline, offset=protocol.OFFSETS[0])
        add_slot(game_id, revision, 'program', state='pending', deadline=deadline, protocol_name='other')
        other_id, other_revision = add_game('1007', start=START + timedelta(days=1), game_date=date.fromisoformat(OTHER_DAY))
        add_slot(other_id, other_revision, 'program', state='pending', deadline=deadline + timedelta(days=1))
        report = daily_history.day(DAY)
        self.assertEqual(report['games'], [])
        self.assertEqual(report['message'], '该比赛日没有已保存的预测记录。')
        self.assertEqual([d['day'] for d in daily_history.days()['days']], [OTHER_DAY])

    def test_days_returns_saved_primary_days_newest_first_with_game_counts(self):
        for i in range(2):
            game_id, revision = add_game(f'20{i:02d}')
            add_slot(game_id, revision, 'program', state='pending', deadline=START - timedelta(minutes=60))
        tomorrow = START + timedelta(days=1)
        game_id, revision = add_game('3001', start=tomorrow, game_date=date.fromisoformat(OTHER_DAY))
        add_slot(game_id, revision, 'program', state='pending', deadline=tomorrow - timedelta(minutes=60))
        answer = daily_history.days()
        self.assertTrue(answer['read_only'])
        self.assertEqual(answer['days'], [
            {'day': OTHER_DAY, 'game_count': 1}, {'day': DAY, 'game_count': 2},
        ])

    def test_invalid_day_is_rejected_before_querying(self):
        with patch.object(daily_history, '_read_session', side_effect=AssertionError('不应查询')):
            for bad in ('2026-2-01', '2026-02-30', '2026/12/01', '', None, ' 2026-12-01'):
                with self.assertRaises(ValueError):
                    daily_history.day(bad), bad

    def test_failed_history_read_rolls_back_and_restores_writable_connection(self):
        game_id, revision = add_game('4000')
        add_slot(game_id, revision, 'program', state='pending', deadline=START - timedelta(minutes=60))
        with patch.object(daily_history, '_payload', side_effect=SQLAlchemyError('read failed')):
            with self.assertRaises(daily_history.HistoryUnavailableError):
                daily_history.day(DAY)
        game_id, revision = add_game('4001')
        add_slot(game_id, revision, 'program', state='pending', deadline=START - timedelta(minutes=60))
        with session_scope() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(Game)), 2)
        self.assertEqual({g['source_id'] for g in daily_history.day(DAY)['games']}, {4000, 4001})

    def counts(self):
        with session_scope() as session:
            tables = (Game, GameRevision, AnalysisSlot, AnalysisRun, Prediction, TaskBudget, ProviderBudget)
            return tuple(session.scalar(select(func.count()).select_from(table)) for table in tables)


class DailyHistoryApiTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        app = FastAPI()
        app.include_router(predictions_router, prefix='/api/v1')
        self.http = self.enterContext(TestClient(app))

    def test_success_has_no_store_and_unknown_day_is_empty(self):
        with patch.object(daily_auto, 'today', side_effect=AssertionError('不应调用今日接口')):
            response = self.http.get('/api/v1/predictions/history', params={'day': DAY})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(response.json()['games'], [])
        days = self.http.get('/api/v1/predictions/history/days')
        self.assertEqual(days.status_code, 200)
        self.assertEqual(days.headers['cache-control'], 'no-store')

    def test_missing_and_malformed_day_are_unavailable_and_never_cached(self):
        missing = self.http.get('/api/v1/predictions/history')
        self.assertEqual(missing.status_code, 422)
        self.assertEqual(missing.headers['cache-control'], 'no-store')
        self.assertIn('请选择要查看的比赛日', missing.json()['detail'])
        for bad in ('2026/12/01', '2026-02-30', ''):
            response = self.http.get('/api/v1/predictions/history', params={'day': bad})
            self.assertEqual(response.status_code, 422, (bad, response.text))
            self.assertEqual(response.json()['detail'], '日期格式应为 YYYY-MM-DD。')
            self.assertEqual(response.headers['cache-control'], 'no-store')

    def test_database_failure_returns_503_with_no_store(self):
        for path in ('/api/v1/predictions/history', '/api/v1/predictions/history/days'):
            kwargs = {'params': {'day': DAY}} if path.endswith('/history') else {}
            with patch.object(daily_history, 'get_sessionmaker', side_effect=SQLAlchemyError('offline')):
                response = self.http.get(path, **kwargs)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(response.json()['detail'], '暂时无法读取已保存的预测记录，请稍后重试。')


if __name__ == '__main__':
    unittest.main()
