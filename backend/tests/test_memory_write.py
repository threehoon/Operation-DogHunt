"""Offline extraction and transactional memory write coverage (no paid calls)."""

import _isolation  # noqa: F401
import asyncio
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import session_scope
from app.models.memory import MemoryExtraction, utcnow
from app.repositories import memory as repo
from app.schemas.chat import ChatResponse, TokenUsage
from app.services.memory.extract import Extraction, InvalidExtraction, MemoryTurn, extract_turn, parse_extraction
from app.services.memory.write import Capacity, begin_attempt, fail_attempt, finish_attempt, mark_unstarted
from test_memory_store import MemoryTestCase

TURN = MemoryTurn("a1b2c3d4e5f6", "以后回答先总结。", "明白。")


def payload(**changes):
    return {"parent_key": "output_pref", "title": "回答顺序", "body": "先给总结。", "kind": "explicit",
            "scope_kind": "global", "expires_in_days": None, **changes}


def parse(item, turn=TURN):
    return parse_extraction(json.dumps({"memories": [item]}), turn)


class ExtractTests(unittest.TestCase):
    def test_invalid_envelope_and_empty(self):
        for text in ("not-json", "null", '{"memories":null}', '{"memories":[],"other":1}'):
            with self.subTest(text=text), self.assertRaises(InvalidExtraction):
                parse_extraction(text, TURN)
        self.assertEqual(parse_extraction('{"memories":[]}', TURN), Extraction())

    def test_rejects_invalid_candidates_without_rejecting_the_whole_list(self):
        result = parse_extraction(json.dumps({"memories": [payload(), payload(parent_key="invented"),
                                                         payload(body="试" * 301)]}), TURN)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.rejected, 2)

    def test_candidate_limits_and_secrets(self):
        for item in (payload(title=""), payload(title="长" * 41), payload(body=" "), payload(kind="invented"),
                     payload(expires_in_days=True), payload(expires_in_days=-1), payload(event_id="invented"),
                     payload(body="sk-" + "a" * 20), payload(body=".".join(["abcDEF0123"] * 3)),
                     payload(body="01ab" * 8), payload(body="Bearer invalid-for-testing")):
            with self.subTest(item=item.keys()):
                self.assertEqual(parse(item).rejected, 1)
        self.assertEqual(parse_extraction(json.dumps({"memories": [payload()] * 4}), TURN).rejected, 4)

    def test_program_controls_event_and_state(self):
        self.assertEqual(parse(payload(scope_kind="event")).rejected, 1)
        self.assertEqual(parse(payload(kind="hypothesis")).rejected, 1)
        for index, kind in enumerate(("explicit", "inferred", "hypothesis", "observation", "ai")):
            with self.subTest(kind=kind):
                event = MemoryTurn(TURN.trace_id, TURN.question, TURN.answer, "event-1", "主队对客队")
                item = parse(payload(kind=kind, scope_kind="event", expires_in_days=100), event).candidates[0]
                self.assertEqual((item.event_id, item.scope_label), ("event-1", "主队对客队"))
                self.assertEqual((item.status, item.days), ("candidate", 30) if index == 1 else ("active", 7))
        self.assertEqual(parse(payload(kind="ai")).candidates[0].status, "candidate")
        self.assertEqual(parse(payload(kind="observation")).candidates[0].days, 30)
        self.assertIsNone(parse(payload()).candidates[0].days)
        self.assertEqual(parse(payload(expires_in_days=2)).candidates[0].days, 2)

    def test_model_input_and_token_accounting(self):
        usage = TokenUsage(input_tokens=8, output_tokens=4)
        mock = AsyncMock(return_value=ChatResponse(reply='{"memories":[]}', model="fake", usage=usage))
        with patch("app.services.memory.extract.request_model", mock):
            result = asyncio.run(extract_turn(get_settings(), TURN))
        self.assertEqual(result.usage, usage)
        settings, messages, instructions = mock.await_args.args
        self.assertEqual(json.loads(messages[0].content)["question"], TURN.question)
        self.assertIn("event_research", instructions)

    def test_secret_and_oversized_turn_do_not_call_extractor(self):
        mock = AsyncMock()
        with patch("app.services.memory.extract.request_model", mock):
            for question in ("sk-" + "a" * 20, '"' * 8000):
                result = asyncio.run(extract_turn(get_settings(), MemoryTurn(TURN.trace_id, question, TURN.answer)))
                self.assertEqual(result.rejected, 1)
        mock.assert_not_awaited()


class WriteTests(MemoryTestCase):
    def save(self, trace, **changes):
        attempt = begin_attempt(trace, "fake")
        self.assertIsNotNone(attempt)
        return finish_attempt(trace, attempt, parse(payload(**changes)))

    def get(self, child_id):
        with session_scope() as session:
            return repo.get_child(session, child_id)

    def test_idempotent_trace_and_duplicate_text(self):
        result = self.save("one")
        self.assertEqual(result.outcome, "created")
        self.assertIsNone(begin_attempt("one", "fake"))
        self.assertEqual(self.save("two").outcome, "none")
        with session_scope() as session:
            self.assertEqual(len(repo.list_children(session)), 1)

    def test_duplicate_claims_are_serialized(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            values = list(executor.map(lambda _: begin_attempt("same", "fake"), range(2)))
        self.assertCountEqual(values, [1, None])

    def test_version_history_a_to_b_to_a(self):
        a = self.save("one").ids[0]
        b = self.save("two", body="先列依据。 ").ids[0]
        aa = self.save("three").ids[0]
        self.assertEqual(len({a, b, aa}), 3)
        self.assertEqual((self.get(a).body, self.get(a).superseded_by), ("先给总结。", b))
        self.assertEqual((self.get(b).status, self.get(b).superseded_by), ("superseded", aa))
        self.assertEqual((self.get(aa).status, self.get(aa).version), ("active", 3))

    def test_candidate_never_overrides_explicit_and_can_promote(self):
        active = self.save("one").ids[0]
        candidate = self.save("two", kind="inferred", body="只列三点。 ").ids[0]
        self.assertEqual(self.get(active).status, "active")
        self.assertEqual(self.get(candidate).status, "candidate")
        result = self.save("three", body="只列三点。 ")
        self.assertEqual(result.ids, (candidate,))
        self.assertEqual(self.get(active).superseded_by, candidate)
        self.assertEqual(self.get(candidate).kind, "explicit")

    def test_forgotten_memory_only_returns_on_new_explicit_request(self):
        old = self.save("one").ids[0]
        with session_scope() as session:
            repo.forget_child(session, old)
        self.assertEqual(self.save("two", kind="inferred").outcome, "none")
        new = self.save("three").ids[0]
        self.assertNotEqual(old, new)
        self.assertIsNotNone(self.get(old).forgotten_at)

    def test_expired_memory_reuses_row(self):
        old = self.save("one").ids[0]
        with session_scope() as session:
            repo.update_child(session, repo.get_child(session, old), expires_at=utcnow() - timedelta(days=1))
        self.assertEqual(self.save("two").ids, (old,))
        self.assertIsNone(self.get(old).expires_at)

    def test_capacity_does_not_retire_live_version(self):
        old = self.save("one").ids[0]
        attempt = begin_attempt("two", "fake")
        result = finish_attempt("two", attempt, parse(payload(body="改用三点。")), Capacity(per_parent=1))
        self.assertEqual((result.outcome, result.capacity, self.get(old).status), ("rejected", 1, "active"))

    def test_retry_is_bounded_and_uses_same_row(self):
        mark_unstarted("one", "fake", "dropped")
        self.assertEqual(begin_attempt("one", "fake"), 1)
        fail_attempt("one", 1, "model_error")
        self.assertEqual(begin_attempt("one", "fake"), 2)
        fail_attempt("one", 1, "stale")
        self.assertEqual(finish_attempt("one", 1, Extraction()).outcome, "skipped")
        fail_attempt("one", 2, "model_error")
        self.assertIsNone(begin_attempt("one", "fake"))
        with session_scope() as session:
            row = session.scalars(select(MemoryExtraction)).one()
            self.assertEqual((row.outcome, row.attempts), ("failed", 2))

    def test_late_error_rolls_back_all_candidate_writes(self):
        attempt = begin_attempt("one", "fake")
        item = parse(payload()).candidates[0]
        from app.services.memory import write
        save_one = write._save_one

        def first_then_fail(session, candidate, trace_id, now, cap):
            if candidate.title == "故障条目":
                raise RuntimeError("abort")
            return save_one(session, candidate, trace_id, now, cap)

        second = parse(payload(title="故障条目")).candidates[0]
        with patch.object(write, "_save_one", side_effect=first_then_fail), self.assertRaises(RuntimeError):
            finish_attempt("one", attempt, Extraction((item, second)))
        with session_scope() as session:
            self.assertEqual(repo.list_children(session), [])
            self.assertEqual(session.scalars(select(MemoryExtraction)).one().outcome, "pending")
