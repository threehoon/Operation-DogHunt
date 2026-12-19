"""Single open prediction day: ordered close, verified evidence, and missed-day rules."""
import _isolation  # noqa: F401
import unittest
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.models.forecast_daily_progress import DailyProgress
from app.services.forecast import daily_progress
from app.services.forecast.daily_progress import reconcile
from app.services.strategy_lab.sampling import stamp
from app.db.session import session_scope
from test_memory_store import temp_database

DAY = date(2026, 12, 1)
NOW = datetime(2026, 12, 2, 4, 45, tzinfo=UTC)
TEAMS = ('Boston Celtics', 'New York Knicks', 'Chicago Bulls', 'Miami Heat')


def schedule(*, days=(DAY,), statuses=None, completion=None, mutate=None):
    statuses = statuses or {}
    rows = []
    game_id = 9700
    for day in days:
        for index in range(2):
            status = statuses.get(day, '7:00 PM ET')
            row = {'id': game_id, 'date': day.isoformat(),
                   'home': TEAMS[index * 2], 'away': TEAMS[index * 2 + 1], 'status': status}
            if status.casefold().startswith('final'):
                row.update(home_score=110 + index, away_score=104 + index)
            rows.append(row)
            game_id += 1
    last = max(days)
    captured = completion or datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=UTC) + timedelta(hours=4, minutes=30)
    data = {
        'provider': 'BALLDONTLIE',
        'dates': [d.isoformat() for d in days],
        'games': rows,
        'postponements': [],
        'fetched_at': stamp(captured - timedelta(seconds=1)),
        'capture_completed_at': stamp(captured),
    }
    if mutate:
        mutate(data)
    return data


class ProgressCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())

    def step(self, schedule_data, now=NOW):
        with session_scope() as session:
            result = reconcile(session, schedule_data, now)
        with session_scope() as session:
            saved = daily_progress.read(session, now)
        self.assertEqual({k: v for k, v in saved.items() if k != 'checked_at'},
                         {k: v for k, v in result.items() if k != 'checked_at'})
        return result

    def test_opens_today_once_then_keeps_it_when_scored_until_completion_is_put_back(self):
        hot = self.step(schedule())
        self.assertEqual((hot['phase'], hot['active_day'], hot['closed_through']), ('active', '2026-12-01', None))
        self.assertEqual((hot['total_games'], hot['finished_games'], hot['remaining_games']), (2, 0, 2))
        played = self.step(schedule(statuses={DAY: 'Final'}, completion=NOW + timedelta(hours=1)))
        self.assertEqual((played['phase'], played['active_day'], played['finished_games']), ('active', '2026-12-01', 2))
        unverified = self.step(schedule(statuses={DAY: 'Final'}, completion=NOW + timedelta(hours=1)))
        self.assertEqual((unverified['phase'], unverified['active_day'], unverified['waiting_reason']),
                         ('active', '2026-12-01', 'results_unverified'))

    def test_closing_moves_to_a_future_day_and_ignores_played_earlier_dates(self):
        friday = date(2026, 12, 4)
        days = (DAY, date(2026, 12, 2), date(2026, 12, 3), friday)

        def mutate(data):
            for row in data['games']:
                if row['date'] != friday.isoformat():
                    row['status'] = 'Canceled'
                    row.pop('home_score', None)
                    row.pop('away_score', None)
        result = self.step(schedule(days=days, mutate=mutate), NOW + timedelta(days=3))
        self.assertEqual((result['phase'], result['active_day']), ('active', friday.isoformat()))
        self.assertGreaterEqual(result['closed_through'], DAY.isoformat())

    def test_missed_days_are_closed_in_order_without_skipping_unverified_dates(self):
        days = (DAY, date(2026, 12, 2), date(2026, 12, 3))
        data = schedule(days=days, statuses={DAY: 'Final', date(2026, 12, 2): 'Final'},
                        completion=datetime.combine(date(2026, 12, 2), datetime.min.time(), tzinfo=UTC) + timedelta(hours=5))
        result = self.step(data, datetime(2026, 12, 4, 20, 0, tzinfo=UTC))
        self.assertEqual((result['phase'], result['active_day'], result['closed_through']),
                         ('waiting', None, date(2026, 12, 2).isoformat()))
        self.assertEqual(result['waiting_reason'], 'past_day_unverified')
        self.assertEqual(result['last_closed']['day'], date(2026, 12, 2).isoformat())

    def test_partial_or_invalid_terminal_states_do_not_close_a_day(self):
        cases = {
            'one_score_missing': schedule(statuses={DAY: 'Final'}, mutate=lambda d: d['games'][0].pop('home_score')),
            'tie': schedule(statuses={DAY: 'Final'}, mutate=lambda d: d['games'][0].update(home_score=100, away_score=100)),
            'not_terminal': schedule(statuses={DAY: 'Final'}, mutate=lambda d: d['games'][0].update(status='Final?')),
            'zero_total': schedule(statuses={DAY: 'Final'}, mutate=lambda d: d['games'][0].update(home_score=0, away_score=0)),
        }
        for name, data in cases.items():
            with self.subTest(name=name):
                result = self.step(data)
                self.assertEqual((result['phase'], result['active_day']), ('active', DAY.isoformat()))
                self.assertEqual(result['finished_games'], 1)

    def test_missing_known_fixture_blocks_close_until_explicit_postponement(self):
        tomorrow = DAY + timedelta(days=1)
        later = NOW + timedelta(hours=10)
        self.assertEqual(self.step(schedule())['remaining_games'], 2)
        partial = schedule(days=(DAY, tomorrow), statuses={DAY: 'Final'},
                           completion=later - timedelta(minutes=2))
        missing = partial['games'].pop(1)
        result = self.step(partial, later)
        self.assertEqual((result['active_day'], result['total_games'], result['remaining_games']),
                         (str(DAY), 2, 1))
        partial['postponements'] = [dict(missing, postponed=True)]
        partial['capture_completed_at'] = stamp(later - timedelta(minutes=1))
        result = self.step(partial, later)
        self.assertEqual((result['active_day'], result['last_closed']['terminal_games']), (str(tomorrow), 2))

    def test_legacy_fixture_count_survives_missing_snapshot(self):
        self.step(schedule())
        with session_scope() as session:
            row = session.get(DailyProgress, 1)
            row.detail = {'state': row.detail['state']}
        self.step(None)
        partial = schedule(statuses={DAY: 'Final'}, mutate=lambda data: data['games'].pop())
        result = self.step(partial)
        self.assertEqual((result['active_day'], result['total_games'], result['remaining_games']),
                         (str(DAY), 2, 1))

    def test_canceled_games_are_terminal_but_do_not_open_a_day_without_playable_games(self):
        def mutate(data):
            data['games'][0]['status'] = 'Canceled'
            data['games'][0].pop('home_score', None)
            data['games'][0].pop('away_score', None)
            data['games'][1]['status'] = 'Canceled'
            data['games'][1].pop('home_score', None)
            data['games'][1].pop('away_score', None)
        result = self.step(schedule(statuses={DAY: 'Final'}, mutate=mutate))
        self.assertEqual((result['phase'], result['active_day']), ('waiting', None))
        self.assertEqual(result['waiting_reason'], 'next_day_unknown')

    def test_canceled_plus_final_closes_normally(self):
        def mutate(data):
            data['games'][0]['status'] = 'Canceled'
            data['games'][0].pop('home_score', None)
            data['games'][0].pop('away_score', None)
        result = self.step(schedule(statuses={DAY: 'Final'}, mutate=mutate))
        self.assertEqual((result['phase'], result['active_day'], result['active_day']), ('waiting', None, None))
        self.assertEqual(result['waiting_reason'], 'next_day_unknown')

    def test_schedule_missing_or_corrupt_waits_and_never_opens_or_jumps(self):
        for bad in (None, {}, {'dates': [DAY.isoformat()], 'games': [object()]}):
            with self.subTest(bad=bad):
                with session_scope() as session:
                    progress = session.get(DailyProgress, 1)
                    if progress is not None:
                        session.delete(progress)
                        session.flush()
                result = self.step(bad)
                self.assertEqual((result['phase'], result['active_day']), ('waiting', None))
                self.assertIn(result['waiting_reason'], ('schedule_missing', 'schedule_invalid'))
                self.assertIsNone(result['total_games'])

    def test_restart_persists_the_same_pointer_and_does_not_backfill(self):
        first = self.step(schedule())
        with session_scope() as session:
            row = session.get(DailyProgress, 1)
            self.assertEqual((row.active_day, row.closed_through), (DAY, None))
        again = self.step(schedule())
        self.assertEqual((again['phase'], again['active_day']), (first['phase'], first['active_day']))
        with session_scope() as session:
            self.assertEqual(len(list(session.scalars(select(DailyProgress)))), 1)

    def test_invalid_schedule_does_not_erase_existing_active_day(self):
        opened = self.step(schedule())
        result = self.step({'provider': 'BALLDONTLIE', 'dates': ['not-a-date'], 'games': []})
        self.assertEqual((opened['active_day'], result['phase'], result['active_day']),
                         (DAY.isoformat(), 'active', DAY.isoformat()))
        self.assertEqual(result['waiting_reason'], 'schedule_invalid')


if __name__ == '__main__':
    unittest.main()
