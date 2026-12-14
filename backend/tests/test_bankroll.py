"""No daily database. The PG helper runs only inside the disposable wager suite."""

import _isolation  # noqa: F401

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import delete
from sqlalchemy.engine import make_url

from app.api.bankroll_types import Settings, Transfer
from app.api.statistics_types import Period
from app.db.session import get_engine
from app.main import create_app
from app.models.bankroll import BankrollEvent
from app.models.wagers import Wager
from app.services.bankroll import report
from app.services.personal_statistics import Entry

PATH = "/api/statistics/bankroll"
ORIGIN = {"Origin": "http://127.0.0.1:4173"}
NOW = datetime(2026, 12, 12, 16, tzinfo=UTC)
THRESHOLDS = {"daily_count": 2, "daily_risk": "150", "game_share": 0.5}


def settings(**fields):
    return {"client_request_id": str(uuid4()), "revision": 0, "kind": "settings", "thresholds": THRESHOLDS,
            "enabled": True, "initial_balance": "1000", **fields}


def client():
    return TestClient(create_app(), base_url="http://127.0.0.1:8016", client=("127.0.0.1", 12345))


def check_bankroll_pg(case):
    """Caller has upgraded and cleared a disposable loopback ledger. Only remove our own events."""
    url = make_url(os.environ["DOGHUNT_TEST_WAGERS_POSTGRES_URL"])
    case.assertIn(url.host, {"127.0.0.1", "localhost", "::1"})
    case.assertEqual(get_engine().url, url)
    ids = []

    def command(kind, revision, **values):
        key = uuid4()
        ids.append(key)
        return dict(kind=kind, revision=revision, client_request_id=str(key), **values)

    def submit(data, expected=200):
        reply = case.http.post(PATH, json=data, headers=ORIGIN)
        case.assertEqual(reply.status_code, expected, reply.text)
        case.assertEqual(reply.headers["cache-control"], "no-store")
        case.assertIn("x-trace-id", reply.headers)
        return reply.json()

    def race(left, right):
        barrier = Barrier(2, timeout=5)

        def worker(payload):
            http = client()
            try:
                barrier.wait()
                return http.post(PATH, json=payload, headers=ORIGIN)
            finally:
                http.close()

        with ThreadPoolExecutor(2) as pool:
            return list(pool.map(worker, [left, right]))

    def read():
        response = case.http.get(PATH, params={"preset": "all"})
        case.assertEqual(response.status_code, 200, response.text)
        return response.json()

    disabled = read()
    case.assertEqual((disabled["enabled"], disabled["revision"], disabled["ledger"]), (False, 0, None))
    try:
        submit(command("deposit", 0, amount="1"), 409)
        opened = command("settings", 0, initial_balance="1000", enabled=True, thresholds=THRESHOLDS)
        attempts = race(opened, opened)
        case.assertEqual([r.status_code for r in attempts], [200, 200])
        case.assertEqual(attempts[0].json(), attempts[1].json())
        case.assertEqual(read()["ledger"]["balance"], "1000.00")
        submit({**opened, "initial_balance": "2000"}, 409)
        deposited = command("deposit", 1, amount="25")
        attempts = race(deposited, {**deposited, "amount": "25.00"})
        case.assertEqual([r.status_code for r in attempts], [200, 200])
        attempts = race(command("withdrawal", 2, amount="10"), command("withdrawal", 2, amount="10"))
        case.assertEqual(sorted(r.status_code for r in attempts), [200, 409])
        case.assertEqual(submit(deposited)["revision"], 2)
        case.assertEqual(len(read()["ledger"]["transfers"]), 2)
        row = case.create(placed_at="2026-12-12T15:59:59Z", amount_basis="risk", stake="110", odds="-110")
        case.create(placed_at="2026-12-12T16:00:00Z", amount_basis="risk", stake="150")
        case.reconcile({"client_request_id": str(uuid4()), "mode": "commit", "items": [
            {"id": row["id"], "revision": row["revision"], "status": "win", "actual_net": "100",
             "risk_amount": "110", "actual_settled_at": "2026-12-12T16:05:00Z"},
        ]})
        state = read()
        case.assertEqual([d["date"] for d in state["days"]], ["2026-12-12", "2026-12-13"])
        case.assertEqual(state["days"][1]["change"], "40.00")
        ledger = state["ledger"]
        case.assertEqual((ledger["net"], ledger["pending_risk"], ledger["balance"], ledger["available"]),
                         ("100.00", "150.00", "1115.00", "965.00"))
        overview = "/api/statistics/overview?preset=all"
        before = case.http.get(overview).json()["summary"]
        submit(command("settings", 3, enabled=False, initial_balance="1000", thresholds=THRESHOLDS))
        case.assertIsNone(read()["ledger"])
        submit(command("withdrawal", 4, amount="2"), 409)
        submit(command("settings", 4, enabled=True, initial_balance="0", thresholds=THRESHOLDS), 409)
        submit(command("settings", 4, enabled=True, initial_balance="1000", thresholds=THRESHOLDS))
        case.assertEqual(read()["ledger"], ledger)
        case.assertEqual(case.http.get(overview).json()["summary"], before)
        case.create()
        case.assertIsNone(read()["ledger"]["available"])
    finally:
        with get_engine().begin() as connection:
            connection.execute(delete(BankrollEvent).where(BankrollEvent.client_request_id.in_(ids)))


def trade(at=NOW, *, home="BOS", risk="100", currency="CNY", pending=True, net=None):
    wager = Wager(id=uuid4(), game_date=date(2026, 11, 1), home_team=home, away_team="SAS", placed_at=at,
                  market_type="spread", status="pending" if pending else "win", currency=currency)
    return Entry(wager, not pending, None if pending else NOW, None if net is None else Decimal(net),
                 None if risk is None else Decimal(risk), currency)


class BankrollTests(unittest.TestCase):
    def setUp(self):
        self.event = BankrollEvent(revision=1, client_request_id=uuid4(), kind="settings", enabled=True,
                                   initial_balance=Decimal("1000"), daily_count=2, daily_risk=Decimal("150"),
                                   game_share=0.5, created_at=NOW)

    def test_default_off_and_real_trade_dates(self):
        rows = [trade(None), trade(NOW - timedelta(seconds=1)), trade(home="LAL", risk="50"), trade()]
        off = report(Period(), rows, [], NOW)
        self.assertEqual((off.enabled, off.ledger, off.revision, off.initial_balance), (False, None, 0, None))
        self.assertFalse(any(d.alerts for d in off.days))
        data = report(Period(preset="all"), rows, [self.event], NOW)
        self.assertEqual(data.missing_placed_count, 1)
        self.assertEqual([(d.date.day, d.risk, d.change) for d in data.days], [(12, "100.00", None), (13, "150.00", "50.00")])
        self.assertEqual((data.days[1].game_share, len(data.days[1].alerts)), (0.5, 3))
        self.assertEqual(data.ledger.pending_risk, "350.00")
        other = report(Period(preset="yesterday", market="other"), rows, [self.event], NOW)
        self.assertEqual((other.days, other.missing_placed_count, other.ledger), ([], 0, data.ledger))

    def test_unknown_risk_never_implies_available_money_or_complete_change(self):
        rows = [trade(NOW - timedelta(days=1), risk=None), trade(), trade(currency="USD"), trade(None, risk=None)]
        state = report(Period(), rows, [self.event], NOW)
        self.assertIsNone(state.days[0].risk)
        self.assertIsNone(state.days[1].change)
        self.assertEqual((state.days[1].risk, state.days[1].unknown_count), ("100.00", 1))
        self.assertEqual((state.ledger.balance, state.ledger.unknown_count), ("1000.00", 3))
        self.assertIsNone(state.ledger.available)
        self.assertIsNone(state.ledger.net)
        for extra in [trade(pending=False), trade(pending=False, net="100", currency="USD")]:
            ledger = report(Period(), [trade(pending=False, net="0"), extra], [self.event], NOW).ledger
            self.assertEqual((ledger.net, ledger.unconfirmed_count, ledger.balance, ledger.available), ("0.00", 1, None, None))

    def test_strict_amounts_and_thresholds(self):
        Settings.model_validate(settings(enabled=False, initial_balance=None, thresholds=dict.fromkeys(THRESHOLDS)))
        for delta in ({"daily_count": True}, {"daily_count": 0}, {"daily_count": 100001}, {"daily_risk": "0"},
                      {"game_share": 0}, {"game_share": 1.01}, {"game_share": "0.5"}):
            with self.assertRaises(ValidationError):
                Settings.model_validate(settings(thresholds={**THRESHOLDS, **delta}))
        for invalid in ("-1", "0", "0.001", "1000000000000", "NaN", "1e2", 1, None):
            with self.assertRaises(ValidationError):
                Transfer.model_validate(dict(kind="deposit", revision=0, amount=invalid, client_request_id=uuid4()))

    def test_local_validation_and_storage_failure(self):
        http = client()
        self.addCleanup(http.close)
        for payload, headers, status in [(settings(), {}, 403), (settings(initial_balance=None), ORIGIN, 422),
                                         (settings(), ORIGIN, 503)]:
            response = http.post(PATH, json=payload, headers=headers)
            self.assertEqual(response.status_code, status, response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertIn("x-trace-id", response.headers)
        self.assertEqual(http.get(PATH + "?market=other&market=total").status_code, 422)
        self.assertEqual(http.get(PATH).status_code, 503)
