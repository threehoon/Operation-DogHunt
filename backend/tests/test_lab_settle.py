"""P0-07: settlement never scores an unfinished game, never rewrites a prediction."""
import _isolation  # noqa: F401  先于任何 app 模块：测试库、日志目录与记忆开关（见 _isolation.py）
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from app.services.strategy_lab.settle import Settler, evaluate


AT = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc)
DAY = '2026-12-01'
GAME = dict(game_id=7, home='BOS', away='LAL', date_et=DAY, start_utc='2026-12-02T02:00:00Z',
            schedule_status='2026-12-02T02:00:00Z')


def card(spread_status='pass', total_status='pass', side='BOS', point=-4.5, total_side='Over', total_point=221.5):
    return {'version': 'v2', 'consensus_home_point': -4.5, 'consensus_total': 221.5,
            'spread': dict(status=spread_status, side=side, point=point, estimate=5.0),
            'total': dict(status=total_status, side=total_side, point=total_point, estimate=208.0)}


def history(slots):
    versions = {}
    for rev, offset, prediction in slots:
        versions.setdefault(rev, dict(rev=rev, game=dict(GAME), active=1))
    return dict(kind='isolated_simulation_not_prospective_results', versions=list(versions.values()),
                slots=[dict(rev=rev, offset=offset, target='2026-12-02T01:00:00Z', state='locked',
                            recorded='2026-12-02T01:00:05Z', reason=None,
                            data=dict(state='locked', reason=None, prediction=prediction))
                       for rev, offset, prediction in slots])


def score(status='final', value=(104, 96), revision=1):
    return {7: dict(status=status, score=list(value) if value else None, revision=revision,
                    observed_at='2026-12-02T05:00:00Z', note=None)}


class EvaluateTests(unittest.TestCase):
    def test_unfinished_game_scores_nothing(self):
        locked = history([(1, 60, card(spread_status='lean', total_status='lean'))])
        self.assertEqual(evaluate(locked, {}, AT.isoformat())['summary']['samples'], 0)
        pending = evaluate(locked, {}, AT.isoformat())['rows']
        self.assertEqual({r['status_effective'] for r in pending}, {'pending'})
        self.assertEqual({r['reason'] for r in pending}, {'no_final'})
        running = evaluate(locked, score('in_progress', None), AT.isoformat())['rows']
        self.assertEqual({r['status_effective'] for r in running}, {'pending'})
        self.assertEqual({r['reason'] for r in running}, {'not_finished'})

    def test_postponed_and_cancelled_stay_void_without_samples(self):
        locked = history([(1, 60, card(spread_status='lean'))])
        for status in ('postponed', 'cancelled'):
            view = evaluate(locked, score(status, None), AT.isoformat())
            self.assertEqual({r['status_effective'] for r in view['rows']}, {'void'})
            self.assertEqual({r['reason'] for r in view['rows']}, {status})
            self.assertEqual(view['summary']['samples'], 0)
            self.assertEqual({r['score'] for r in view['rows']}, {None})

    def test_final_score_settles_spread_and_total(self):
        locked = history([(1, 60, card(spread_status='lean', side='BOS', point=-4.5,
                                      total_status='lean', total_side='Over', total_point=221.5))])
        rows = {r['market']: r for r in evaluate(locked, score('final', (104, 96)), AT.isoformat())['rows']}
        self.assertEqual((rows['spread']['result'], rows['spread']['status_effective']), ('win', 'settled'))
        self.assertEqual(rows['spread']['estimate_error'], 3.0)
        self.assertEqual(rows['spread']['line_error'], 3.5)
        self.assertEqual((rows['total']['result'], rows['total']['estimate_error']), ('loss', 8.0))
        view = evaluate(locked, score('final', (104, 96)), AT.isoformat())
        self.assertEqual((view['summary']['wins'], view['summary']['losses'], view['summary']['samples']), (1, 1, 2))

    def test_push_and_opposite_sides(self):
        push = history([(1, 60, card(spread_status='lean', side='BOS', point=-8.0,
                                    total_status='lean', total_side='Over', total_point=200.0))])
        rows = evaluate(push, score('final', (104, 96)), AT.isoformat())['rows']
        self.assertEqual({r['result'] for r in rows}, {'push'})
        self.assertEqual(evaluate(push, score('final', (104, 96)), AT.isoformat())['summary']['samples'], 0)
        away = history([(1, 60, card(spread_status='lean', side='LAL', point=4.5,
                                    total_status='lean', total_side='Under', total_point=221.5))])
        rows = {r['market']: r['result'] for r in evaluate(away, score('final', (104, 96)), AT.isoformat())['rows']}
        self.assertEqual(rows, {'spread': 'loss', 'total': 'win'})

    def test_pass_cards_are_not_samples(self):
        locked = history([(1, 60, card())])
        view = evaluate(locked, score('final', (104, 96)), AT.isoformat())
        self.assertEqual({r['status_effective'] for r in view['rows']}, {'no_decision'})
        self.assertEqual(view['summary']['samples'], 0)
        self.assertEqual(view['summary']['estimate_n'], 2)

    def test_reject_future_score_observation(self):
        with self.assertRaisesRegex(ValueError, 'after settlement'):
            evaluate(history([(1, 60, card())]), score(), (AT - timedelta(seconds=1)).isoformat())

    def test_score_map_is_validated(self):
        locked = history([(1, 60, card(spread_status='lean'))])
        for bad in ({7: dict(status='final', score=[1])}, {7: dict(status='bogus')},
                    {7: dict(status='final', score=[1, 2], revision=0)}, {'x': dict(status='final', score=[1, 2])}):
            with self.assertRaises(ValueError):
                evaluate(locked, bad, AT.isoformat())


class SettlerTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.now = AT + timedelta(hours=3)
        self.settler = Settler(self.dir, lambda: self.now)

    def test_repeated_settlement_adds_no_sample(self):
        locked = history([(1, 60, card(spread_status='lean')), (2, 1440, card(spread_status='lean'))])
        first = self.settler.apply(locked, score('final', (104, 96)))
        self.assertEqual(first['written'], 4)
        self.assertEqual(first['summary']['samples'], 2)
        second = self.settler.apply(locked, score('final', (104, 96)))
        self.assertEqual(second['written'], 0)
        self.assertEqual(second['summary']['samples'], 2)
        stored = self.settler.read()
        self.assertEqual(len(stored['rows']), 4)
        self.assertEqual(stored['corrections'], 0)

    def test_correction_appends_revision_and_keeps_prediction(self):
        locked = history([(1, 60, card(spread_status='lean', side='BOS', point=-4.5, total_status='pass'))])
        before = json.dumps(locked, sort_keys=True)
        self.settler.apply(locked, score('final', (104, 96)))
        self.now += timedelta(hours=1)
        self.settler.apply(locked, score('final', (96, 99), revision=2))
        stored = self.settler.read()
        spread = [r for r in stored['rows'] if r['market'] == 'spread']
        self.assertEqual([r['revision'] for r in spread], [1, 2])
        self.assertEqual([r['active'] for r in spread], [0, 1])
        self.assertEqual([r['result'] for r in spread], ['win', 'loss'])
        self.assertEqual(stored['corrections'], 2)
        self.assertEqual({r['prediction_sha256'] for r in spread}, {spread[0]['prediction_sha256']})
        self.assertEqual(json.dumps(locked, sort_keys=True), before)
        with self.assertRaisesRegex(ValueError, 'advance'):
            self.settler.apply(locked, score('final', (104, 96), revision=1))

    def test_prediction_change_after_capture_is_rejected(self):
        locked = history([(1, 60, card(spread_status='lean'))])
        self.settler.apply(locked, score('final', (104, 96)))
        tampered = history([(1, 60, card(spread_status='lean', point=-5.0))])
        with self.assertRaises(ValueError):
            self.settler.apply(tampered, score('final', (104, 96)))

    def test_settler_only_writes_its_own_table(self):
        self.settler.apply(history([(1, 60, card())]), score('final', (104, 96)))
        with closing(sqlite3.connect(self.settler.db)) as db:
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertEqual(names, {'settlements'})

    def test_superseded_revision_is_not_scored(self):
        """An inactive schedule revision stays in history for audit but adds no sample."""
        hist = history([(1, 15, card('lean')), (2, 60, card('lean', point=-7.5))])
        for version in hist['versions']:
            version['active'] = 0 if version['rev'] == 1 else 1
        view = evaluate(hist, score(), '2026-12-02T06:00:00Z')
        self.assertEqual([(r['rev'], r['offset']) for r in view['rows']], [(2, 60), (2, 60)])
        self.assertEqual(view['summary']['samples'], 1)

    def test_requires_an_isolated_directory(self):
        with self.assertRaises(ValueError):
            Settler(Path('/tmp'), lambda: self.now)
        with self.assertRaises(ValueError):
            Settler(Path(__file__).parent, lambda: self.now)


if __name__ == '__main__':
    unittest.main()
