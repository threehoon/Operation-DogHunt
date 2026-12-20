"""离线回放边界。仅使用临时目录中的虚构快照。"""
import _isolation  # noqa: F401

import json
import unittest
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.services.strategy_lab import pregame_check, window_review as review
from forecast_day import AT, DAY, observe, finals
from test_lab_capture import stamp


class WindowReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(review, 'PROJECT_ROOT', self.root))
        self.enterContext(patch.object(review, 'datetime')).now.return_value = AT + timedelta(days=1)
        self.day = date.fromisoformat(DAY)
        data, _ = observe(60, count=1)
        self.schedule = data['schedule']
        self.odds = data['odds']
        self.save('schedule/1/schedule.json', self.schedule)
        self.save('odds/2/snapshot.json', self.odds)
        self.save('season/2/season.json', dict(finals(1), season=2026, season_type='regular'))

    def save(self, path, value):
        dest = self.root / 'data' / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(value))

    def report(self, **options):
        return review.report(self.day, self.day, details=True, **options)

    def test_pregame_check_never_counts_early_boards_or_expired_quotes_as_primary(self):
        records = dict(schedule=self.schedule, odds=self.odds)
        now = AT-timedelta(seconds=30)
        result = pregame_check.check(DAY, records, now)
        self.assertEqual(result['windows'], {'primary': 1})
        self.assertEqual((result['primary_verified'], result['both_markets'], result['both_official']), (1, 1, 0))
        self.assertEqual(result['player_bands'], {'unavailable': 1})
        self.odds.update(fetched_at=stamp(-330), capture_completed_at=stamp(-329))
        markets = self.odds['raw_events'][0]['bookmakers'][0]['markets']
        for row in markets:
            row['last_update'] = stamp(-340)
        early = pregame_check.check(DAY, records, AT-timedelta(seconds=310))
        self.assertEqual((early['both_markets'], early['primary_verified']), (1, 0))
        outside = pregame_check.check(DAY, records, now)
        self.assertEqual((outside['both_markets'], outside['primary_verified']), (1, 0))
        markets[0]['last_update'] = stamp(-1000)
        self.assertEqual(pregame_check.check(DAY, records, now)['both_markets'], 0)
        self.assertEqual(pregame_check.check(DAY, records, AT+timedelta(hours=1))['windows'], {'started': 1})

    def test_pregame_check_rejects_future_season_and_no_schedule(self):
        records = dict(schedule=self.schedule, odds=self.odds,
                       season=dict(finals(1), season=2026, season_type='regular'))
        with patch.object(pregame_check.prediction, 'recent_comparison') as comparison:
            result = pregame_check.check(DAY, records, AT)
            comparison.assert_not_called()
            self.assertEqual(result['player_bands'], {'unavailable': 1})
        records['schedule'] = None
        with self.assertRaises(ValueError):
            pregame_check.check(DAY, records, AT)

    def test_early_and_primary_cutoffs_and_paired_scores(self):
        early, _ = observe(60, count=1)
        board = early['odds']
        board.update(fetched_at=stamp(-361), capture_completed_at=stamp(-360))
        for market in board['raw_events'][0]['bookmakers'][0]['markets']:
            market['last_update'] = stamp(-385)
        self.save('odds/1/snapshot.json', board)
        report = self.report()
        self.assertEqual(report['paired_early_primary'], 1)
        self.assertEqual(report['same_games']['primary']['spread']['quoted'], 1)
        self.assertLess(review.parse_time(report['details']['early'][0]['as_of']), AT-timedelta(seconds=300))
        row, = report['details']['primary']
        self.assertEqual(review.parse_time(row['as_of']), AT)
        self.assertEqual(row['markets']['spread']['actual'], 4)
        self.assertEqual(row['markets']['total']['actual'], 216)

    def test_unproven_or_late_schedule_never_supplies_primary(self):
        del self.odds['capture_completed_at']
        self.save('odds/2/snapshot.json', self.odds)
        self.assertEqual(self.report()['windows']['latest']['games'], 0)
        legacy = self.report(legacy=True)['windows']
        self.assertEqual(legacy['primary']['games'], 0)
        self.assertEqual(legacy['latest']['both_markets'], 1)
        self.odds['capture_completed_at'] = stamp(-59)
        self.save('odds/2/snapshot.json', self.odds)
        self.schedule['capture_completed_at'] = stamp(1)
        self.save('schedule/1/schedule.json', self.schedule)
        self.assertEqual(self.report()['windows']['primary']['games'], 0)

    def test_started_or_ambiguous_game_excluded_even_in_legacy(self):
        self.schedule['games'][0]['status'] = 'In Progress'
        self.save('schedule/1/schedule.json', self.schedule)
        self.assertEqual(self.report(legacy=True)['windows']['latest']['games'], 0)
        self.odds['raw_events'].append(dict(self.odds['raw_events'][0], id='another'))
        self.save('odds/2/snapshot.json', self.odds)
        self.assertEqual(self.report()['ambiguous'], 1)

    def test_chat_is_grouped_by_version_and_real_evidence_and_kept_separate(self):
        event, = self.odds['raw_events']
        key = event['id']
        card = dict(event_id=key, version='match_analysis_v2', home=event['home_team'], away=event['away_team'],
                    commence_time=event['commence_time'], sources=dict(odds=stamp(-60), spread_quote=stamp(-75),
                    total_quote=stamp(-75)), spread=dict(point=-2.5, book='fanduel', estimate=5, status='pass'),
                    total=dict(point=220, book='fanduel', estimate=216, status='pass'))
        trace = dict(outcome='done', reply_complete=True, prompt_locked=True, prompt_versions=['chat_output_v23'],
                     started_at=stamp(-40), ended_at=stamp(-10), reply='最终让分：观望\n最终大小分：观望',
                     selection=dict(event_id=key, bookmaker_key='fanduel'), analysis_cards={key: card},
                     outlook=dict(event_id=key, evidence=dict(rows=[['近五场球员样本（美东）', '覆盖 3/5 场', '未核实']]),
                                  spread=dict(comparison='current', book='fanduel', estimate=6),
                                  total=dict(comparison='current', book='fanduel', estimate=210)))
        self.save('traces/1.json', trace)
        self.save('traces/2.json', dict(trace, ended_at=stamp(3601)))
        groups = self.report()['chat']
        self.assertEqual([(r['market'], r['estimates']['mae']) for r in groups], [('spread', 2), ('total', 6)])
        self.assertTrue(all(r['player_sample'] and r['formal'] == {'pass': 1} for r in groups))
        self.assertTrue(all(r['formal_decisions'] == 0 for r in groups))
        self.assertTrue(all(r['window'] == 'primary' and r['player_band'] == 'legacy_present' for r in groups))
        self.assertEqual(groups[0]['paired']['赛季']['mae'], 1)
        full = dict(covered=5, selected=3, comparable=2)
        self.save('traces/1.json', dict(trace, player_coverage=dict(home=full, away=full)))
        self.assertEqual(self.report()['chat'][0]['player_band'], 'both_comparable')
        self.save('traces/1.json', dict(trace, player_coverage=dict(home=full, away=dict(full, covered=3))))
        self.assertEqual(self.report()['chat'][0]['player_band'], 'partial')

    def test_metrics_keep_pushes_for_mae_and_pair_only_common_games(self):
        rows = [dict(day=DAY, actual=actual, line=10, estimates=est)
                for actual, est in [(10, {'a': 7, 'b': 9}), (12, {'a': 10, 'b': 11}), (11, {'a': 13})]]
        paired = review._paired(rows, 'a', 'b')
        self.assertEqual(paired['a']['games'], 2)
        self.assertEqual(paired['a']['mae'], 2.5)
        self.assertEqual(paired['a']['decisions'], 0)
        self.assertEqual(paired['b']['hits'], 1)
        self.assertEqual(review.metrics(rows, 'a')['decisions'], 1)
        picks = [dict(actual=actual, line=10, side=side, status='lean' if side else 'pass')
                 for actual, side in [(8, 'away'), (10, 'home'), (12, 'under'), (11, None)]]
        self.assertEqual(review._formal(picks), dict(formal={'lean': 3, 'pass': 1}, formal_decisions=2, formal_hits=1))

    def test_trim_each_team_separately_and_exclude_whole_overtime_game(self):
        log = [dict(scored=100, allowed=n, overtime=n == 110) for n in (50, 110, *([100]*8))]
        values = review._recent_totals(dict(home=dict(games_log=log), away=dict(games_log=log)))
        self.assertEqual(values, {'去两端': 200, '去加时场': 194.4})
        self.assertFalse(review._recent_totals(dict(home=dict(games_log=log))))
