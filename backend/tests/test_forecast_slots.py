"""Synthetic daily schedules and boards. No live database or external captures."""
import _isolation  # noqa: F401
import unittest
from copy import deepcopy
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import DBAPIError

from app.db.session import session_scope
from app.models.forecast import AnalysisRun, GameRevision
from app.models.slots import AnalysisSlot
from app.services.forecast import archive, protocol, slots
from app.services.wagers import WagerError
from forecast_day import AT, DAY, REGISTER, TIP, VERSIONS, manifest, observe, schedule
from test_memory_store import temp_database


TICK = timedelta(microseconds=1)


def _register(session, plan=None, at=REGISTER, versions=VERSIONS, model_offsets=(60,)):
    return {(r.offset_minutes, r.engine): r for r in slots.register(
        session, plan or manifest(1), at=at, versions=versions, model_offsets=model_offsets)}


def _capture(offset=60):
    snapshots, at = observe(offset, 1)
    return protocol.capture(manifest(1)['games'][0], offset, at, snapshots), at


def _check_dual(case):
    capture, at = _capture()
    case.assertEqual(capture['state'], 'locked', capture['reason'])
    capture['payload']['headers'] = {'authorization': 'private'}
    with session_scope() as session:
        rows = _register(session, versions=dict(VERSIONS, purpose='slot-test'))
        program, model = rows[60, 'program'], rows[60, 'model']
        slots.stage(session, program.id, capture, at=at)
        case.assertEqual((program.state, model.state), ('pending', 'pending'))
        case.assertEqual(program.snapshot_hash, model.snapshot_hash)
        case.assertEqual(program.snapshot['events'], capture['payload']['events'])
        case.assertEqual(model.snapshot['sources'], capture['payload']['sources'])
        case.assertNotIn('private', str(program.snapshot))
        case.assertLess(program.captured_at, program.staged_at)
    with session_scope() as session:
        replay = slots.stage(session, model.id, capture, at=at + TICK)
        case.assertEqual(replay.staged_at, at)
        case.assertEqual(slots.lock(session, program.id, at=AT).state, 'locked')
        case.assertEqual(slots.lock(session, model.id, at=AT + TICK).state, 'late')
    with session_scope() as session:
        case.assertEqual(slots.lock(session, program.id, at=AT + TICK).locked_at, AT)
        case.assertEqual(session.get(AnalysisSlot, model.id).locked_at, AT + TICK)
    return program.id


def _check_schedule_order(case):
    def register_at(minutes, status):
        data = schedule(1)
        data['capture_completed_at'] = (REGISTER + timedelta(minutes=minutes)).isoformat()
        data['games'][0]['status'] = status
        with session_scope() as session:
            return _register(session, protocol.plan(DAY, data), at=REGISTER + timedelta(minutes=10))[240, 'program']

    original = register_at(0, TIP)
    case.assertEqual(register_at(2, TIP).id, original.id)
    moved = (datetime.fromisoformat(TIP) + timedelta(hours=1)).isoformat()
    for stamp in (1, 2):
        for status in (moved, 'TBD'):
            with case.assertRaises(WagerError):
                register_at(stamp, status)
    with session_scope() as session:
        case.assertEqual(session.get(AnalysisSlot, original.id).state, 'pending')
        case.assertEqual(session.get(GameRevision, (original.game_id, 1)).observed_at, REGISTER)
    withdrawn = register_at(3, 'TBD')
    case.assertIsNone(withdrawn.deadline)
    case.assertEqual(register_at(5, 'TBD').id, withdrawn.id)
    with case.assertRaises(WagerError):
        register_at(4, TIP)
    restored = register_at(6, TIP)
    case.assertEqual((restored.game_revision, restored.deadline, restored.state), (3, original.deadline, 'pending'))
    with session_scope() as session:
        case.assertEqual(session.get(AnalysisSlot, original.id).reason, 'schedule_withdrawn')


def check_slots_pg(case):
    slot_id = _check_dual(case)
    with case.assertRaises(DBAPIError), session_scope() as session:
        session.execute(update(AnalysisSlot).where(AnalysisSlot.id == slot_id).values(reason='replacement'))
    with session_scope() as session:
        case.assertIsNone(session.get(AnalysisSlot, slot_id).reason)


class SlotTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())

    def test_manifest_three_offsets_default_off_and_no_backfill(self):
        plan = manifest()
        with session_scope() as session:
            rows = slots.register(session, plan, at=REGISTER, versions=VERSIONS)
            self.assertEqual(len(rows), 66)
            self.assertEqual(len({(r.game_id, r.offset_minutes) for r in rows}), 33)
            self.assertEqual({r.state for r in rows if r.engine == 'model'}, {'disabled'})
            self.assertEqual({r.state for r in rows if r.engine == 'program'}, {'pending'})
            self.assertEqual({r.deadline for r in rows}, {AT, AT-timedelta(hours=3), AT+timedelta(minutes=45)})
            self.assertEqual({r.game_date.isoformat() for r in session.scalars(select(GameRevision))}, {DAY})
            self.assertNotEqual(AT.date().isoformat(), DAY)
        with session_scope() as session:
            again = slots.register(session, plan, at=AT, versions=VERSIONS, model_offsets=(60,))
            self.assertEqual([(r.id, r.state) for r in rows], [(r.id, r.state) for r in again])
            self.assertEqual(slots.expire(session, at=AT), 11)
            self.assertEqual(slots.expire(session, at=AT+TICK), 11)
            self.assertEqual(slots.expire(session, at=AT+TICK), 0)
            other = _register(session, at=AT + TICK, versions={'algorithm': 'v3'})
            self.assertEqual(other[60, 'program'].reason, 'registered_after_deadline')
            self.assertEqual(other[15, 'program'].state, 'pending')

    def test_live_and_final_status_preserve_original_kickoff_and_lock(self):
        with session_scope() as session:
            row = _register(session)[60, 'program']
            capture, at = _capture()
            slots.lock(session, row.id, capture, at=at)
        for hour, status in enumerate(('Q4', 'Final', 'Final/OT'), start=3):
            data = schedule(1)
            data['games'][0]['status'] = status
            observed = AT + timedelta(hours=hour)
            data['capture_completed_at'] = observed.isoformat()
            with session_scope() as session:
                current = _register(session, protocol.plan(DAY, data), at=observed)[60, 'program']
                self.assertEqual((current.id, current.game_revision, current.state), (row.id, 1, 'locked'))
            data['games'][0]['status'] = 'Postponed'
            data['capture_completed_at'] = (observed - TICK).isoformat()
            with self.assertRaises(WagerError), session_scope() as session:
                _register(session, protocol.plan(DAY, data), at=observed)

    def test_newer_unchanged_schedule_blocks_stale_change_and_withdrawal(self):
        _check_schedule_order(self)

    def test_all_three_windows_eleven_program_games(self):
        slate = manifest()
        with session_scope() as session:
            rows = slots.register(session, slate, at=REGISTER, versions=VERSIONS)
            for offset in protocol.OFFSETS:
                board, at = observe(offset)
                programs = [r for r in rows if r.engine == 'program' and r.offset_minutes == offset]
                for slot, game in zip(programs, slate['games'], strict=True):
                    capture = protocol.capture(game, offset, at, board)
                    frozen = slots.stage(session, slot.id, capture, at=at)
                    self.assertEqual(frozen.state, 'pending', capture.get('reason'))
                    self.assertEqual(frozen.evidence['game_id'], game['game_id'])
                    self.assertEqual(slots.lock(session, slot.id, at=slot.deadline).state, 'locked')
        with session_scope() as session:
            total = select(func.count()).select_from(AnalysisSlot)
            self.assertEqual(session.scalar(total.filter_by(state='locked')), 33)
            self.assertEqual(session.scalar(total.filter_by(state='disabled')), 33)

    def test_real_teams_same_input_and_one_microsecond_late(self):
        _check_dual(self)

    def test_changed_capture_and_misbound_evidence_rejected(self):
        capture, at = _capture()
        with session_scope() as session:
            rows = _register(session)
            program, model = rows[60, 'program'], rows[60, 'model']
            for key, value in [('game_id', 50), ('offset_minutes', 15), ('target_utc', TIP),
                               ('captured_at', TIP), ('schedule_start_utc', AT.isoformat())]:
                bad = deepcopy(capture)
                bad['evidence'][key] = value
                with self.assertRaises(WagerError):
                    slots.stage(session, program.id, bad, at=at)
            with self.assertRaises(WagerError):
                slots.stage(session, program.id, capture, at=at - TICK)
            slots.stage(session, model.id, capture, at=at)
            capture['payload']['analysis'] = {}
            with self.assertRaises(WagerError):
                slots.stage(session, program.id, capture, at=at)
            self.assertIn('day-9700', model.snapshot['analysis'])
            self.assertEqual(slots.expire(session, at=AT + TICK), 3)
            self.assertEqual(model.reason, 'engine_not_completed')
            self.assertEqual(slots.lock(session, model.id, at=AT).state, 'missing')

    def test_failed_engine_missing_capture_and_late_input(self):
        with session_scope() as session:
            rows = _register(session)
            capture, at = _capture()
            program, model = rows[60, 'program'], rows[60, 'model']
            slots.stage(session, program.id, capture, at=at)
            slots.lock(session, model.id, {'state': 'failed', 'reason': 'timeout'}, at=at)
            self.assertEqual((model.state, model.reason), ('failed', 'timeout'))
            self.assertEqual(slots.lock(session, program.id, at=AT).state, 'locked')
            self.assertEqual(slots.stage(session, rows[15, 'model'].id, capture, at=at).state, 'disabled')
            invalid = {'state': 'missing', 'reason': 'no_board', 'payload': None, 'evidence': {}}
            early = rows[240, 'program']
            slots.stage(session, early.id, invalid, at=early.deadline)
            self.assertEqual((early.state, early.reason), ('missing', 'no_board'))
            late = rows[15, 'program']
            slots.stage(session, late.id, _capture(15)[0], at=late.deadline + TICK)
            self.assertEqual((late.state, late.reason, late.snapshot), ('missing', 'capture_after_deadline', None))

    def test_revision_supersedes_only_pending_and_never_transfers_locks(self):
        with session_scope() as session:
            rows = _register(session)
            old = rows[60, 'program']
            capture, at = _capture()
            slots.lock(session, old.id, capture, at=at)
            changed = schedule(1)
            changed['games'][0]['status'] = (datetime.fromisoformat(TIP) + timedelta(hours=1)).isoformat()
            changed['capture_completed_at'] = AT.isoformat()
            new = _register(session, protocol.plan(DAY, changed), at=AT)
            self.assertEqual(rows[60, 'model'].state, 'superseded')
            self.assertEqual(old.state, 'locked')
            self.assertEqual({r.game_id for r in new.values()}, {old.game_id})
            self.assertEqual({r.game_revision for r in new.values()}, {2})
            self.assertTrue(all(r.snapshot is None for r in new.values()))
            self.assertEqual(new[240, 'program'].state, 'missing')
            self.assertEqual(new[60, 'program'].state, 'pending')
            with self.assertRaises(WagerError):
                _register(session, at=AT + TICK)

    def test_unknown_tip_then_revision_and_atomic_failure(self):
        bad = manifest(2)
        bad['games'][1]['home'] = 'unrecognized'
        with self.assertRaises(WagerError), session_scope() as session:
            _register(session, bad)
        with session_scope() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(AnalysisSlot)), 0)
            data = schedule(1)
            data['games'][0]['status'] = 'TBD'
            unknown = _register(session, protocol.plan(DAY, data))
            self.assertTrue(all(r.deadline is None for r in unknown.values()))
            self.assertEqual(unknown[60, 'program'].reason, 'unknown_start')
            normal = _register(session, dict(manifest(1), schedule_completed_at=(REGISTER+TICK).isoformat()), at=REGISTER+TICK)
            self.assertEqual(normal[60, 'program'].game_revision, 2)
            data['capture_completed_at'] = AT.isoformat()
            _register(session, protocol.plan(DAY, data), at=AT)
            self.assertEqual(normal[60, 'program'].reason, 'schedule_withdrawn')

    def test_run_must_match_day_source_snapshot_and_completion(self):
        capture, at = _capture()
        with session_scope() as session:
            row = _register(session)[60, 'program']
            slots.stage(session, row.id, capture, at=at)
            run = AnalysisRun(id=uuid4(), request_id='one', request_hash='0'*64, source='daily', kind='analysis',
                              outcome='done', started_at=at, ended_at=AT, model='offline', reply='', versions=VERSIONS,
                              snapshot=row.snapshot, snapshot_hash=archive._digest(row.snapshot))
            session.add(run)
            session.flush()
            with self.assertRaises(WagerError):
                slots.lock(session, row.id, at=at, run_id=run.id)
            self.assertEqual(slots.lock(session, row.id, at=AT, run_id=run.id).run_id, run.id)
            self.assertEqual(slots.lock(session, row.id, at=AT+TICK, run_id=run.id).locked_at, AT)
            with self.assertRaises(WagerError):
                slots.lock(session, row.id, at=AT, run_id=uuid4())
