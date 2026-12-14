"""Offline local finals; check_scoring_pg is called only by the isolated PG harness."""
import _isolation  # noqa: F401
import unittest
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import select
from test_forecast_archive import chat_data, tracks
from test_memory_store import temp_database

from app.db.session import session_scope
from app.models.forecast import PredictionScore, Result
from app.models.wagers import Wager
from app.services.forecast import archive, scoring
from app.services.wagers import WagerError

DAY = '2026-06-07'
TIP = '2026-06-07T22:00:00Z'
CAPTURED = datetime(2026, 6, 8, 2, tzinfo=UTC)
REFRESH = '/api/statistics/results/refresh'
RULE = 'full_game_ot'


def schedule(score=108, minutes=0, **extra):
    game = dict(id=7250, date=DAY, home='Boston Celtics', away='Los Angeles Lakers',
                home_score=score, away_score=104, status='Final/OT', starts_at=TIP)
    game.update(extra)
    return dict(provider='BALLDONTLIE', fetched_at=(CAPTURED + timedelta(minutes=minutes)).isoformat(),
                games=[game], dates=[DAY])


def pregame():
    data = chat_data(str(uuid4()))
    payload = data['payload']
    payload['events'][0].update(id='result-game', commence_time=TIP)
    payload['selection']['event_id'] = 'result-game'
    card = payload['analysis'].pop('a')
    card['event_id'] = 'result-game'
    payload['analysis']['result-game'] = card
    data['reply'] = '让分：推荐客队 +2.5'
    data['judgments'] = [dict(event_id='result-game', market='spread', decision='recommend', side='away', line=2.5)]
    return archive.archive_chat(**data)


def check_scoring_pg(case):
    """Through the mounted HTTP routes, preserving a real confirmed ledger entry."""
    from test_wagers_postgres import ORIGIN, batch, confirmation

    run = pregame()
    game = dict(game_date=DAY, home_team='BOS', away_team='LAL')
    wager = case.create(game=game, odds='-110', stake='110', amount_basis='risk',
                        market_type='spread', side='home', line='-2.5')
    case.reconcile(batch(confirmation(wager)))
    path = '/api/statistics/suggestions/' + wager['id']
    stored = case.http.get('/api/wagers/' + wager['id']).json()

    def refresh():
        response = case.http.post(REFRESH, json={}, headers=ORIGIN)
        case.assertEqual(response.status_code, 200, response.text)
        return response.json()

    with patch.object(scoring, 'load_schedule', return_value=schedule()) as local:
        case.assertEqual(case.http.post(REFRESH, json={}).status_code, 403)
        case.assertEqual(case.http.post(REFRESH, json={'url': 'unused'}, headers=ORIGIN).status_code, 422)
        case.assertEqual(case.http.get(path + '?rule=full_game_ot&rule=full_game_ot').status_code, 422)
        case.assertEqual(case.http.get(path).json()['state'], 'pending')
        case.assertEqual(refresh()['scored'], 2)
        case.assertEqual(refresh()['scored'], 0)
        case.assertEqual(case.http.get(path).json()['state'], 'manual')
        checked = case.http.get(path, params={'rule': RULE}).json()
        case.assertEqual((checked['status'], checked['calculated_net'], checked['difference']), ('win', '100', '0'))
        local.return_value = schedule(108, 2, starts_at=None)
        case.assertEqual(refresh()['unchanged'], 1)
        local.return_value = schedule(105, 1)
        case.assertEqual(refresh()['skipped'], 1)
        case.assertEqual(case.http.get(path, params={'rule': RULE}).json()['status'], 'win')
        local.return_value = schedule(105, 3)
        case.assertEqual(case.http.get(path, params={'rule': RULE}).json()['state'], 'pending')
        case.assertEqual(refresh()['revised'], 1)
        revised = case.http.get(path, params={'rule': RULE}).json()
        case.assertEqual((revised['state'], revised['result_revision'], revised['actual_net'], revised['difference']),
                         ('discrepancy', 2, '100', '210'))
        case.assertEqual(case.http.get('/api/wagers/' + wager['id']).json(), stored)
        case.assertEqual(archive.get_run(run['request_id']), run)


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (archive, scoring):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        self.local = self.enterContext(patch.object(scoring, 'load_schedule', return_value=schedule()))

    def wager(self, **fields):
        values = dict(id=uuid4(), client_request_id=uuid4(), request_hash='a'*64, game_date=CAPTURED.date()-timedelta(days=1),
                      home_team='BOS', away_team='LAL', revision=1, status='pending', created_at=CAPTURED,
                      updated_at=CAPTURED, currency='CNY', stake=Decimal(110), amount_basis='risk', odds_format='american',
                      odds=Decimal(-110), market_type='spread', side='home', line=Decimal('-2.5'))
        with session_scope() as session:
            session.add(Wager(**{**values, **fields}))
        return values['id']

    def test_nonfinal_ambiguous_or_invalid_rows_are_not_scored(self):
        pregame()
        for changes in [dict(status='Q4'), dict(status='Finalized'), dict(status_state='live'), dict(postponed=True),
                        dict(home_score=104), dict(home_score=False), dict(home_score=-1), dict(starts_at='invalid'),
                        dict(starts_at='2026-06-08T02:00:00Z'), dict(home='missing')]:
            with self.subTest(changes=changes):
                self.local.return_value = schedule(**changes)
                self.assertEqual(scoring.refresh_results().skipped, 1)
        self.local.return_value = schedule()
        self.local.return_value['games'].append(dict(schedule()['games'][0], id=90, status='Q4'))
        self.assertEqual(scoring.refresh_results().skipped, 2)
        with session_scope() as session:
            self.assertIsNone(session.scalar(select(Result)))
            self.assertIsNone(session.scalar(select(PredictionScore)))
        for invalid in (None, dict(schedule(), provider='other'), dict(schedule(), fetched_at='unknown')):
            self.local.return_value = invalid
            with self.assertRaises(WagerError):
                scoring.refresh_results()

    def test_same_final_advances_watermark_without_new_revision(self):
        pregame()
        self.assertEqual(scoring.refresh_results().added, 1)
        self.local.return_value = schedule(108, 2, starts_at=None)
        self.assertEqual(scoring.refresh_results().unchanged, 1)
        for minute in (1, 2):
            self.local.return_value = schedule(105, minute, starts_at=None)
            stale = scoring.refresh_results()
            self.assertEqual((stale.skipped, stale.revised, stale.scored), (1, 0, 0))
        with session_scope() as session:
            self.assertEqual(session.scalars(select(Result)).one().home_score, 108)
        self.local.return_value = schedule(105, 3, starts_at=None)
        self.assertEqual(scoring.refresh_results().revised, 1)

    def test_pregame_schedule_refresh_does_not_create_an_untimed_alias(self):
        snap = schedule(minutes=-600, status=TIP)
        for field in ('starts_at', 'home_score', 'away_score'):
            snap['games'][0].pop(field)
        self.local.return_value = snap
        self.assertEqual(scoring.refresh_results().added, 0)
        self.assertTrue(pregame()['predictions'])

    def test_live_before_first_final_blocks_late_old_snapshot(self):
        pregame()
        self.local.return_value = schedule(108, 5, status='Q4')
        scoring.refresh_results()
        self.local.return_value = schedule(105, 2)
        self.assertEqual(scoring.refresh_results().added, 0)
        self.local.return_value = schedule(105, 6)
        self.assertEqual(scoring.refresh_results().added, 1)

    def test_withdrawn_final_never_restores_an_older_score(self):
        from app.services.forecast import evaluation, notes
        from app.api.routes.evaluation import EvaluationQuery
        from types import SimpleNamespace

        key = tracks(pregame())['model']
        game = SimpleNamespace(game_id=UUID(key['game_id']), game_revision=1, market='spread')
        for module in (evaluation, notes):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        ticket = self.wager()
        scoring.refresh_results()
        self.local.return_value = schedule(105, 1)
        scoring.refresh_results()
        self.local.return_value = schedule(105, 5, status='Q4', status_state='live')
        self.assertEqual(scoring.refresh_results().withdrawn, 1)
        self.assertEqual(scoring.suggestion(ticket, RULE).state, 'pending')
        self.assertFalse(notes.history(game)['can_save'])
        self.local.return_value = schedule(108, 2)
        self.assertEqual(scoring.refresh_results().scored, 0)
        group, = evaluation.report(EvaluationQuery(phase='final', engine='model', market='spread'))['groups']
        self.assertEqual(group['recommendations']['pending'], 1)
        self.local.return_value = schedule(105, 6)
        self.assertEqual(scoring.refresh_results().revised, 1)
        self.assertEqual(scoring.suggestion(ticket, RULE).result_revision, 3)
        self.assertTrue(notes.history(game)['can_save'])

    def test_immutable_scores_and_current_final(self):
        run = pregame()
        identifier = self.wager()
        first = scoring.refresh_results()
        self.assertEqual((first.added, first.scored), (1, 2))
        self.assertEqual(scoring.refresh_results().unchanged, 1)
        self.assertEqual(scoring.suggestion(identifier, RULE).status, 'win')
        self.local.return_value = schedule(105, 1)
        self.assertEqual(scoring.suggestion(identifier, RULE).state, 'pending')
        new = scoring.refresh_results()
        self.assertEqual((new.revised, new.scored), (1, 2))
        self.local.return_value = schedule()
        self.assertEqual(scoring.refresh_results().skipped, 1)
        self.assertEqual(scoring.suggestion(identifier, RULE).status, 'loss')
        self.assertEqual(archive.get_run(run['request_id']), run)
        with session_scope() as session:
            self.assertEqual(len(session.scalars(select(Result)).all()), 2)
            for engine, expected in [('program', ['win', 'loss']), ('model', ['loss', 'win'])]:
                identifier = UUID(tracks(run)[engine]['id'])
                scores = session.scalars(select(PredictionScore).filter_by(prediction_id=identifier)
                                          .order_by(PredictionScore.result_revision))
                self.assertEqual([item.verdict for item in scores], expected)

    def test_changed_schedule_does_not_score_an_old_revision(self):
        original = pregame()
        moved = datetime.fromisoformat(TIP) + timedelta(hours=1)
        with session_scope() as session:
            archive.resolve_game(session, source='odds', source_id='result-game', game_date=moved.date(),
                                 home_team='BOS', away_team='LAL', commence_time=moved,
                                 observed_at=moved - timedelta(hours=2), allow_reschedule=True)
        self.local.return_value = schedule(starts_at=moved.isoformat())
        report = scoring.refresh_results()
        self.assertEqual((report.added, report.scored), (1, 0))
        self.assertEqual(archive.get_run(original['request_id']), original)
        old = self.wager(commence_time=datetime.fromisoformat(TIP), time_source='odds')
        self.assertEqual(scoring.suggestion(old, RULE).state, 'manual')
        current = self.wager()
        self.assertEqual(scoring.suggestion(current, RULE).state, 'ready')
        self.local.return_value = schedule(minutes=1, date='2026-06-08', status='Postponed')
        self.local.return_value['dates'] = ['2026-06-08']
        self.assertEqual(scoring.suggestion(current, RULE).state, 'pending')

    def test_manual_boundary_and_exact_amounts(self):
        scoring.refresh_results()
        self.assertEqual(scoring.suggestion(self.wager()).state, 'manual')
        for changes in [dict(market_type=None), dict(side=None), dict(line=Decimal('2.25')),
                        dict(status='void', settled_at=CAPTURED),
                        dict(game_ref='bdl:2026-06-07:1:0000000000000000'), dict(amount_basis=None),
                        dict(odds_format='decimal'), dict(odds=Decimal(99)), dict(stake=None)]:
            with self.subTest(changes=changes):
                item = scoring.suggestion(self.wager(**changes), RULE)
                self.assertEqual(item.state, 'manual')
                self.assertIsNone(item.calculated_net)
        for market, side, line, expected, net in [('spread', 'home', '-4', 'push', '0'),
                                                   ('spread', 'away', '3', 'loss', '-110'),
                                                   ('total', 'over', '211.5', 'win', '100'),
                                                   ('total', 'under', '212', 'push', '0'),
                                                   ('total', 'under', '211', 'loss', '-110')]:
            item = scoring.suggestion(self.wager(market_type=market, side=side, line=Decimal(line)), RULE)
            self.assertEqual((item.status, item.calculated_net), (expected, net))
        with self.assertRaises(WagerError) as caught:
            scoring.suggestion(uuid4())
        self.assertEqual(caught.exception.status, 404)
