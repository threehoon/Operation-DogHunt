import _isolation  # noqa: F401
import unittest
from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import select
from app.db.session import session_scope
from app.models.forecast import AnalysisRun, Prediction, PredictionScore
from app.models.slots import AnalysisSlot
from app.services.forecast import autonomous, protocol, scoring, slots
from app.services.wagers import WagerError
from forecast_day import REGISTER, VERSIONS, finals, manifest, observe
from test_memory_store import temp_database

ANSWER = '让分：推荐主队 -2.5，把握高\n大小分：观望'


def prepare(session, *, enabled=(60,), purpose='dual', offset=60):
    slate = manifest(1)
    registered = slots.register(session, slate, at=REGISTER, versions=dict(VERSIONS, purpose=purpose),
                                model_offsets=enabled)
    pairs = {row.engine: row for row in registered if row.offset_minutes == offset}
    records, at = observe(offset, 1)
    capture = protocol.capture(slate['games'][0], offset, at, records)
    slots.stage(session, pairs['program'].id, capture, at=at)
    return pairs['program'], pairs['model'], at


def predictions(session, run):
    return {p.market: p for p in session.scalars(select(Prediction).filter_by(run_id=run.id))}


def check_dual(case):
    with session_scope() as session:
        program, model, at = prepare(session)
        a = autonomous.finish(session, program.id, started_at=at, ended_at=at)
    with session_scope() as session:
        args = dict(started_at=at, ended_at=model.deadline, reply=ANSWER)
        b = autonomous.finish(session, model.id, **args)
        case.assertEqual(autonomous.finish(session, model.id, **args).id, b.id)
        case.assertNotEqual(a.id, b.id)
        case.assertEqual(a.snapshot_hash, b.snapshot_hash)
        case.assertEqual((a.reply, b.reply), ('', ANSWER))
        case.assertEqual(b.versions['offset_minutes'], 60)
        case.assertEqual(b.versions['version_hash'], model.version_hash)
        rows = predictions(session, a)
        case.assertEqual(len(rows), 2)
        case.assertTrue(all(p.engine == 'program' and p.eligible and p.decision == 'pass' for p in rows.values()),
                        [(p.exclusion, p.decision) for p in rows.values()])
        rows = predictions(session, b)
        case.assertEqual(len(rows), 2)
        case.assertTrue(all(p.engine == 'model' and p.eligible for p in rows.values()))
        case.assertEqual((rows['spread'].decision, rows['spread'].confidence), ('recommend', '高'))
        case.assertEqual(rows['total'].decision, 'pass')
        with case.assertRaises(WagerError):
            autonomous.finish(session, model.id, **dict(args, reply='让分：观望'))
    with patch.object(scoring, 'load_schedule', return_value=finals(1)), patch.object(scoring, 'transaction', session_scope):
        report = scoring.refresh_results()
        case.assertEqual(report.scored, 1)
        case.assertEqual(scoring.refresh_results().scored, 0)
    with session_scope() as session:
        score = session.scalar(select(PredictionScore).filter_by(prediction_id=rows['spread'].id))
        case.assertEqual(score.verdict, 'win')
        case.assertEqual(session.get(AnalysisSlot, model.id).run_id, b.id)


class DualTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())

    def test_replay_program_and_public_answer_independently(self):
        check_dual(self)

    def test_missing_disabled_and_timeout_are_not_pass(self):
        with session_scope() as session:
            program, disabled, at = prepare(session, enabled=())
            with self.assertRaises(WagerError):
                autonomous.finish(session, disabled.id, started_at=at, ended_at=at, reply=ANSWER)
            program, model, at = prepare(session, purpose='timeout')
            result = autonomous.finish(session, model.id, started_at=at, ended_at=at, outcome='timeout')
            self.assertEqual(predictions(session, result), {})
            self.assertEqual((model.state, model.reason), ('failed', 'timeout'))
            self.assertEqual(program.state, 'pending')
            self.assertEqual(disabled.state, 'disabled')
            self.assertEqual(len(session.scalars(select(AnalysisRun)).all()), 1)

    def test_late_answers_and_unrecognized_never_score(self):
        for offset, reply, state, exclusion in ((60, ANSWER, 'late', 'engine_after_deadline'),
                                                (15, '晚点再说', 'locked', 'unrecognized')):
            with session_scope() as session:
                _, model, at = prepare(session, enabled=(15, 60), offset=offset)
                end = model.deadline + timedelta(microseconds=int(state == 'late'))
                run = autonomous.finish(session, model.id, started_at=at, ended_at=end, reply=reply)
                self.assertEqual(model.state, state)
                self.assertEqual(run.reply, reply)
                self.assertEqual({p.exclusion for p in predictions(session, run).values()}, {exclusion})

    def test_invalid_or_replayed_time_and_wrong_track(self):
        with session_scope() as session:
            program, model, at = prepare(session)
            for key, reply, start, end in [(program.id, ANSWER, at, at), (model.id, '', at, at),
                    (model.id, ANSWER, at, at-timedelta(seconds=1)), (model.id, ANSWER, at-timedelta(seconds=1), at)]:
                with self.assertRaises(WagerError):
                    autonomous.finish(session, key, started_at=start, ended_at=end, reply=reply)
            slots.expire(session, at=model.deadline+timedelta(seconds=1))
            with self.assertRaises(WagerError):
                autonomous.finish(session, model.id, started_at=at, ended_at=at, reply=ANSWER)
            self.assertIsNone(session.scalar(select(AnalysisRun)))
