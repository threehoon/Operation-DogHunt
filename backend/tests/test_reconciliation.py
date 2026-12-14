"""Offline price and HTTP contract checks for manual reconciliations."""

import _isolation  # noqa: F401

import unittest
from decimal import Decimal
from uuid import uuid4

from app.models.wagers import Wager
from app.services.reconciliation import Calculation, calculate
from test_wagers import BASE, ORIGIN, body
from test_wagers_postgres import client


class CalculationTests(unittest.TestCase):
    def test_risk_to_win_and_unknown_are_distinct(self):
        row = Wager(stake=Decimal(100), odds=Decimal(-110), odds_format="american")
        for basis, risk, net in (("risk", "100", "90.91"), ("to_win", "110", "100"), (None, None, None)):
            with self.subTest(basis=basis):
                row.amount_basis = basis
                self.assertEqual(calculate(row, "win"), Calculation(Decimal(risk) if risk else None,
                                                                   Decimal(net) if net else None))
                self.assertEqual(calculate(row, "loss").net, -Decimal(risk) if risk else None)
                self.assertEqual(calculate(row, "pending"), Calculation(Decimal(risk) if risk else None, None))

    def test_price_bounds_and_round_only_at_the_end(self):
        row = Wager(stake=Decimal("1.005"), odds=Decimal(100), amount_basis="risk", odds_format="american")
        self.assertEqual(calculate(row, "win").net, Decimal("1.01"))
        self.assertEqual(calculate(row, "loss").net, Decimal("-1.01"))
        for status in ("push", "void"):
            self.assertEqual(calculate(row, status).net, Decimal(0))
        row.amount_basis = "to_win"
        row.odds = Decimal(150)
        self.assertEqual(calculate(row, "win"), Calculation(Decimal("0.67"), Decimal("1.01")))
        row.stake = Decimal(1)
        row.odds = Decimal(300)
        self.assertGreater(calculate(row, "win").risk_amount, Decimal("0.333333333333"))
        self.assertEqual(calculate(row, "win").net, Decimal("1.00"))
        row.odds = Decimal("-100")
        self.assertEqual(calculate(row, "win").net, Decimal("1.00"))

    def test_never_infer_a_quote_or_stake_meaning(self):
        row = Wager(stake=Decimal(100), amount_basis="risk")
        self.assertEqual(calculate(row, "pending"), Calculation(Decimal(100), None))
        for fmt, odds in ((None, -110), ("decimal", 110), ("american", -99), ("american", None)):
            row.odds_format = fmt
            row.odds = Decimal(odds) if odds else None
            row.amount_basis = "risk"
            self.assertEqual(calculate(row, "win"), Calculation(Decimal(100), None))
            row.amount_basis = "to_win"
            self.assertEqual(calculate(row, "win"), Calculation(None, None))


class ReconciliationInputTests(unittest.TestCase):
    def setUp(self):
        self.http = client()
        self.addCleanup(self.http.close)
        self.path = BASE + "/reconciliations"
        self.item = {"id": str(uuid4()), "status": "win", "revision": 1, "actual_net": "0"}
        self.batch = {"client_request_id": str(uuid4()), "mode": "commit", "items": [self.item]}

    def test_validation_precedes_storage_and_is_sanitized(self):
        for edits in ({"actual_net": 1}, {"actual_net": "1e2"}, {"actual_net": "NaN"}, {"actor": "secret"},
                      {"risk_amount": "0"}, {"risk_amount": "-1"}, {"actual_settled_at": "2026-12-12T15:00:00"},
                      {"status": "pending"}, {"action": "revoke"}, {"reason": "a\0b"}, {"revision": True}):
            with self.subTest(edits=edits):
                response = self.http.post(self.path, headers=ORIGIN, json={**self.batch, "items": [{**self.item, **edits}]})
                self.assertEqual((response.status_code, response.json()["code"]), (422, "validation_error"))
                self.assertNotIn("secret", response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertIn("x-trace-id", response.headers)
        missing = {k: v for k, v in self.item.items() if k != "actual_net"}
        for items in ([], [self.item, self.item], [missing], [{**self.item, "id": str(uuid4())} for _ in range(101)]):
            self.assertEqual(self.http.post(self.path, headers=ORIGIN, json={**self.batch, "items": items}).status_code, 422)
        for fields in ({"amount_basis": "guess"}, {"placed_at": 0}, {"market_type": "spread", "side": "under"}):
            self.assertEqual(self.http.post(BASE, headers=ORIGIN, json=body(**fields)).status_code, 422)

    def test_missing_origin_and_unavailable_storage(self):
        self.assertEqual(self.http.post(self.path, json=self.batch).status_code, 403)
        response = self.http.post(self.path, headers=ORIGIN, json=self.batch)
        self.assertEqual((response.status_code, response.json()["code"]), (503, "storage_unavailable"))
