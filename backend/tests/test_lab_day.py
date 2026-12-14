"""P0-08: a day report counts expected, captured, missed and settled slots without inventing samples."""
import _isolation  # noqa: F401  先于任何 app 模块：测试库、日志目录与记忆开关（见 _isolation.py）
from datetime import datetime, timedelta, timezone
import unittest

from app.services.strategy_lab.day import compare, offsets_summary, report


AT = datetime(2026, 12, 2, 2, 0, tzinfo=timezone.utc)
DAY = '2026-12-01'
GAME = dict(game_id=7, home='BOS', away='LAL', date_et=DAY, start_utc='2026-12-02T02:00:00Z',
            schedule_status='2026-12-02T02:00:00Z', version='v1', active=1)


def plan(**overrides):
    targets = {str(m): '2026-12-02T00:20:00Z' for m in (1440, 360, 60, 15)}
    row = dict(game_id=7, date_et=DAY, home='BOS', away='LAL', start_utc='2026-12-02T02:00:00Z',
               start_precision='exact_schedule', targets_utc=targets)
    row.update(overrides)
    return dict(date_et=DAY, games=[row])


def slot(rev, offset, state='locked', reason=None, estimate=5.0, status='pass', market='spread'):
    data = None
    if state == 'locked':
        data = dict(state='locked', reason=None, prediction={
            market: dict(status=status, side='BOS', point=-4.5, estimate=estimate)})
    return dict(rev=rev, offset=offset, target='2026-12-02T01:00:00Z', state=state,
                reason=reason, recorded='2026-12-02T01:00:03Z', data=data)


def history(slots, games=None):
    versions = {}
    for entry in slots:
        games = games or {1: GAME}
        versions.setdefault(entry['rev'], dict(rev=entry['rev'], game=dict(games.get(entry['rev'], GAME)),
                                               active=1, source='v1'))
    return dict(versions=list(versions.values()), slots=list(slots))


class ReportTests(unittest.TestCase):
    def test_full_coverage_counts_every_expected_slot(self):
        captured = [slot(1, m) for m in (1440, 360, 60, 15)]
        view = report(DAY, plan(), history(captured))
        self.assertEqual(view['coverage']['expected'], 4)
        self.assertEqual(view['coverage']['locked'], 4)
        self.assertEqual(view['coverage']['missed'], 0)
        self.assertEqual(view['coverage']['games'], 1)
        self.assertEqual(view['games'][0]['counts']['expected'], 4)

    def test_missed_and_elapsed_are_separated_from_missing(self):
        slots = [slot(1, 1440), slot(1, 360), slot(1, 60, 'missing', 'odds:late_source'),
                 slot(1, 15, 'missed', 'window_elapsed')]
        view = report(DAY, plan(), history(slots))
        counts = view['coverage']
        self.assertEqual((counts['locked'], counts['missed'], counts['missing'], counts['elapsed']), (2, 1, 1, 1))
        self.assertEqual(offsets_summary(view)['15']['missed'], 1)

    def test_untimed_game_is_listed_without_invented_targets(self):
        row = plan()
        row['games'][0].update(targets_utc={}, start_utc=None, start_precision='date_only')
        view = report(DAY, row, history([]))
        self.assertEqual(view['coverage']['untimed_games'], 1)
        self.assertEqual(view['coverage']['expected'], 0)

    def test_older_revisions_are_extra_not_expected(self):
        slots = [slot(1, 60), slot(2, 60), slot(2, 15)]
        games = {1: dict(GAME, start_utc='2026-12-02T01:30:00Z', schedule_status='2026-12-02T01:30:00Z')}
        view = report(DAY, plan(), history(slots, games))
        counts = view['coverage']
        self.assertEqual(counts['expected'], 4)
        self.assertEqual(counts['extra'], 1)
        self.assertEqual(counts['locked'], 2)
        latest = [s for s in view['games'][0]['slots'] if s['offset'] == 60]
        self.assertEqual([s['rev'] for s in latest], [2, 1])

    def test_plan_must_match_the_reported_day(self):
        with self.assertRaises(ValueError):
            report('2026-12-02', plan(), history([]))
        with self.assertRaises(ValueError):
            report(DAY, {'games': 'x'}, history([]))


class CompareTests(unittest.TestCase):
    def test_offsets_trace_estimates_and_deltas(self):
        slots = [slot(1, 1440, estimate=4.0), slot(1, 60, estimate=6.0, status='lean')]
        rows = compare(history(slots), dict(rows=[dict(game_id=7, market='spread',
                                                       status_effective='settled', result='win', score=[104, 96])]))
        spread = next(r for r in rows if r['market'] == 'spread')
        self.assertEqual([e['offset'] for e in spread['entries']], [1440, 60])
        self.assertEqual([e['delta_vs_first'] for e in spread['entries']], [0.0, 2.0])
        self.assertEqual(spread['settled']['result'], 'win')

    def test_unsettled_locks_report_no_result(self):
        rows = compare(history([slot(1, 60)]), None)
        self.assertIsNone(rows[0]['settled'])
        self.assertEqual(rows[0]['entries'][0]['settle_state'], 'unsettled')
        self.assertEqual(rows[0]['entries'][0]['estimate'], 5.0)

    def test_each_offset_keeps_its_own_settlement(self):
        slots = [slot(1, 1440), slot(1, 15)]
        settled = dict(rows=[
            dict(game_id=7, market='spread', rev=1, offset=1440, status_effective='settled',
                 result='win', score=[104, 96]),
            dict(game_id=7, market='spread', rev=1, offset=15, status_effective='settled',
                 result='loss', score=[104, 96])])
        spread = next(r for r in compare(history(slots), settled) if r['market'] == 'spread')
        self.assertEqual([(e['offset'], e['settled']['result']) for e in spread['entries']],
                         [(1440, 'win'), (15, 'loss')])
        # The game-level view stays a convenience copy of the first entry, never a merged result.
        self.assertEqual(spread['settled']['result'], 'win')

    def test_void_and_unsettled_are_told_apart(self):
        slots = [slot(1, 1440), slot(1, 60)]
        void = dict(rows=[dict(game_id=7, market='spread', rev=1, offset=60,
                               status_effective='void', reason='postponed')])
        entries = next(r for r in compare(history(slots), void) if r['market'] == 'spread')['entries']
        self.assertEqual([(e['offset'], e['settle_state'], e['settled']) for e in entries],
                         [(1440, 'unsettled', None), (60, 'void', None)])
        view = report(DAY, plan(), history(slots), void)
        self.assertEqual((view['coverage']['void'], view['coverage']['awaiting_settlement'],
                          view['coverage']['settled']), (1, 1, 0))
        self.assertEqual(view['games'][0]['settlement'], dict(settled=0, void=1, awaiting=1))

    def test_settled_slots_are_counted_per_game(self):
        slots = [slot(1, 1440), slot(1, 60)]
        settled = dict(rows=[dict(game_id=7, market='spread', status_effective='settled',
                                  result='win', score=[104, 96])])
        view = report(DAY, plan(), history(slots), settled)
        self.assertEqual((view['coverage']['settled'], view['coverage']['awaiting_settlement']), (2, 0))
        self.assertEqual(view['games'][0]['settlement'], dict(settled=2, void=0, awaiting=0))

    def test_expected_window_without_any_slot_counts_as_unregistered(self):
        view = report(DAY, plan(), history([slot(1, 60), slot(1, 15)]))
        counts = view['games'][0]['counts']
        self.assertEqual((counts['expected'], counts['locked'], counts['unregistered']), (4, 2, 2))
        self.assertEqual(view['coverage']['unregistered'], 2)
        summary = offsets_summary(view)
        self.assertEqual(summary['1440']['unregistered'], 1)
        self.assertEqual(sum(row['expected'] for row in summary.values()), view['coverage']['expected'])

    def test_counts_reconcile_with_the_plan(self):
        slots = [slot(1, 1440), slot(1, 60, 'missing', 'odds:late_source'),
                 slot(1, 15, 'missed', 'window_elapsed')]
        counts = report(DAY, plan(), history(slots))['games'][0]['counts']
        accounted = (counts['locked'] + counts['missed'] + counts['missing'] + counts['pending']
                     + counts['superseded'] + counts['unregistered'])
        self.assertEqual(counts['expected'], accounted)

    def test_slots_outside_the_plan_do_not_inflate_coverage(self):
        hist = history([slot(1, 60)])
        hist['versions'].append(dict(rev=2, game=dict(GAME, game_id=9), active=1, source='v1'))
        hist['slots'].append(slot(2, 60))
        view = report(DAY, plan(), hist)
        self.assertEqual((view['coverage']['locked'], view['coverage']['unplanned']), (1, 1))

    def test_inactive_and_unexpected_offsets_never_fill_current_coverage(self):
        hist = history([slot(1, 60), slot(2, 99, status='lean')])
        hist['versions'][0]['active'] = 0
        result = report(DAY, plan(), hist)
        self.assertEqual((result['coverage']['locked'], result['coverage']['extra']), (0, 1))
        self.assertEqual((result['coverage']['unregistered'], result['coverage']['unplanned']), (4, 1))
        self.assertEqual(result['coverage']['awaiting_settlement'], 0)
        self.assertNotIn('99', offsets_summary(result))

    def test_final_pass_finishes_settlement_without_adding_a_direction(self):
        captured = history([slot(1, 60)])
        scores = dict(rows=[dict(game_id=7, market='spread', rev=1, offset=60,
                                 status_effective='no_decision', estimate_error=2)])
        counts = report(DAY, plan(), captured, scores)['coverage']
        self.assertEqual((counts['settled'], counts['scored'], counts['awaiting_settlement']), (1, 1, 0))


if __name__ == '__main__':
    unittest.main()
