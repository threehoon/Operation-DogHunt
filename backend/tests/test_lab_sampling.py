"""Offline black-box CLI: explicit, isolated local snapshots, no live services."""
import _isolation  # noqa: F401
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


DAY = '2026-07-11'
TIP = '2026-07-12T04:15:00+02:00'  # 22:15 on the requested ET date
BACKEND = Path(__file__).resolve().parents[1]


def game(i, away, home, status=TIP):
    return dict(id=i, date=DAY, away=away, home=home, status=status)


def event(i, away, home, start=TIP, markets=()):
    return dict(id=i, sport_key='basketball_nba', away_team=away, home_team=home,
                commence_time=start, bookmakers=[dict(key='fanduel', markets=list(markets))])


def market(key, names):
    return dict(key=key, outcomes=[dict(name=n, point=p, price=1.92) for n, p in
                                   zip(names, (-2, 2) if key == 'spreads' else (220, 220))])


class SamplingCLI(unittest.TestCase):
    schedule: dict
    board: dict

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.schedule = dict(provider='BALLDONTLIE', dates=[DAY], fetched_at='2026-07-08T00:00:00Z',
                             games=[game(1, 'A', 'H'), game(2, 'B', 'I'), game(3, 'C', 'J', 'TBD')])
        self.board = dict(provider='The Odds API', sport='basketball_nba', region='us', markets=['spreads', 'totals'],
                          fetched_at='2026-07-09T20:00:00Z', raw_events=[event('one', 'A', 'H', markets=[
                              market('spreads', ['H', 'A']), market('totals', ['Under', 'Over'])])])

    def invoke(self, day=DAY, with_board=True):
        args = []
        for flag, data in [('schedule', self.schedule), ('odds', self.board)]:
            if flag == 'odds' and not with_board:
                continue
            path = self.root / f'{flag}.json'
            path.write_text(json.dumps(data), encoding='utf-8')
            args += [f'--{flag}', str(path)]
        return subprocess.run([sys.executable, '-B', '-m', 'app.services.strategy_lab.sampling', '--date', day, *args],
                              cwd=BACKEND, capture_output=True, text=True, timeout=10)

    def plan(self, **kw):
        proc = self.invoke(**kw)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_schedule_denominator_includes_unopened_and_untimed(self):
        plan = self.plan()
        self.assertEqual(plan['coverage']['schedule_games'], 3)
        rows = {r['game_id']: r for r in plan['games']}
        self.assertEqual(set(rows), {1, 2, 3})
        self.assertEqual(rows[1]['board']['markets_present'], ['spreads', 'totals'])
        self.assertEqual(rows[2]['board']['state'], 'not_on_snapshot')
        self.assertIsNone(rows[3]['start_utc'])
        self.assertEqual(rows[3]['targets_utc'], {})
        self.assertEqual(rows[1]['targets_utc']['60'], '2026-07-12T01:15:00Z')

    def test_mismatched_lines_are_not_a_two_sided_market(self):
        self.board['raw_events'][0]['bookmakers'][0]['markets'][1]['outcomes'][1]['point'] += 1
        info = self.plan()['games'][0]['board']
        self.assertEqual(info['markets_present'], ['spreads'])
        self.assertEqual(info['state'], 'partial_or_no_fanduel')

    def test_cross_offset_batching_counts_instants_not_days(self):
        self.schedule['games'][2]['status'] = '2026-07-12T03:00:00Z'  # third T-60 equals first T-15
        result = self.plan()
        budget = result['odds_budget']
        per = budget['by_offset_minutes']
        self.assertEqual(set(per), {'1440', '360', '60', '15'})
        for unit in per.values():
            self.assertEqual(unit['board_calls_known_targets'], 2)
            self.assertEqual(unit['separate_calls_if_times_known'], 3)
            self.assertEqual(unit['board_credits_known_targets'], 4)
        total = budget['all_offsets']
        self.assertEqual(total['board_calls_known_targets'], 7)
        self.assertEqual(total['board_credits_known_targets'], 14)
        self.assertEqual(total['separate_calls_if_times_known'], 12)
        self.assertEqual(total['separate_credits_if_times_known'], 24)
        self.assertEqual(total['illustrative_board_usd_known_targets'], 0.021)
        self.assertIsNone(budget['account_cost_usd'])
        self.assertFalse(result['protocol']['enabled'])
        self.assertEqual(result['protocol']['primary_minutes_proposed'], 60)

    def test_undated_or_filtered_source_cannot_prove_whole_day(self):
        base = self.schedule.copy()
        for metadata in [{'dates': []}, {'dates': None}, {'team_ids': [1]}, {'partial': True}]:
            with self.subTest(metadata=metadata):
                self.schedule = dict(base, **metadata)
                if self.schedule.get('dates') is None:
                    self.schedule.pop('dates')
                result = self.plan()
                self.assertEqual(result['coverage']['status'], 'unknown')
                self.assertIsNone(result['coverage']['schedule_games'])
                self.assertEqual(result['coverage']['listed_games'], 3)
                self.assertFalse(result['odds_budget']['whole_day_budget_known'])

    def test_board_only_game_does_not_become_scheduled(self):
        self.board['raw_events'].append(event('new', 'X', 'Y'))
        result = self.plan()
        self.assertEqual(result['coverage']['board_only_matchups_not_added'], [['X', 'Y']])
        self.assertIsNone(result['coverage']['schedule_games'])
        self.assertEqual(len(result['games']), 3)

    def test_no_board_is_unknown_not_unopened(self):
        result = self.plan(with_board=False)
        self.assertTrue(all(r['board']['state'] == 'unknown_no_board' for r in result['games']))
        self.assertFalse(result['odds_budget']['whole_day_budget_known'])
        all_four = result['odds_budget']['all_offsets']
        self.assertEqual(all_four['board_calls_known_targets'], 4)
        self.assertEqual(all_four['separate_calls_if_times_known'], 12)
        self.assertEqual(all_four['untimed_game_targets'], 4)

    def test_keep_schedule_time_even_if_board_disagrees(self):
        self.board['raw_events'][0]['commence_time'] = '2026-07-12T02:25:00Z'
        row = self.plan()['games'][0]
        self.assertEqual(row['start_utc'], '2026-07-12T02:15:00Z')
        self.assertEqual(row['board']['start_difference_minutes'], 10)

    def test_board_cannot_supply_an_unverified_start_or_alternate_book(self):
        self.schedule['games'][0]['status'] = '2026-07-11T19:30:00'  # no zone
        self.board['raw_events'][0]['bookmakers'][0]['key'] = 'other'
        row = self.plan()['games'][0]
        self.assertEqual(row['board']['markets_present'], [])
        self.assertIsNone(row['start_utc'])
        self.assertEqual(row['targets_utc'], {})

    def test_wrong_et_day_reverse_fixture_and_partial_market_do_not_match(self):
        self.board['raw_events'] += [event('j', 'J', 'C'), event('i', 'B', 'I', '2026-07-12T04:15:00Z')]
        self.board['raw_events'][0]['bookmakers'][0]['markets'][0]['outcomes'].pop()
        g1, g2, g3 = self.plan()['games']
        self.assertEqual(g1['board']['markets_present'], ['totals'])
        self.assertEqual(g2['board']['state'], 'not_on_snapshot')
        self.assertEqual(g3['board']['state'], 'not_on_snapshot')

    def test_ambiguous_event_ids_not_arbitrarily_picked(self):
        self.board['raw_events'].append(event('second', 'A', 'H'))
        self.assertEqual(self.plan()['games'][0]['board']['state'], 'ambiguous_match')

    def test_post_tip_board_is_not_a_pregame_quote(self):
        self.board['capture_completed_at'] = '2026-07-12T02:15:00.000001Z'
        row = self.plan()['games'][0]
        self.assertEqual(row['board']['state'], 'not_pregame_snapshot')
        self.assertEqual(row['board']['markets_present'], [])

    def test_dst_fallback_two_locally_identical_times_are_distinct(self):
        day = '2026-11-01'
        self.schedule['dates'] = [day]
        self.schedule['games'] = [dict(g, date=day, status=f'2026-11-01T01:30:00{offset}') for g, offset in
                                  zip(self.schedule['games'], ['-04:00', '-05:00'])]
        result = self.plan(day=day, with_board=False)
        self.assertEqual([r['targets_utc']['60'] for r in result['games']],
                         ['2026-11-01T04:30:00Z', '2026-11-01T05:30:00Z'])
        self.assertEqual(result['odds_budget']['by_offset_minutes']['60']['board_calls_known_targets'], 2)

    def test_covered_empty_day_vs_date_outside_manifest(self):
        self.schedule['games'] = []
        self.assertEqual(self.plan(with_board=False)['coverage']['schedule_games'], 0)
        self.assertIsNone(self.plan(day='2026-07-12', with_board=False)['coverage']['schedule_games'])

    def test_board_id_cannot_identify_two_different_games(self):
        self.board['raw_events'].append(event('one', 'B', 'I'))
        self.assertNotEqual(self.invoke().returncode, 0)

    def test_schedule_revision_received_after_deadline_is_not_proof_for_that_slot(self):
        self.schedule['capture_completed_at'] = '2026-07-12T00:15:00Z'
        result = self.plan()
        self.assertEqual(result['games'][0]['schedule_not_proven_by_offsets_minutes'], [1440, 360])
        self.assertEqual(result['coverage']['schedule_games'], 3)

    def test_do_not_treat_board_like_full_us_two_market_snapshot_when_scope_differs(self):
        self.board['region'] = 'uk'
        self.assertNotEqual(self.invoke().returncode, 0)

    def test_coverage_rejects_inconsistent_date_manifest(self):
        self.schedule['games'].append(dict(game(4, 'D', 'K'), date='2026-07-13'))
        result = self.plan()
        self.assertIsNone(result['coverage']['schedule_games'])

    def test_reject_board_as_denominator_and_duplicate_schedule_id(self):
        self.schedule['games'].append(self.schedule['games'][0])
        self.assertNotEqual(self.invoke().returncode, 0)
        self.schedule = self.board
        self.assertNotEqual(self.invoke().returncode, 0)
