import _isolation  # noqa: F401

from copy import deepcopy
from datetime import timedelta
import unittest

from app.services.forecast import protocol
from app.services.strategy_lab import capture, sampling
from test_lab_capture import AT, DAY, GAME, TIP, sample, stamp


def daily_inputs(offset=60):
    records = sample()
    records['odds']['raw_events'][0]['commence_time'] = TIP
    shift = timedelta(minutes=60-offset)
    def moved(raw):
        return sampling.stamp(capture.moment(raw) + shift)
    for source in records.values():
        for key in ('fetched_at', 'capture_completed_at'):
            source[key] = moved(source[key])
    for market in records['odds']['raw_events'][0]['bookmakers'][0]['markets']:
        market['last_update'] = moved(market['last_update'])
    return records, AT + shift


class ProtocolTests(unittest.TestCase):
    def test_daily_and_preview_use_only_matching_official_evidence(self):
        from app.integrations.nba_report import CODES
        from app.services.forecast import pregame
        from forecast_day import observe

        records, at = observe(60, count=1)
        game = protocol.plan(DAY, records['schedule'])['games'][0]
        home, away = game['home'], game['away']
        report = dict(status='matched', matchup=f'{CODES[away]}@{CODES[home]}', game_date=DAY,
                      published_at=stamp(-500), fetched_at=stamp(-60),
                      teams={home: dict(submitted=True, players=[dict(player='Official', status='Questionable')]),
                             away: dict(submitted=False, players=[])})
        records['injuries'] = dict(sample()['injuries'], teams={
            home: [dict(player='Backup', status='Out')], away: [dict(player='Other', status='Out')]})
        records['official_reports'] = {'day-9700': report}
        daily = protocol.capture(game, 60, at, records)
        info = daily['evidence']
        self.assertEqual(info['sources']['injuries']['submitted'], {'home': True, 'away': False})
        self.assertEqual(info['sources']['injuries_backup']['provider'], 'DunkAPI')
        self.assertNotIn(away, info['inputs']['injuries']['teams'])
        preview, _ = pregame._inputs(game, at, records)
        for snapshot in (daily['payload'], preview):
            card = snapshot['analysis']['day-9700']
            self.assertEqual(card['sources']['injuries'], stamp(-500))
            self.assertIn('Official', str(card['factors']))
            self.assertNotIn('Backup', str(card['factors']))
            self.assertIn('injuries', card['checks'])
        malformed = deepcopy(report['teams'])
        malformed[home]['players'][0]['player'] = 123
        for change in (dict(fetched_at=stamp(1)), dict(matchup='X@Y'), dict(game_date='2026-11-30'),
                       dict(teams=malformed)):
            records['official_reports']['day-9700'] = dict(report, **change)
            fallback = protocol.capture(game, 60, at, records)
            self.assertTrue(fallback['evidence']['inputs']['injuries']['fallback_only'])
            self.assertNotIn('Official', str(fallback['payload']))
        report['teams'][away] = dict(submitted=True, players=[dict(player='Other', status='Out')])
        records['official_reports']['day-9700'] = report
        complete = protocol.capture(game, 60, at, records)['evidence']
        self.assertNotIn('injuries_backup', complete['sources'])
        self.assertIsNone(complete['inputs']['injuries']['backup'])

    def test_full_board_shared_windows(self):
        from forecast_day import manifest, observe, schedule
        daily = manifest()['games']
        research = sampling.plan(DAY, schedule(), None)['games']
        counts = [0, 0]
        for offset in (1440, 360, 240, 60, 15):
            inputs, at = observe(offset)
            for game, old in zip(daily, research, strict=True):
                self.assertEqual(game['game_id'], old['game_id'])
                if offset in protocol.OFFSETS:
                    result = protocol.capture(game, offset, at, inputs)
                    self.assertEqual(result['state'], 'locked', result['reason'])
                    counts[0] += 1
                if offset in sampling.OFFSETS:
                    baseline = capture.build_capture(old, at, inputs)
                    self.assertEqual(baseline['state'], 'locked', baseline['reason'])
                    counts[1] += 1
                    if offset in protocol.OFFSETS:
                        self.assertEqual(result['evidence']['sources'], baseline['evidence']['sources'])
        self.assertEqual(counts, [33, 44])

    def test_separate_manifests(self):
        schedule = sample()['schedule']
        schedule['games'] = [dict(id=i, date=DAY, home=f'H{i}', away=f'A{i}', status=TIP) for i in range(1, 12)]
        old = sampling.plan(DAY, schedule, None)
        daily = protocol.plan(DAY, schedule)
        for slate, offsets, count in ((old, {1440, 360, 60, 15}, 44), (daily, {240, 60, 15}, 33)):
            pairs = {(g['game_id'], int(k)) for g in slate['games'] for k in g['targets_utc']}
            self.assertEqual(len(pairs), count)
            self.assertEqual({m for _, m in pairs}, offsets)
        self.assertEqual(daily['primary_minutes'], 60)
        self.assertEqual(sampling.plan(DAY, schedule, None), old)
        with self.assertRaises(ValueError):
            protocol.plan(DAY, dict(schedule, dates=[DAY], unverified=True))

    def test_shared_observation_independent_capture(self):
        records, at = daily_inputs()
        game = protocol.plan(DAY, records['schedule'])['games'][0]
        original = deepcopy(records)
        lab = capture.build_capture(GAME, at, records)
        daily = protocol.capture(game, 60, at, records)
        self.assertEqual((lab['state'], daily['state']), ('locked', 'locked'), daily['reason'])
        self.assertEqual(daily['payload']['analysis']['odds-one'], lab['prediction'])
        for field in ('sources', 'quotes', 'target_utc', 'book'):
            self.assertEqual(daily['evidence'][field], lab['evidence'][field])
        self.assertEqual(records, original)
        self.assertNotIn('protocol', lab['evidence'])
        self.assertEqual(protocol.capture(game, 360, at, records)['state'], 'missing')

    def test_replay_each_original_and_daily_window(self):
        for offset in (1440, 360, 240, 60, 15):
            records, at = daily_inputs(offset)
            game = protocol.plan(DAY, records['schedule'])['games'][0]
            for extra in (0, 1):
                locked = at + timedelta(microseconds=extra)
                old = capture.build_capture(GAME, locked, records)
                new = protocol.capture(game, offset, locked, records)
                self.assertEqual(old['state'] == 'locked', offset in sampling.OFFSETS and not extra, old['reason'])
                self.assertEqual(new['state'] == 'locked', offset in protocol.OFFSETS and not extra, new['reason'])

    def test_official_and_research_verdict_on_each_final_revision(self):
        from decimal import Decimal
        from app.models.forecast import Result
        from app.services.forecast import scoring
        from app.services.strategy_lab.report import verdict

        for rev, score in enumerate(((105, 102), (101, 102)), 1):
            final = Result(home_score=score[0], away_score=score[1], revision=rev)
            for market, home, away, lines in [('spread', 'home', 'away', (-3, 0, 1.5)),
                                              ('total', 'over', 'under', (207, 202.5, 209))]:
                for side in (home, away):
                    for line in lines:
                        point = Decimal(str(-line if side == 'away' else line))
                        stored = scoring._verdict(scoring._margin(market, side, point, final))
                        compared = verdict(market, 'Home', 'Away', side.title(), point, score)
                        self.assertEqual(stored, compared)

    def test_schedule_with_postponement_manifest(self):
        schedule = daily_inputs()[0]['schedule']
        before = protocol.plan(DAY, schedule)
        self.assertEqual(before, protocol.plan(DAY, dict(schedule, postponements=[])))
        postponed = dict(schedule['games'][0], date=DAY, id=100012, postponed=True)
        updated = protocol.plan(DAY, dict(schedule, postponements=[postponed]))
        self.assertEqual(updated['games'][-1]['targets_utc'], {})
        with self.assertRaises(ValueError):
            protocol.plan(DAY, dict(schedule, postponements=[dict(postponed, postponed=False)]))

    def test_directed_ten_minute_difference_keeps_earlier_cutoff(self):
        records, at = daily_inputs()
        game = protocol.plan(DAY, records['schedule'])['games'][0]
        for delta in (-10, 9, 10, 11):
            event = records['odds']['raw_events'][0]
            event['commence_time'] = sampling.stamp(capture.moment(TIP) + timedelta(minutes=delta))
            result = protocol.capture(game, 60, at, records)
            self.assertEqual(result['state'], 'locked' if delta == 10 else 'missing')
            self.assertEqual(result['evidence']['target_utc'], game['targets_utc']['60'])
        records['odds']['raw_events'].append(dict(event, id='duplicate', commence_time=TIP))
        self.assertEqual(protocol.capture(game, 60, at, records)['reason'], 'odds:ambiguous_event')

    def test_no_alternate_book_shifted_tip_or_late_source(self):
        records, at = daily_inputs(240)
        game = protocol.plan(DAY, records['schedule'])['games'][0]
        for fault in ('book', 'tip', 'late'):
            snaps = deepcopy(records)
            event = snaps['odds']['raw_events'][0]
            if fault == 'book':
                event['bookmakers'][0]['key'] = 'alternative'
            elif fault == 'tip':
                event['commence_time'] = stamp(3610)
            else:
                snaps['odds']['capture_completed_at'] = sampling.stamp(at + timedelta(seconds=1))
            result = protocol.capture(game, 240, at, snaps)
            self.assertIsNone(result['payload'])
            self.assertTrue(result['reason'].startswith('odds:'))
