"""Synthetic point-in-time capture; never load the project's data directory."""
import _isolation  # noqa: F401
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec


AT = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)
DAY = '2026-12-01'
TIP = '2026-12-02T01:00:00Z'
GAME = dict(game_id=42, home='H', away='A', date_et=DAY, start_utc=TIP)


def stamp(seconds=0):
    return (AT + timedelta(seconds=seconds)).isoformat()


def sample():
    times = dict(fetched_at=stamp(-60), capture_completed_at=stamp(-59.1))
    markets = [dict(key=key, last_update=stamp(-75.25), outcomes=[
        dict(name=a, point=p, price=1.91), dict(name=b, point=q, price=1.95)])
        for key, a, b, p, q in [('spreads', 'H', 'A', -2.5, 2.5), ('totals', 'Over', 'Under', 220, 220)]]
    event = dict(id='odds-one', sport_key='basketball_nba', commence_time='2026-12-02T01:10:00Z',
                 home_team='H', away_team='A', bookmakers=[dict(key='fanduel', markets=markets)])
    games = [dict(id=42, date=DAY, home='H', away='A', status=TIP)]
    prev = [dict(id=i, date=f'2026-11-{i:02}', home='H', away='A', status='Final',
                 home_score=100 + i, away_score=90) for i in range(1, 10)]
    return dict(odds=dict(provider='The Odds API', sport='basketball_nba', region='us',
                          markets=['spreads', 'totals'], raw_events=[event], **times),
                schedule=dict(provider='BALLDONTLIE', dates=[DAY], games=games, **times),
                season=dict(provider='BALLDONTLIE', season=2026, season_type='regular', games=prev, **times),
                injuries=dict(provider='DunkAPI', teams={'H': [dict(player='Player H', status='Out')], 'A': []}, **times),
                team_stats=dict(provider='DunkAPI', season=2027, season_type='regular', teams={
                    t: dict(games=9, pts=102, pace=99, off_rating=109, def_rating=111) for t in ('A', 'H')}, **times))


class CaptureTests(unittest.TestCase):
    def capture(self, records, at=AT, game=GAME):
        self.assertIsNotNone(find_spec('app.services.strategy_lab.capture'), 'missing isolated capture adapter')
        from app.services.strategy_lab.capture import build_capture
        return build_capture(game, at, records)

    def test_new_protocol_rejects_mismatched_tip(self):
        from app.services.strategy_lab.capture import build_capture
        data = sample()
        data['odds']['raw_events'][0]['commence_time'] = stamp(7200)
        self.assertEqual(build_capture(GAME, AT, data, per_market=True)['reason'], 'odds:odds_start_mismatch')

    def test_keeps_prices_input_versions_and_full_v2_pass(self):
        records = sample()
        original = deepcopy(records)
        result = self.capture(records)
        self.assertEqual(result['state'], 'locked', result['reason'])
        self.assertIsNone(result['reason'])
        evidence = result['evidence']
        self.assertEqual(evidence['odds_start_utc'], '2026-12-02T01:10:00Z')
        self.assertEqual(evidence['schedule_start_utc'], TIP)
        spread = evidence['quotes']['fanduel']['spreads']
        self.assertEqual([(r['point'], r['price']) for r in spread['outcomes']], [(-2.5, 1.91), (2.5, 1.95)])
        self.assertEqual(spread['age_seconds'], 75.25)
        for k in records:
            src = evidence['sources'][k]
            self.assertEqual(src['capture_completed_at'], stamp(-59.1))
            self.assertEqual(len(src['sha256']), 64)
        self.assertEqual(evidence['inputs']['injuries']['teams']['H'][0]['player'], 'Player H')
        self.assertEqual(evidence['inputs']['team_stats']['teams']['A']['pace'], 99)
        self.assertEqual(evidence['history']['status'], 'unavailable')
        card = result['prediction']
        self.assertEqual((card['event_id'], card['book'], card['version']), ('odds-one', 'fanduel', 'match_analysis_v2'))
        self.assertEqual(card['spread']['status'], 'pass')
        self.assertTrue(card['spread']['confidence_reason'])
        self.assertIsNotNone(card['total']['estimate'])
        self.assertEqual(records, original)

    def test_scheduling_clock_and_arrival_are_separate(self):
        for offset, captured, accepted in [(0, -300, True), (-299, -300, True), (0, 0, True),
                                            (0, -300.000001, False), (-299, -298.999999, False),
                                            (0.000001, 0, False)]:
            with self.subTest(offset=offset, captured=captured):
                data = sample()
                for rec in data.values():
                    rec.update(fetched_at=stamp(-400), capture_completed_at=stamp(captured))
                for market in data['odds']['raw_events'][0]['bookmakers'][0]['markets']:
                    market['last_update'] = stamp(-401)
                result = self.capture(data, AT+timedelta(seconds=offset))
                self.assertEqual(result['state'] == 'locked', accepted, result['reason'])
        self.assertEqual(self.capture(sample(), AT.replace(tzinfo=None))['reason'], 'invalid_clock')
        self.assertEqual(self.capture(sample(), AT+timedelta(hours=1))['reason'], 'schedule_tip_reached')
        data = sample()
        data['odds']['raw_events'][0]['commence_time'] = stamp()
        self.assertEqual(self.capture(data)['reason'], 'odds:odds_tip_reached')

    def test_reject_missing_or_ambiguous_event_and_alternate_book(self):
        for kind in ('reversed', 'other_day', 'duplicate_pair', 'duplicate_id', 'other_book', 'duplicate_book',
                     'rescheduled', 'different_bdl_id', 'wrong_provider', 'american_prices'):
            with self.subTest(kind=kind):
                data = sample()
                events = data['odds']['raw_events']
                e = events[0]
                if kind == 'reversed': e.update(home_team='A', away_team='H')
                if kind == 'other_day': e['commence_time'] = '2026-12-02T05:30:00Z'
                if kind == 'duplicate_pair': events.append(dict(e, id='another'))
                if kind == 'duplicate_id': events.append(dict(e, home_team='different'))
                if kind == 'other_book': e['bookmakers'][0]['key'] = 'another'
                if kind == 'duplicate_book': e['bookmakers'] *= 2
                if kind == 'rescheduled': data['schedule']['games'][0]['status'] = e['commence_time']
                if kind == 'different_bdl_id': data['schedule']['games'][0]['id'] = 200
                if kind == 'wrong_provider': data['odds']['provider'] = 'another'
                if kind == 'american_prices': data['odds']['odds_format'] = 'american'
                result = self.capture(data)
                self.assertEqual((result['state'], result['prediction']), ('missing', None))
                self.assertIn('injuries', result['evidence']['inputs'])

    def test_unusable_market_keeps_other_market_and_inputs(self):
        for kind in ('one_sided', 'invalid_price', 'wrong_line', 'future_quote', 'before_clock_but_after_capture',
                     'stale', 'missing_time', 'duplicate_market', 'absent_market'):
            with self.subTest(kind=kind):
                data = sample()
                b = data['odds']['raw_events'][0]['bookmakers'][0]
                m = b['markets'][1]
                if kind == 'one_sided': m['outcomes'].pop()
                if kind == 'invalid_price': m['outcomes'][0]['price'] = None
                if kind == 'wrong_line': m['outcomes'][0]['point'] += 1
                if kind == 'future_quote': m['last_update'] = stamp(0.000001)
                if kind == 'before_clock_but_after_capture': m['last_update'] = stamp(-59.099999)
                if kind == 'stale': m['last_update'] = stamp(-900.000001)
                if kind == 'missing_time': del m['last_update']
                if kind == 'duplicate_market': b['markets'].append(deepcopy(m))
                if kind == 'absent_market': b['markets'].pop()
                r = self.capture(data)
                self.assertEqual((r['state'], r['prediction']), ('missing', None))
                self.assertEqual(r['evidence']['quotes']['fanduel']['spreads']['outcomes'][1]['price'], 1.95)
                self.assertIn('team_stats', r['evidence']['inputs'])

    def test_only_current_usable_other_books_enter_consensus(self):
        data = sample()
        books = data['odds']['raw_events'][0]['bookmakers']
        other = deepcopy(books[0]); other['key'] = 'other'
        for outcome in other['markets'][1]['outcomes']: outcome['point'] = 240
        books.append(other)
        self.assertEqual(self.capture(data)['prediction']['consensus_total'], 230)
        other['markets'][1]['last_update'] = stamp(-59.099999)
        r = self.capture(data)
        self.assertEqual(r['prediction']['consensus_total'], 220)
        self.assertEqual(r['evidence']['quotes']['other']['totals']['reason'], 'future_quote')
        self.assertEqual(r['prediction']['total']['book'], 'fanduel')

    def test_legacy_and_late_sources_do_not_enter_v2(self):
        for key in ('injuries', 'team_stats', 'season'):
            for kind in ('unproven', 'late', 'naive', 'reversed', 'missing', 'malformed', 'wrong_provider'):
                with self.subTest(key=key, kind=kind):
                    data = sample()
                    if kind == 'unproven': del data[key]['capture_completed_at']
                    if kind == 'late': data[key]['capture_completed_at'] = stamp(0.000001)
                    if kind == 'naive': data[key]['capture_completed_at'] = '2026-12-01T12:00:00'
                    if kind == 'reversed': data[key]['capture_completed_at'] = stamp(-61)
                    if kind == 'missing': del data[key]
                    if kind == 'malformed': data[key]['games' if key == 'season' else 'teams'] = 0
                    if kind == 'wrong_provider': data[key]['provider'] = 'other'
                    r = self.capture(data)
                    self.assertEqual(r['state'], 'locked', r['reason'])
                    self.assertTrue(r['evidence']['sources'][key]['reason'])
                    self.assertNotIn(key, r['evidence']['inputs'])
                    self.assertIsNone(r['prediction']['sources'][key])
        data = sample(); del data['schedule']['capture_completed_at']
        self.assertEqual(self.capture(data)['evidence']['sources']['schedule']['basis'], 'post_fetch_second_upper_bound')
        data['schedule']['fetched_at'] = stamp()
        self.assertEqual(self.capture(data)['reason'], 'schedule:late_source')
        data = sample(); del data['odds']['capture_completed_at']
        self.assertEqual(self.capture(data)['reason'], 'odds:unproven_completion')

    def test_scores_at_or_after_game_date_and_rescheduled_target_never_enter_model(self):
        data = sample()
        baseline = self.capture(data)['prediction']
        self.assertIsNotNone(baseline['spread']['estimate'])
        rows = [dict(data['schedule']['games'][0], home_score=999, away_score=998),
                dict(id=700, date=DAY, home='H', away='A', status='Final', home_score=888, away_score=1),
                dict(id=701, date='2026-12-03', home='H', away='A', status='Final', home_score=666, away_score=1),
                dict(id=42, date='2026-11-11', home='H', away='A', status='Final', home_score=777, away_score=1)]
        data['season']['games'] += rows
        data['schedule']['games'][0].update(home_score=999, away_score=998)
        r = self.capture(data)
        self.assertEqual(r['prediction'], baseline)
        self.assertTrue(all(g['id'] != 42 and g['date'] < DAY for g in r['evidence']['inputs']['season']['games']))
        self.assertNotIn('home_score', r['evidence']['inputs']['schedule']['games'][0])
        self.assertEqual(r['evidence']['sources']['season']['excluded_score_rows'], 4)
        self.assertEqual(r['evidence']['sources']['schedule']['excluded_score_rows'], 1)

    def test_unknown_snapshots_and_partial_markets_identify_the_gap(self):
        data = sample(); data['odds']['raw_events'][0]['bookmakers'][0]['markets'].pop()
        r = self.capture(data)
        self.assertEqual(r['evidence']['quotes']['fanduel']['totals']['reason'], 'absent_market')
        del data['odds']; r = self.capture(data)
        self.assertEqual(r['reason'], 'odds:missing_source')
        self.assertIn('team_stats', r['evidence']['inputs'])

    def test_nested_future_and_malformed_metadata_are_explicitly_omitted(self):
        for k, change in [('injuries', lambda d: d['teams']['H'][0].update(listed_since=stamp(1))),
                          ('injuries', lambda d: d['teams']['H'][0].update(listed_after=stamp(-100), listed_since=stamp(-101))),
                          ('season', lambda d: d.update(through='2026-12-03')),
                          ('team_stats', lambda d: d['teams']['H'].update(pace=-99))]:
            with self.subTest(source=k, change=change):
                data = sample(); change(data[k]); r = self.capture(data)
                self.assertTrue(r['evidence']['sources'][k]['reason'])
                self.assertNotIn(k, r['evidence']['inputs'])

    def test_excess_precision_cannot_be_truncated_into_a_valid_capture(self):
        data = sample()
        data['odds']['capture_completed_at'] = '2026-12-02T00:00:00.0000001Z'
        self.assertEqual(self.capture(data)['state'], 'missing')

    def test_conflicting_simultaneous_score_versions_do_not_depend_on_set_order(self):
        data = sample()
        row = dict(data['season']['games'][0], home_score=888)
        data['schedule']['dates'].append(row['date'])
        data['schedule']['games'].append(row)
        self.assertEqual(self.capture(data)['reason'], 'conflicting_score_versions')

    def test_no_lean_when_movement_cannot_be_checked(self):
        from test_strategy_v2 import history  # existing deterministic 8-team synthetic season
        data = sample()
        names = {'0': 'H', '5': 'A'}
        data['season']['games'] = [dict(g, home=names.get(g['home'], g['home']), away=names.get(g['away'], g['away']),
                                        id=i, status='Final') for i, g in enumerate(history(), 100)]
        data['schedule']['dates'] = [(AT.date()-timedelta(days=i)).isoformat() for i in range(1, 8)]
        data['injuries']['teams']['H'] = []
        for team in data['team_stats']['teams'].values(): team.update(efg_pct=55, opp_efg_pct=53)
        markets = data['odds']['raw_events'][0]['bookmakers'][0]['markets']
        for row in markets[1]['outcomes']: row['point'] = 180.5
        r = self.capture(data)
        self.assertEqual((r['state'], r['reason'], r['prediction']), ('missing', 'history_required_to_verify_lean', None))

        from app.services.strategy_lab.capture import build_capture
        from app.services.forecast import protocol
        updated = build_capture(GAME, AT, data, per_market=True)
        self.assertEqual(updated['state'], 'locked')
        self.assertEqual(updated['prediction']['spread']['status'], 'pass')
        self.assertEqual(updated['prediction']['total']['status'], 'insufficient')
        self.assertEqual(list(updated['evidence']['history']['withheld']), ['total'])
        game = protocol.plan(DAY, data['schedule'])['games'][0]
        daily = protocol.capture(game, 60, AT, data)
        self.assertEqual(daily['payload']['analysis']['odds-one']['total']['status'], 'insufficient')
        earlier = deepcopy(data['odds'])
        earlier.update(fetched_at=stamp(-70), capture_completed_at=stamp(-69))
        data['odds_history'] = [earlier, data['odds'], dict(earlier, capture_completed_at=stamp(1))]
        restored = protocol.capture(game, 60, AT, data)
        self.assertEqual(len(restored['evidence']['history']['boards']), 1)
        self.assertEqual(restored['payload']['analysis']['odds-one']['total']['status'], 'lean')

    def test_no_files_network_or_injected_history_and_deterministic_result(self):
        import builtins
        import socket
        from pathlib import Path
        from unittest.mock import patch
        data = sample(); expected = self.capture(data)
        data['history'] = [{'fetched_at': stamp(1), 'totals': [20, 900]}]
        with patch.object(Path, 'open', side_effect=AssertionError), patch.object(builtins, 'open', side_effect=AssertionError), \
             patch.object(socket, 'socket', side_effect=AssertionError):
            self.assertEqual(self.capture(data), expected)
        moves = [f for f in expected['prediction']['factors'] if f['key'] == 'movement']
        self.assertTrue(moves and all(f['diff'] is None for f in moves))
