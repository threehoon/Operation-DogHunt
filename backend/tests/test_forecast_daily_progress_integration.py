"""The persisted single-open-day pointer gates registration, refresh and API access."""
import _isolation  # noqa: F401
import unittest
from copy import deepcopy
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes.predictions import router as predictions_router
from app.services.forecast import daily_auto, daily_progress
from forecast_day import AT, DAY, schedule
from test_forecast_daily_auto import DailyAutoBase


def two_day_schedule(*, finals_day=None, next_status='2026-12-03T01:00:00Z'):
    first = schedule(2)
    next_value = (date.fromisoformat(DAY) + timedelta(days=1)).isoformat()
    rows = deepcopy(first['games'])
    for row in rows:
        if finals_day is not None:
            row.update(status='Final/OT', home_score=110, away_score=104)
    second = deepcopy(rows)
    for row in second:
        row['id'] += 100
        row['date'] = next_value
        row['status'] = next_status
        row.pop('home_score', None)
        row.pop('away_score', None)
    payload = deepcopy(first)
    payload['dates'] = [DAY, next_value]
    payload['games'] = rows + second
    # A two-day query can only be captured after the first ET day has ended.
    completed = AT + timedelta(hours=5)
    payload['fetched_at'] = (completed - timedelta(minutes=1)).isoformat().replace('+00:00', 'Z')
    payload['capture_completed_at'] = completed.isoformat().replace('+00:00', 'Z')
    return payload


class PointerGateTests(DailyAutoBase):
    def setUp(self):
        super().setUp()
        self.worker_tick = self.enterContext(patch.object(daily_auto.worker, 'tick'))
        self.invoke_factory = self.enterContext(patch.object(daily_auto.daily_invoke, 'make_invoke'))
        self.invoke_factory.return_value = Mock()
        self.refresh = self.enterContext(patch.object(daily_auto.board, 'refresh_board'))

    def tick_with(self, inputs, now):
        self.now[0] = now
        with patch.object(daily_auto.local_day, 'inputs', return_value=inputs):
            return daily_auto.tick_once(self.settings)

    def test_past_unverified_day_blocks_registration_dispatch_and_automatic_refresh(self):
        self.worker_tick.return_value = {'incomplete': [], 'model_ready': [], 'registered': [],
                                          'expired': [], 'completed': []}
        # 19:00 ET on Dec 3: Dec 1 is over but its result is still unverified.
        now = datetime(2026, 12, 4, 0, 0, tzinfo=AT.tzinfo)
        result = self.tick_with({'schedule': schedule(2)}, now)
        self.worker_tick.assert_not_called()
        self.invoke_factory.assert_not_called()
        self.refresh.assert_not_called()
        self.assertEqual((result['day'], result['tick'], result['refreshed']), (None, None, False))
        self.assertEqual((result['progress']['phase'], result['progress']['waiting_reason']),
                         ('waiting', 'past_day_unverified'))
        self.assertEqual(daily_auto._state['last_tick']['day'], None)
        self.assertFalse(daily_auto._state['last_tick']['ok'])

    def test_closed_day_moves_dispatch_to_next_open_day_only(self):
        report = {'incomplete': [], 'model_ready': [], 'registered': [], 'expired': [], 'completed': []}
        self.worker_tick.return_value = report
        now = AT - timedelta(seconds=20)
        result = self.tick_with({'schedule': two_day_schedule()}, now)
        # A future game does not become callable while today's slate is not verified as closed.
        self.assertEqual(result['day'], DAY)
        self.assertEqual(self.worker_tick.call_args.args[0], DAY)
        self.assertEqual(result['progress']['phase'], 'active')
        self.worker_tick.reset_mock()
        # After Dec 1 finals are verified and the clock is Dec 2 ET, only the next open day dispatches.
        next_day = (date.fromisoformat(DAY) + timedelta(days=1)).isoformat()
        now2 = datetime(2026, 12, 2, 20, 0, tzinfo=AT.tzinfo)
        result2 = self.tick_with({'schedule': two_day_schedule(finals_day=DAY)}, now2)
        self.assertEqual(result2['day'], next_day)
        self.assertEqual(self.worker_tick.call_args.args[0], next_day)
        self.assertEqual(result2['progress']['active_day'], next_day)
        self.assertEqual(result2['progress']['closed_through'], DAY)

    def test_status_exposes_pointer_and_null_open_day_while_waiting(self):
        now = datetime(2026, 12, 4, 0, 0, tzinfo=AT.tzinfo)
        self.now[0] = now
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(2)):
            status = daily_auto.status(settings=self.settings)
        self.assertEqual((status['day'], status['progress']['phase']), (None, 'waiting'))
        self.assertEqual(status['today']['planned'], 0)


class PointerApiTests(DailyAutoBase):
    def setUp(self):
        super().setUp()
        app = FastAPI()
        app.include_router(predictions_router, prefix='/api/v1')
        app.dependency_overrides[__import__('app.core.config', fromlist=['get_settings']).get_settings] = \
            lambda: self.settings
        self.http = self.enterContext(TestClient(app))

    def test_only_open_day_is_served_old_or_future_returns_conflict(self):
        schedule_data = two_day_schedule(finals_day=DAY)
        next_day = (date.fromisoformat(DAY) + timedelta(days=1)).isoformat()
        now = datetime(2026, 12, 2, 20, 0, tzinfo=AT.tzinfo)
        self.now[0] = now
        with patch.object(daily_auto, 'load_schedule', return_value=schedule_data):
            current = self.http.get('/api/v1/predictions/today')
            old = self.http.get('/api/v1/predictions/today', params={'day': DAY})
            future = self.http.get('/api/v1/predictions/today', params={'day': '2026-12-03'})
        self.assertEqual(current.status_code, 200, current.text)
        self.assertEqual(current.json()['day'], next_day)
        self.assertEqual(current.json()['progress']['active_day'], next_day)
        self.assertEqual(current.headers['cache-control'], 'no-store')
        for response in (old, future):
            self.assertEqual(response.status_code, 409)
            self.assertIn('不是当前开放的预测日', response.json()['detail'])
            self.assertEqual(response.headers['cache-control'], 'no-store')
            self.assertEqual(response.headers['cache-control'], 'no-store')

    def test_waiting_day_has_null_day_and_explained_empty_state(self):
        now = datetime(2026, 12, 4, 0, 0, tzinfo=AT.tzinfo)
        self.now[0] = now
        with patch.object(daily_auto, 'load_schedule', return_value=schedule(2)):
            response = self.http.get('/api/v1/predictions/today')
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertIsNone(body['day'])
        self.assertEqual(body['games'], [])
        self.assertEqual(body['progress']['phase'], 'waiting')
        self.assertIn('尚未全部核实', body['message'])


if __name__ == '__main__':
    unittest.main()
