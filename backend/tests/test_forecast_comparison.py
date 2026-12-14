"""Compare real archived examples and local finals on a disposable SQLite connection."""
import _isolation  # noqa: F401
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from test_forecast_archive import tracks
from test_forecast_scoring import CAPTURED, DAY, TIP, pregame, schedule
from test_memory_store import temp_database

from app.db.session import session_scope
from app.main import create_app
from app.models.comparison import ComparisonRule
from app.models.forecast import Prediction, PredictionRef, PredictionScore
from app.models.wagers import Wager
from app.services.forecast import archive, comparison, scoring

URL = '/api/statistics/comparison'
TRADE = datetime.fromisoformat(TIP) - timedelta(minutes=20)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (archive, scoring, comparison):
            self.enterContext(patch.object(module, 'transaction', session_scope))
        self.local = self.enterContext(patch.object(scoring, 'load_schedule', return_value=schedule()))
        self.predictions = tracks(pregame())
        self.model = UUID(self.predictions['model']['id'])
        self.client = TestClient(create_app(), base_url='http://127.0.0.1:8016', client=('127.0.0.1', 12345))
        self.addCleanup(self.client.close)

    def get(self, **params):
        response = self.client.get(URL, params=params or {'preset': 'all'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertTrue(response.headers['x-trace-id'])
        return response.json()

    def wager(self, confirmed=True, **changes):
        data = dict(id=uuid4(), client_request_id=uuid4(), request_hash='a'*64, game_date=TRADE.date(),
                    home_team='BOS', away_team='LAL', revision=1, status='pending', placed_at=TRADE,
                    created_at=CAPTURED, updated_at=CAPTURED, stake=Decimal('110.50'), amount_basis='risk',
                    currency='CNY', odds=Decimal(-110), odds_format='american', market_type='spread',
                    side='home', line=Decimal('-2.5'), prediction_id=self.model, selection='主队')
        row = Wager(**{**data, **changes})
        with session_scope() as session:
            session.add(row)
        if confirmed:
            self.rule(row.id, True)
        return str(row.id)

    def rule(self, key, confirmed):
        with session_scope() as session:
            session.add(ComparisonRule(wager_id=key, revision=1, confirmed=confirmed,
                                       client_request_id=uuid4(), recorded_at=CAPTURED))

    def test_exact_link_cross_page_and_revised_final(self):
        scoring.refresh_results()
        first = self.wager(decision_source='joint')
        second = self.wager(side='away', line=Decimal('2.5'))
        with session_scope() as session:
            session.add(PredictionRef(prediction_id=self.model, marked_at=CAPTURED))
        report = self.get(preset='all', limit=1)
        self.assertEqual(report['scope'], {'from': DAY, 'to': DAY, 'timezone': 'America/New_York'})
        self.assertEqual(report['summary'], dict(wagers=2, strict=2, ai_games=1, personal_only=1,
                                                both_wrong=1, ai_only=0, both_right=0, push=0, excluded=0))
        continuation = dict(preset='all', version=report['version'], cursor=report['next_cursor'], limit=1)
        more = self.get(**continuation)
        self.assertIsNone(more['next_cursor'])
        self.assertEqual(more['summary'], report['summary'])
        self.assertEqual({r['wager_id'] for r in report['items'] + more['items']}, {first, second})
        one, = self.get(**{'from': DAY, 'to': DAY}, relation='opposite', decision_source='joint',
                        market='spread', outcome='personal_only')['items']
        self.assertEqual((one['game_revision'], one['ai_line'], one['line'], one['stake'], one['currency'],
                          one['amount_basis'], one['selection']), (1, '2.5', '-2.5', '110.5', 'CNY', 'risk', '主队'))
        self.assertTrue(one['marked_at'])
        self.assertEqual(one['prediction_id'], str(self.model))
        self.assertEqual(self.get(preset='all', decision_source='unmarked')['items'][0]['wager_id'], second)
        self.local.return_value = schedule(105, 1)
        scoring.refresh_results()
        self.assertEqual(self.client.get(URL, params=continuation).status_code, 409)
        changed = self.get()
        self.assertEqual((changed['summary']['ai_only'], changed['summary']['both_right']), (1, 1))
        self.assertEqual({r['result_revision'] for r in changed['items']}, {2})
        self.assertEqual({r['status'] for r in changed['items']}, {'pending'})

    def test_bulk_preview_flags_wrong_outcome_even_if_net_matches_hand_entry(self):
        from app.services import reconciliation
        from app.api.wager_inputs import ReconciliationBatch
        scoring.refresh_results()
        ids = [self.wager(stake=Decimal('110')) for _ in range(2)]
        batch = ReconciliationBatch(client_request_id=uuid4(), mode='preview', items=[
            dict(id=i, revision=1, status='loss', actual_net='-110', risk_amount='110',
                 actual_settled_at='2026-06-08T04:00:00Z') for i in ids])
        with patch.object(reconciliation, 'transaction', session_scope):
            receipt = reconciliation.reconcile(batch)
        self.assertEqual(receipt.total_net, '-220')
        self.assertTrue(all(i.discrepancy and i.score_status == 'win' for i in receipt.items))

    def test_ticket_revision_and_rule_reversal_invalidate_pages(self):
        scoring.refresh_results()
        first = UUID(self.wager())
        self.wager()
        page = self.get(preset='all', limit=1)
        params = dict(preset='all', cursor=page['next_cursor'], version=page['version'])
        self.assertEqual(self.client.get(URL, params=dict(params, relation='opposite')).status_code, 409)
        self.rule(first, False)
        self.assertEqual(self.client.get(URL, params=params).status_code, 409)
        self.assertFalse(self.get(preset='all', outcome='excluded')['items'][0]['rule_confirmed'])
        self.rule(first, True)
        self.assertEqual(self.get()['summary']['strict'], 2)
        with session_scope() as session:
            session.get(Wager, first).revision += 1
        self.assertEqual(self.get()['summary']['strict'], 1)
        self.assertEqual(self.client.get(URL, params=params).status_code, 409)

    def test_exclusions_are_explained_without_inferring_adoption(self):
        scoring.refresh_results()
        locked = datetime.fromisoformat(self.predictions['model']['locked_at'])
        expected = {
            self.wager(placed_at=locked): '未在成交前',
            self.wager(placed_at=None): '缺少实际成交时间',
            self.wager(placed_at=datetime.fromisoformat(TIP)): '不在开赛前',
            self.wager(line=Decimal('2.5')): '盘口不同',
            self.wager(line=Decimal('-2.25')): '整数或半分',
            self.wager(status='void', settled_at=CAPTURED): '作废',
            self.wager(confirmed=False): '尚未确认',
            self.wager(market_type='total', side='over', line=Decimal('210')): '玩法不同',
            self.wager(prediction_id=uuid4()): '未找到',
            self.wager(prediction_id=None): '未明确关联',
            self.wager(prediction_id=UUID(self.predictions['program']['id'])): '观望',
            self.wager(home_team='SAS', prediction_id=None): '当前比赛',
        }
        report = self.get()
        self.assertEqual((report['summary']['strict'], report['summary']['excluded']), (0, len(expected)))
        for row in report['items']:
            self.assertIn(expected[row['wager_id']], ''.join(row['reasons']))
            self.assertEqual(row['decision_source'], 'unmarked')
        self.assertEqual(self.get(preset='all', relation='watch')['total'], 1)
        self.assertEqual(self.get(preset='all', relation='unanalyzed')['total'], 1)

    def test_push_is_not_a_win_and_wrong_scoring_rule_excluded(self):
        with session_scope() as session:
            spread = session.get(Prediction, self.model)
            p = session.query(Prediction).filter_by(run_id=spread.run_id, engine='model', market='total').one()
            p.decision, p.side, p.line = 'recommend', 'under', Decimal(212)
            p.eligible, p.exclusion = True, None
            self.model = p.id
        self.wager(market_type='total', line=Decimal(212), side='over')
        self.assertIn('终场', ''.join(self.get()['items'][0]['reasons']))
        scoring.refresh_results()
        summary = self.get()['summary']
        self.assertEqual((summary['strict'], summary['push'], summary['both_right']), (1, 1, 0))
        with session_scope() as session:
            session.get(PredictionScore, (self.model, 1)).detail = {'rule': 'other'}
        self.assertIn('参考评分规则', ''.join(self.get()['items'][0]['reasons']))

    def test_empty_range_and_local_http_validation(self):
        empty = self.get()
        self.assertEqual((empty['items'], empty['summary']['ai_games'], empty['total']), ([], 0, 0))
        self.assertEqual(empty['scope']['from'], empty['scope']['to'])
        for bad in ('?limit=101', '?from=' + DAY, '?preset=7d&preset=all', '?decision_source=same',
                    '?relation=ai', '?cursor=1:' + 'a'*32, '?unknown=1'):
            response = self.client.get(URL + bad)
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertTrue(response.headers['x-trace-id'])
        self.assertEqual(self.client.get(URL, headers={'Origin': 'https://example.org'}).status_code, 403)
