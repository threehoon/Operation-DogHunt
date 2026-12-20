"""Deterministic metric cohorts, dates, and pagination independent of a real ledger."""

import _isolation  # noqa: F401

import unittest
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient

from app.api.statistics_types import Period, SampleQuery
from app.main import create_app
from app.models.wagers import Wager
from app.services import personal_statistics as stats
from app.services.wagers import WagerError

AT = datetime(2026, 12, 12, 16, tzinfo=UTC)
TODAY = date(2026, 12, 13)


def entry(index, status="win", net="100", risk="110", *, at=AT, confirmed=True, currency="CNY", market="spread"):
    row = Wager(id=UUID(int=index), status=status, revision=2, game_date=date(2026, 12, 11), home_team="BOS",
                away_team="SAS", currency=currency, market_type=market, settled_at=AT)
    return stats.Entry(row, confirmed, at, Decimal(net) if net is not None else None,
                       Decimal(risk) if risk is not None else None, currency)


class PersonalStatisticsTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.enterContext(patch.object(stats, "read_entries", return_value=self.rows))
        clock = self.enterContext(patch.object(stats, "datetime", wraps=datetime))
        clock.now.return_value = AT
        self.clock = clock

    def drill(self, metric, **filters):
        filters.setdefault("version", stats.overview(Period()).version)
        return stats.samples(SampleQuery(metric=metric, **filters))

    def test_presets_and_nulls_not_zero(self):
        for preset, days in [(None, 30), ("7d", 7), ("today", 1), ("yesterday", 1), ("month", 13), ("all", 1)]:
            report = stats.overview(Period(preset=preset))
            self.assertEqual(len(report.series), days)
            self.assertEqual(report.personal_status, "empty")
            self.assertIsNone(report.summary.net)
            self.assertIsNone(report.summary.hit_rate)
            self.assertIsNone(report.summary.roi)
            self.assertIsNone(report.streak.length)
            self.assertIsNone(report.pending.risk)
            self.assertIsNone(report.drawdown.amount)
            self.assertIsNone(report.series[-1].cumulative)
        self.rows.append(entry(1, "push", "0", "25"))
        report = stats.overview(Period(preset="today"))
        self.assertEqual((report.summary.net, report.summary.roi, report.drawdown.amount), ("0.00", 0, "0.00"))
        self.assertIsNone(report.summary.hit_rate)
        self.assertIsNone(report.streak.current)

    def test_exact_cohorts_and_each_metric_exclusion(self):
        self.rows.extend([entry(1), entry(2, "loss", "-100", "100"), entry(3, "push", "0", "50"),
                          entry(4, "void", "0", "80"), entry(5, "win", "30", None),
                          entry(6, "pending", None, "200", at=None, confirmed=False)])
        report = stats.overview(Period())
        summary = report.summary
        self.assertEqual((summary.net, summary.roi_net, summary.risk, summary.roi), ("30.00", "0.00", "260.00", 0))
        self.assertEqual((summary.missing_risk_net, summary.missing_risk_count), ("30.00", 1))
        self.assertEqual((summary.hit_rate, summary.pushes, report.pending.risk), (2 / 3, 1, "200.00"))
        for metric, ids in [("risk", [1, 2, 3]), ("roi", [1, 2, 3]), ("net", [1, 2, 3, 4, 5]),
                            ("hit_rate", [1, 2, 5]), ("records", [1, 2, 3, 4, 5])]:
            page = self.drill(metric, inclusion="included")
            self.assertEqual([r.id.int for r in page.items], ids)
            self.assertEqual(page.summary, summary)
            self.assertTrue(all(r.reasons and r.numerator is None for r in self.drill(metric, inclusion="excluded").items))
        self.assertEqual([(r.numerator, r.denominator) for r in self.drill("roi", inclusion="included").items],
                         [("100.00", "110.00"), ("-100.00", "100.00"), ("0.00", "50.00")])

    def test_cash_independent_results_and_undated_tasks(self):
        self.rows.extend([entry(1, net=None), entry(2, currency="USD"), entry(3, currency=None),
                          entry(4, at=None), entry(5, "pending", None, None, confirmed=False, at=None),
                          entry(6, "loss", None, None, at=None, confirmed=False)])
        report = stats.overview(Period())
        s = report.summary
        self.assertEqual((s.wins, s.losses, s.hit_rate, s.fallback_count), (4, 1, 0.8, 2))
        self.assertEqual((s.confirmed_net, s.confirmed_net_count), ("100.00", 1))
        self.assertEqual([(r.id.int, r.numerator) for r in self.drill("confirmed_net", inclusion="included").items],
                         [(4, "100.00")])
        self.assertIsNone(report.summary.net)
        self.assertEqual((report.pending.missing_date_count, report.pending.missing_currency_count,
                          report.pending.missing_net_count), (1, 2, 1))
        self.assertEqual([r.reasons[0] for r in self.drill("net").items],
                         ["缺少已确认的实际净额", "非人民币金额", "币种不明", "缺少实际结算时间", "待结算", "尚未核对"])
        for metric, expected in (("pending", 5), ("unchecked", 6)):
            page = self.drill(metric, preset="yesterday", market="other")
            self.assertEqual([r.id.int for r in page.items], [expected])
            self.assertIsNone(page.scope.start)
        self.assertEqual(report.pending.unknown_count, 1)
        self.assertIsNone(report.pending.risk)

    def test_fallback_dates_filter_results_but_never_create_cash_or_streaks(self):
        self.rows.extend([entry(1, at=None), entry(2, "loss", None, None, at=None, confirmed=False),
                          entry(3, "pending", None, None, at=None, confirmed=False)])
        self.rows[1].wager.commence_time = AT
        self.rows[2].wager.game_date = date.min
        report = stats.overview(Period(preset="all"))
        self.assertEqual((report.scope.start, report.scope.to), (date(2026, 12, 11), TODAY))
        self.assertEqual((report.today.count, report.today.losses, report.today.confirmed_net), (1, 1, None))
        self.assertEqual(self.drill("hit_rate", preset="yesterday", inclusion="included").total, 0)
        self.assertEqual([(r.date_source, r.stat_date) for r in self.drill("records").items],
                         [("game", report.scope.start), ("commence", TODAY), (None, None)])
        self.assertTrue(all(p.count == 0 and p.net is None for p in report.series))
        self.assertEqual((report.streak.current, report.summary.roi, report.drawdown.amount), (None, None, None))

    def test_earliest_manual_game_day_does_not_underflow_utc(self):
        self.rows.append(entry(1, at=None))
        self.rows[0].wager.game_date = date.min
        self.assertEqual(stats.overview(Period(preset="all")).scope.start, date.min)

    def test_intraday_drawdown_recovery_natural_days_and_streak(self):
        self.rows.extend([entry(1, "loss", "-2", at=AT - timedelta(microseconds=1)),
                          entry(2, "push", "0"), entry(3, "loss", "-3"), entry(4, "void", "0"),
                          entry(5, "win", "5", at=AT + timedelta(seconds=3), market="total")])
        query = Period.model_validate({"from": "2026-12-11", "to": "2026-12-14"})
        report = stats.overview(query)
        self.assertEqual([(p.net, p.cumulative) for p in report.series],
                         [(None, None), ("-2.00", "-2.00"), ("2.00", "0.00"), (None, "0.00")])
        self.assertEqual((report.drawdown.amount, report.drawdown.trough_at, report.drawdown.recovered_at),
                         ("5.00", AT, AT + timedelta(seconds=3)))
        self.assertEqual((report.streak.losses, report.streak.wins, report.streak.current), (2, 1, "win"))
        self.assertEqual(report.games[0].summary, report.summary)
        self.assertEqual([group.summary.net for group in report.markets], ["-5.00", "5.00"])
        filtered = stats.overview(Period(preset="yesterday", market="spread"))
        self.assertEqual(filtered.today.net, "2.00")
        self.assertEqual(filtered.version, report.version)
        self.assertIsNone(filtered.drawdown.recovered_at)

    def test_page_cursor_binds_filters_and_snapshot_expires(self):
        self.rows.extend(entry(i, net="0.000001") for i in range(1, 102))
        page = self.drill("net", limit=100)
        self.assertEqual((len(page.items), page.summary.net, page.total), (100, "0.000101", 101))
        last = self.drill("net", cursor=page.next_cursor)
        self.assertEqual((last.items[0].id.int, last.summary, last.next_cursor), (101, page.summary, None))
        with self.assertRaises(WagerError) as error:
            self.drill("roi", cursor=page.next_cursor)
        self.assertEqual(error.exception.status, 422)
        self.rows[-1].wager.revision += 1
        with self.assertRaises(WagerError) as error:
            self.drill("net", version=page.version)
        self.assertEqual(error.exception.status, 409)
        self.rows[-1].wager.revision -= 1
        self.clock.now.return_value = AT + timedelta(days=1)
        with self.assertRaises(WagerError) as error:
            self.drill("net", version=page.version)
        self.assertEqual(error.exception.status, 409)

    def test_inclusion_reasons_single_source(self):
        cases = [
            dict(status="win", confirmed=False, at=None, net=None, risk=None, currency="CNY"),
            dict(status="pending", confirmed=False, at=None, net=None, risk=None, currency="CNY"),
            dict(status="win", confirmed=True, at=None, net=Decimal("10"), risk=Decimal("10"), currency="CNY"),
            dict(status="win", confirmed=True, at=AT, net=None, risk=Decimal("10"), currency="CNY"),
            dict(status="win", confirmed=True, at=AT, net=Decimal("10"), risk=Decimal("10"), currency="USD"),
            dict(status="void", confirmed=True, at=AT, net=Decimal("0"), risk=None, currency="CNY"),
            dict(status="push", confirmed=True, at=AT, net=Decimal("0"), risk=Decimal("10"), currency="CNY"),
        ]
        for case in cases:
            row = Wager(id=UUID(int=1), status=case["status"], revision=2, game_date=date(2026, 12, 11),
                        home_team="BOS", away_team="SAS", currency=case["currency"], market_type="spread", settled_at=AT)
            item = stats.Entry(row, case["confirmed"], case["at"], case["net"], case["risk"], case["currency"])
            for metric in ("records", "confirmed_net", "net", "hit_rate", "roi", "risk"):
                self.assertEqual(item.reasons(metric), stats.inclusion_reasons(metric, **{
                    key: case[key] for key in ("status", "confirmed", "at", "net", "risk", "currency")}))
        common = dict(status="win", confirmed=True, at=None, net=Decimal("10"), risk=Decimal("10"), currency="CNY")
        self.assertEqual(stats.inclusion_reasons("records", **common), [])
        self.assertEqual(stats.inclusion_reasons("confirmed_net", **common), [])
        self.assertEqual(stats.inclusion_reasons("net", **common), ["缺少实际结算时间"])
        dated = {**common, "at": AT}
        self.assertEqual(stats.inclusion_reasons("records", **dated), [])
        self.assertEqual(stats.inclusion_reasons("net", **dated), [])

    def test_body_ceiling_for_batch_only(self):
        http = TestClient(create_app(), base_url="http://127.0.0.1:8016", client=("127.0.0.1", 12345))
        self.addCleanup(http.close)
        headers = {"origin": "http://127.0.0.1:4173", "content-type": "application/json"}
        for path, size, status in [("wagers", 16385, 413), ("statistics/overview", 16385, 413),
                                   ("wagers/reconciliations", 65536, 422), ("wagers/reconciliations", 65537, 413)]:
            reply = http.post("/api/" + path, headers=headers, content=b"{}" + b" " * (size - 2))
            self.assertEqual(reply.status_code, status)
            self.assertEqual(reply.headers["cache-control"], "no-store")
            self.assertIn("x-trace-id", reply.headers)
