"""黑盒：同场只留赛前完整回答，冻结包不依赖原始存档。"""
import _isolation  # noqa: F401
import json
import tempfile
import unittest
from pathlib import Path
from importlib.util import find_spec


class BatchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root / 'data'
        self.odds = '2026-11-03T18:00:00Z'
        self.start = '2026-11-03T18:01:00Z'
        self.end = '2026-11-03T18:02:00Z'
        self.tip = '2026-11-03T20:00:00Z'
        self.event = dict(id='a', sport_key='basketball_nba', home_team='H', away_team='A', commence_time=self.tip, bookmakers=[])
        self.card = dict(event_id='a', version='match_analysis_v1', home='H', away='A', commence_time=self.tip,
                         sources={'odds': self.odds}, total=None, spread=None, consensus_total=None, consensus_home_point=None)
        self.trace = dict(started_at=self.start, ended_at=self.end, reply_complete=True, outcome='done',
                          reply='PRIVATE_TEXT', analysis_cards={'a': self.card})
        self.snapshot = dict(fetched_at=self.odds, capture_completed_at=self.odds, raw_events=[self.event])
        self.put('odds/v/snapshot.json', self.snapshot)
        self.put('traces/1.json', self.trace)

    def put(self, name, obj):
        f = self.data / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_text(json.dumps(obj))

    def test_freeze_independent(self):
        self.assertIsNotNone(find_spec('app.services.strategy_lab.batch') if find_spec('app.services.strategy_lab') else None,
                             '缺少离线冻结入口')
        from app.services.strategy_lab.batch import freeze, replay
        self.put('traces/2.json', dict(self.trace, started_at=self.end, ended_at='2026-11-03T18:03:00Z'))
        self.put('traces/3.json', dict(self.trace, ended_at=self.tip))
        dest = self.root/'baseline.json'
        freeze(self.data, dest)
        result = replay(dest)
        self.assertEqual(len(result['rows']), 1)
        self.assertEqual(result['rows'][0]['as_of'], '2026-11-03T18:03:00Z')
        self.assertEqual({r['reason'] for r in result['audit']}, {'duplicate', 'not_pre_tip'})
        self.assertNotIn('PRIVATE_TEXT', dest.read_text())
        self.data.rename(self.root/'rotated')
        self.assertEqual(result, replay(dest))
        with self.assertRaises(FileExistsError):
            freeze(self.data, dest)

    def test_late_or_missing_snapshot(self):
        from app.services.strategy_lab.batch import collect
        for snapshot, reason in [(dict(self.snapshot, capture_completed_at=self.tip), 'late_capture'), (None, 'missing_snapshot')]:
            if snapshot:
                self.put('odds/v/snapshot.json', snapshot)
            else:
                (self.data/'odds/v/snapshot.json').unlink()
            pack = collect(self.data)
            self.assertEqual(pack['games'], [])
            self.assertEqual(pack['audit'][0]['reason'], reason)

    def test_conflicting_event_ids_do_not_double_score_one_game(self):
        from app.services.strategy_lab.batch import collect
        self.put('traces/2.json', dict(self.trace, analysis_cards={'b': dict(self.card, event_id='b')}))
        self.put('odds/v/snapshot.json', dict(self.snapshot, raw_events=[self.event, dict(self.event, id='b')]))
        pack = collect(self.data)
        self.assertEqual(pack['games'], [])
        self.assertEqual([r['reason'] for r in pack['audit']], ['ambiguous_game_identity'] * 2)

    def test_no_missing_completion_fabricated(self):
        from app.services.strategy_lab.batch import collect
        self.put('injuries/v/injuries.json', dict(fetched_at=self.odds, teams={'H':[], 'A':[]}))
        self.card['sources']['injuries'] = self.odds
        self.put('traces/1.json', self.trace)
        injury = collect(self.data)['games'][0]['sources']['injuries']
        self.assertIsNone(injury['capture_completed_at'])
        self.assertEqual(injury['basis'], 'seen_in_completed_pre_tip_card')

    def test_full_precision_and_history_identity(self):
        from app.services.strategy_lab.batch import collect
        market = dict(key='totals', last_update='2026-11-03T18:00:00.500Z', outcomes=[dict(name='Over', point=220, price=1.91)])
        self.event['bookmakers'] = [dict(key='x', markets=[market])]
        self.put('odds/v/snapshot.json', self.snapshot)
        self.assertEqual(collect(self.data)['audit'][0]['reason'], 'late_quote')
        market['last_update'] = self.odds
        self.card['consensus_total'] = 220
        self.put('traces/1.json', self.trace)
        self.put('odds/v/snapshot.json', self.snapshot)
        self.put('odds/u/snapshot.json', dict(fetched_at='2026-11-03T17:00:00Z', raw_events=[dict(self.event, away_team='X')]))
        self.assertEqual(collect(self.data)['audit'][0]['reason'], 'history_identity_mismatch')

    def test_conflicting_capture_and_consensus(self):
        from app.services.strategy_lab.batch import collect
        self.put('traces/1.json', dict(self.trace, sources={'odds':dict(fetched_at=self.odds, capture_completed_at=self.start)}))
        self.assertEqual(collect(self.data)['audit'][0]['reason'], 'capture_mismatch')
        self.card['consensus_total'] = 200
        self.put('traces/1.json', self.trace)
        self.assertEqual(collect(self.data)['audit'][0]['reason'], 'consensus_mismatch')

    def test_legacy_exclusive_second_and_archived_exact_cutoff(self):
        from app.services.strategy_lab.batch import collect
        self.snapshot.pop('capture_completed_at')
        self.event['bookmakers'] = [dict(key='x', markets=[dict(key='totals', last_update='2026-11-03T18:00:01Z', outcomes=[])])]
        self.put('odds/v/snapshot.json',self.snapshot)
        self.assertEqual([r['reason'] for r in collect(self.data)['audit']], ['late_quote'])
        self.event['bookmakers'] = []
        self.put('odds/v/snapshot.json',self.snapshot)
        exact = '2026-11-03T18:00:00.250Z'
        trace = dict(self.trace, started_at=self.odds, ended_at='2026-11-03T18:00:00.750Z', sources={'odds':dict(fetched_at=self.odds,capture_completed_at=exact)})
        self.put('traces/1.json',trace)
        pack = collect(self.data)
        self.assertEqual(len(pack['games']),1)
        self.assertEqual(pack['games'][0]['sources']['odds']['capture_completed_at'],exact)
        trace['sources']['odds']['capture_completed_at']='2026-11-03T18:00:01Z'
        trace['ended_at']=self.end
        self.put('traces/1.json',trace)
        self.assertEqual([r['reason'] for r in collect(self.data)['audit']], ['capture_mismatch'])

    def test_history_window_ignores_ancient_ambiguity_and_invalid_timestamp(self):
        from app.services.strategy_lab.batch import collect
        for i in range(60):
            self.put(f'odds/{i}/snapshot.json',dict(fetched_at=f'2026-11-03T16:{i:02d}:00Z',raw_events=[]))
        self.put('odds/dupe/snapshot.json',dict(fetched_at='2026-11-03T16:00:00Z',raw_events=[]))
        self.put('odds/corrupt/snapshot.json',dict(fetched_at='yesterday',raw_events=[]))
        self.put('traces/broken.json',dict(analysis_cards=['broken']))
        pack = collect(self.data)
        self.assertEqual(len(pack['games'][0]['history']),59)
        self.assertEqual({r['reason'] for r in pack['audit']}, {'invalid_metadata','invalid_cards'})

    def test_referenced_mid_answer_source_and_scoring_digest(self):
        from unittest.mock import patch
        from app.services.strategy_lab.batch import collect, freeze, replay
        t = '2026-11-03T18:01:01Z'
        self.card['sources']['injuries'] = t
        self.put('traces/1.json',self.trace)
        self.put('injuries/v/injuries.json',dict(fetched_at=t,teams={'H':[], 'A':[]}))
        self.assertEqual(len(collect(self.data)['games']),1)
        dest = self.root/'baseline.json'
        freeze(self.data,dest)
        with patch('app.services.strategy_lab.batch.summarize',return_value={'replayed': 99}):
            with self.assertRaisesRegex(ValueError, '汇总'):
                replay(dest)

    def test_result_arrival_cannot_change_frozen_batch(self):
        from app.services.strategy_lab.batch import freeze, replay
        f = self.root/'first.json'
        freeze(self.data, f)
        original = f.read_bytes()
        first = replay(f)
        self.put('season/v/season.json', dict(fetched_at='2026-11-04T09:00:00Z', provider='BALLDONTLIE',
            season=2026, games=[dict(id=1, date='2026-11-03', home='H', away='A', status='Final', home_score=110, away_score=90)]))
        self.assertIsNone(replay(f)['rows'][0]['label']['score'])
        self.assertEqual(original, f.read_bytes())
        second = self.root/'second.json'
        freeze(self.data, second)
        again = replay(second)
        self.assertEqual(first['rows'][0]['after'], again['rows'][0]['after'])
        self.assertEqual(again['rows'][0]['label']['score'], [110,90])
        self.assertNotEqual(again['labels_version'], first['labels_version'])
        obj = json.loads(second.read_bytes()); obj['batch']['labels']['a']['score'][0] += 1
        second.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):
            replay(second)
