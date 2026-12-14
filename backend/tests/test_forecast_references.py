"""Reference marks exist independently of personal trades and final decisions."""
import _isolation  # noqa: F401
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import select
from test_forecast_archive import chat_data, tracks, START
from test_memory_store import temp_database

from app.db.session import session_scope
from app.models.forecast import Prediction
from app.models.wagers import Wager
from app.services.forecast import archive, references
from app.services.wagers import WagerError


def turn(index, kind, decision, *, seconds=0):
    data = chat_data(f'round-{index}')
    data['summary']['session'] = {'round': index, 'id': 'conversation'}
    data['ended_at'] += timedelta(seconds=seconds)
    data.update(kind=kind, reply='让分：推荐客队+2.5' if decision == 'recommend' else '让分：观望，倾向客队+2.5',
                judgments=[dict(event_id='a', market='spread', decision=decision, side='away', line=2.5)])
    return UUID(tracks(archive.archive_chat(**data))['model']['id'])


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (archive, references):
            self.enterContext(patch.object(module, 'transaction', session_scope))

    def test_first_final_reference_are_independent_and_idempotent(self):
        first = turn(1, 'analysis', 'recommend')
        explanation = turn(2, 'explanation', 'recommend', seconds=30)
        hypothetical = turn(3, 'hypothetical', 'recommend', seconds=35)
        final = turn(4, 'deep', 'lean')
        a = references.mark(first)
        self.assertEqual(a, references.mark(first))
        self.assertEqual((a['first'], a['final'], a['marked_pregame']), (True, False, False))
        self.assertEqual(len(references.lookup(request_id='round-4')), 4)
        b, = references.lookup(prediction_id=final)
        self.assertEqual((b['first'], b['final'], b['decision'], b['side'], b['marked_at']),
                         (False, True, 'lean', 'away', None))
        for key in (explanation, hypothetical, uuid4()):
            with self.assertRaises(WagerError):
                references.mark(key)
        with session_scope() as session:
            self.assertIsNone(session.scalar(select(Wager)))
            p = session.get(Prediction, first)
            self.assertEqual(references.timing_exclusion(p, p.locked_at), 'not_before_trade')
            self.assertEqual(references.timing_exclusion(p, p.locked_at - timedelta(seconds=1)), 'not_before_trade')
            self.assertEqual(references.timing_exclusion(p, None), 'missing_trade_time')
            self.assertIsNone(references.timing_exclusion(p, p.locked_at + timedelta(seconds=1)))

    def test_reschedule_freezes_history_and_closes_marks(self):
        old = turn(1, 'analysis', 'recommend')
        data = chat_data('reschedule')
        data['payload']['events'][0]['commence_time'] = (START + timedelta(days=1)).isoformat()
        data['payload']['fetched_at'] = data['ended_at'].isoformat()
        archive.archive_chat(**data)
        row, = references.lookup(prediction_id=old)
        self.assertEqual((row['exclusion'], row['first'], row['final']), ('rescheduled', False, False))
        with self.assertRaises(WagerError):
            references.mark(old)
