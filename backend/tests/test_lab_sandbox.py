import _isolation  # noqa: F401
from datetime import datetime, timezone, timedelta
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class SandboxTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(); self.addCleanup(tmp.cleanup); self.dir=Path(tmp.name)
        self.tip=datetime(2026,12,3,1,tzinfo=timezone.utc); self.now=self.tip-timedelta(days=2)
        self.game=dict(game_id=1,home='Home',away='Away',date_et='2026-12-02',start_utc=self.tip.isoformat())
        self.version='schedule-fixture-1'

    def test_restart_missed_and_repeat(self):
        self.assertIsNotNone(find_spec('app.services.strategy_lab.sandbox'))
        from app.services.strategy_lab.sandbox import Sandbox
        lab=Sandbox(self.dir,lambda:self.now);lab.register(self.game,self.version,self.now)
        self.now=self.tip-timedelta(minutes=62)
        def no_quote(_game,_at): return {}
        lab.tick(no_quote); first=lab.history();self.assertEqual([x['state'] for x in first['slots']],['missed','missed','missing','pending'])
        lab=Sandbox(self.dir,lambda:self.now);lab.tick(lambda *_:self.fail('retried a completed slot'))
        self.assertEqual(lab.history(),first)
        self.now=self.tip+timedelta(seconds=1); lab.tick(no_quote)
        self.assertEqual(lab.history()['slots'][-1]['state'],'missed')
        self.now=self.tip-timedelta(minutes=16)
        with self.assertRaisesRegex(ValueError,'clock'):
            lab.tick(no_quote)

    def test_reschedule_never_transfers_old_lock(self):
        from app.services.strategy_lab.sandbox import Sandbox
        lab=Sandbox(self.dir,lambda:self.now);lab.register(self.game,self.version,self.now)
        self.now+=timedelta(minutes=3); moved=dict(self.game,start_utc=(self.tip+timedelta(days=1)).isoformat(),date_et='2026-12-03')
        lab.register(moved,'schedule-fixture-2',self.now);lab.register(moved,'schedule-fixture-2',self.now)
        report=lab.history();self.assertEqual(len(report['versions']),2)
        self.assertEqual([s['state'] for s in report['slots']],['superseded']*4+['pending']*4)
        with self.assertRaises(ValueError):lab.register(self.game,self.version,self.now-timedelta(hours=1))

    def test_timeout_is_terminal_and_timeout_not_a_lock(self):
        from app.services.strategy_lab.sandbox import Sandbox
        lab=Sandbox(self.dir,lambda:self.now);lab.register(self.game,self.version,self.now)
        self.now=self.tip-timedelta(minutes=61)
        def slow(*args):
            self.now+=timedelta(minutes=2); return {}
        lab.tick(slow)
        slot=lab.history()['slots'][2];self.assertEqual(slot['state'],'missed');self.assertIsNone(slot['data'])

    def test_unchanged_new_schedule_advances_observation_not_slots(self):
        from app.services.strategy_lab.sandbox import Sandbox
        lab=Sandbox(self.dir,lambda:self.now);lab.register(self.game,self.version,self.now)
        self.now+=timedelta(hours=2);lab.register(self.game,'unchanged',self.now)
        with self.assertRaisesRegex(ValueError,'obsolete'):
            lab.register(dict(self.game,start_utc=None),'late delivery',self.now-timedelta(hours=1))
        self.assertEqual(len(lab.history()['slots']),4)

    def test_invalid_odds_remain_missing_and_locked_record_survives_reopen(self):
        from app.services.strategy_lab.sandbox import Sandbox
        from test_lab_capture import AT, GAME, sample
        self.now=AT-timedelta(days=2);lab=Sandbox(self.dir,lambda:self.now)
        lab.register(GAME,'schedule-1',self.now)
        self.now=AT-timedelta(hours=5)
        lab.tick(lambda *_:{'odds':['bad']})
        self.assertEqual(lab.history()['slots'][1]['reason'],'odds:invalid_source')
        self.now=AT;lab.tick(lambda *_:sample())
        saved=lab.history()['slots'][2];self.assertEqual(saved['state'],'locked');self.assertEqual(saved['data']['prediction']['total']['status'],'pass')
        self.now+=timedelta(days=1);Sandbox(self.dir,lambda:self.now).tick(lambda *_:self.fail('must not backfill'))
        self.assertEqual(lab.history()['slots'][2],saved)

    def start_lab(self):
        from app.services.strategy_lab.sandbox import Sandbox
        from test_lab_capture import AT, GAME
        self.now = AT - timedelta(days=2)
        lab = Sandbox(self.dir, lambda: self.now)
        lab.register(GAME, 'v1', self.now)
        return lab

    def test_equal_instants_do_not_relock(self):
        from test_lab_capture import AT, GAME, sample
        lab = self.start_lab()
        self.now = AT
        lab.tick(lambda *_: sample())
        tip = str(GAME['start_utc']).replace('Z', '+00:00')
        lab.register(dict(GAME, start_utc=tip, schedule_status=tip), 'v2', self.now)
        self.assertEqual(len(lab.history()['versions']), 1)
        lab.tick(lambda *_: self.fail('duplicate'))

    def test_reader_failure_does_not_starve_other_games(self):
        from test_lab_capture import AT, GAME
        lab = self.start_lab()
        lab.register(dict(GAME, game_id=43, home='X'), 'v1', self.now)
        self.now = AT
        seen = []
        def reader(game, now):
            seen.append(game['game_id'])
            if game['game_id'] == 42:
                raise FileNotFoundError()
            return {}
        lab.tick(reader)
        lab.tick(reader)
        self.assertEqual(seen, [42, 43])
        self.assertEqual(lab.history()['slots'][2]['reason'], 'source_error')

    def test_failed_read_preserves_end_clock(self):
        from test_lab_capture import AT
        from app.services.strategy_lab.sandbox import Sandbox
        lab = self.start_lab()
        self.now = AT
        def read(*_):
            self.now += timedelta(hours=2)
            raise OSError()
        lab.tick(read)
        self.assertEqual(lab.history()['slots'][2]['state'], 'missed')
        self.now = AT
        with self.assertRaisesRegex(ValueError, 'clock'):
            Sandbox(self.dir, lambda: self.now).tick(lambda *_: {})

    def test_earlier_odds_tip_crossed_before_recording(self):
        from test_lab_capture import AT, sample, stamp
        lab = self.start_lab()
        self.now = AT - timedelta(seconds=30)
        def read(*_):
            rec = sample()
            rec['odds']['raw_events'][0]['commence_time'] = stamp(-10)
            ticks = iter([self.now, AT])
            lab.clock = lambda: next(ticks, AT)
            return rec
        lab.tick(read)
        self.assertEqual(lab.history()['slots'][2]['state'], 'missed')

    def test_old_board_cannot_support_a_changed_tip(self):
        from test_lab_capture import AT, GAME, sample, stamp
        from app.services.strategy_lab.sandbox import Sandbox
        self.now = AT - timedelta(days=2)
        lab = Sandbox(self.dir, lambda: self.now)
        lab.register(dict(GAME, start_utc=stamp(900)), 'a', self.now)
        self.now = AT - timedelta(seconds=30)
        lab.register(GAME, 'b', self.now)
        rec = sample()
        rec['odds']['raw_events'][0]['commence_time'] = stamp(900)
        rec['schedule'].update(fetched_at=stamp(-30), capture_completed_at=stamp(-30))
        lab.tick(lambda *_: rec)
        slot = next(s for s in lab.history()['slots'] if s['rev']==2 and s['offset']==60)
        self.assertEqual(slot['state'], 'missing')
        self.assertIsNone(slot['data']['prediction'])

    def test_late_reschedule_rejects_board_already_locked_by_old_version(self):
        from test_lab_capture import AT, GAME, sample, stamp
        from app.services.strategy_lab.sandbox import Sandbox
        def board(start, commence, quote_at, done_at):
            rec = sample()
            rec['schedule']['games'][0]['status'] = start
            rec['odds']['raw_events'][0]['commence_time'] = commence
            for market in rec['odds']['raw_events'][0]['bookmakers'][0]['markets']:
                market['last_update'] = quote_at
            for name in ('odds', 'schedule'):
                rec[name].update(fetched_at=stamp(-35), capture_completed_at=done_at)
            return rec
        def lab(name):
            self.now = AT - timedelta(days=2)
            sandbox = Sandbox(self.dir / name, lambda: self.now)
            sandbox.register(dict(GAME, start_utc=stamp(900)), 'a', self.now)
            return sandbox
        # Old board says 00:25 for the 00:15 fixture: 10 minutes off the old start, so the commence check alone misses it.
        old = board(stamp(900), stamp(1500), stamp(-30), stamp(-30))
        same = board(stamp(3600), stamp(1500), stamp(-30), stamp(-30))
        fresh = board(stamp(3600), stamp(4200), stamp(-30), stamp(-30))
        self.assertEqual(same['odds'], old['odds'])
        for name, line, expected in [('reused', same, 'missing'), ('fresh', fresh, 'locked')]:
            sandbox = lab(name)
            self.now = AT - timedelta(seconds=30)
            sandbox.tick(lambda *_: old)
            self.assertEqual([s['state'] for s in sandbox.history()['slots']], ['missed', 'missed', 'missed', 'locked'])
            sandbox.register(GAME, 'b', self.now)
            sandbox.tick(lambda *_: line)
            slot = next(s for s in sandbox.history()['slots'] if s['rev'] == 2 and s['offset'] == 60)
            self.assertEqual(slot['state'], expected, name)
            self.assertEqual(slot['reason'], 'board_reused_after_reschedule' if expected == 'missing' else None, name)
            self.assertEqual(slot['data']['prediction'] is None, expected == 'missing', name)

    def test_updated_board_must_have_updated_prices_after_reschedule(self):
        from test_lab_capture import AT, GAME, sample, stamp
        from app.services.strategy_lab.sandbox import Sandbox
        for quote_age, expected in [(75, 'missing'), (45, 'locked')]:
            self.now = AT - timedelta(days=2)
            lab = Sandbox(self.dir / str(quote_age), lambda: self.now)
            lab.register(dict(GAME, start_utc=stamp(900)), 'a', self.now)
            self.now = AT - timedelta(seconds=60)
            lab.register(GAME, 'b', self.now)
            self.now = AT
            rec = sample()
            for market in rec['odds']['raw_events'][0]['bookmakers'][0]['markets']:
                market['last_update'] = stamp(-quote_age)
            rec['odds'].update(fetched_at=stamp(-20), capture_completed_at=stamp(-19))
            lab.tick(lambda *_: rec)
            slot = next(s for s in lab.history()['slots'] if s['rev']==2 and s['offset']==60)
            self.assertEqual(slot['state'], expected)

    def test_rescheduling_preserves_elapsed_misses(self):
        from test_lab_capture import AT, GAME, stamp
        lab = self.start_lab()
        self.now = AT + timedelta(hours=3)
        lab.register(dict(GAME, start_utc=stamp(90000), date_et='2026-12-02'), 'b', self.now)
        self.assertEqual([s['state'] for s in lab.history()['slots']], ['missed']*4 + ['pending']*3)

    def test_fall_back_uses_elapsed_time(self):
        from app.services.strategy_lab.sandbox import Sandbox
        from app.services.strategy_lab.sampling import ET
        self.now = datetime(2026, 10, 30, tzinfo=timezone.utc)
        lab = Sandbox(self.dir, lambda: self.now)
        lab.register(dict(self.game, date_et='2026-11-01', start_utc='2026-11-01T07:00:00Z'), 'a', self.now)
        self.now = datetime(2026, 11, 1, 1, tzinfo=ET, fold=1)
        lab.tick(lambda *_: {})
        self.assertEqual(lab.history()['slots'][2]['state'], 'missing')

    def test_eastern_midnight_decides_the_schedule_date(self):
        """Cross-day guard: an ET day is what buckets a late game, not the UTC date."""
        from app.services.strategy_lab.sandbox import Sandbox
        lab = Sandbox(self.dir, lambda: self.now)
        late = dict(self.game, date_et='2026-12-02', start_utc='2026-12-03T04:30:00Z')  # 23:30 ET on 12-02
        lab.register(late, 'schedule-et-day', self.now)
        slots = lab.history()['slots']
        self.assertEqual([s['target'] for s in slots], ['2026-12-02T04:30:00.000000+00:00',
                                                       '2026-12-02T22:30:00.000000+00:00',
                                                       '2026-12-03T03:30:00.000000+00:00',
                                                       '2026-12-03T04:15:00.000000+00:00'])
        self.assertEqual({s['state'] for s in slots}, {'pending'})
        # 00:30 ET on 12-03 belongs to the next ET day even though 12-02 is its UTC date.
        with self.assertRaisesRegex(ValueError, 'invalid game time'):
            lab.register(dict(self.game, date_et='2026-12-02', start_utc='2026-12-03T05:30:00Z'), 'schedule-et-next-day', self.now)
        # The same instant must not be relabelled into another ET day either.
        with self.assertRaisesRegex(ValueError, 'invalid game time'):
            lab.register(dict(late, date_et='2026-12-03'), 'schedule-et-wrong-day', self.now)
        self.assertEqual(len(lab.history()['versions']), 1)
