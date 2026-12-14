"""Personal statistics request contract without touching a real account."""

import _isolation  # noqa: F401

import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import create_app
from app.services import personal_statistics
from app.services.wagers import WagerError


class StatisticsApiTests(unittest.TestCase):
    def setUp(self):
        self.http = TestClient(create_app(), base_url="http://127.0.0.1:8016", client=("127.0.0.1", 12345))
        self.addCleanup(self.http.close)

    def check_status(self, path, expected, **kwargs):
        response = self.http.request("GET", "/api/statistics/" + path, **kwargs)
        self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("x-trace-id", response.headers)
        return response.json()

    def test_rejects_ambiguous_filters_before_read(self):
        with patch.object(personal_statistics, "overview") as overview, patch.object(personal_statistics, "samples") as samples:
            for path in ("overview?from=0001-01-01&to=0001-01-01",
                         "overview?from=2026-12-01", "overview?from=2026-12-02&to=2026-12-01",
                         "overview?preset=all&from=2026-11-01&to=2026-11-02", "overview?market=all",
                         "overview?preset=month&preset=30d", "overview?start=2026-11-01&to=2026-11-02",
                         "overview?demo=1", "samples?metric=net", "samples?metric=roi&version=a&version=b",
                         "samples?metric=net&version=v&limit=101", "samples?metric=net&version=v&cursor=1"):
                with self.subTest(path=path):
                    self.check_status(path, 422)
            self.check_status("overview", 403, headers={"Origin": "https://example.invalid"})
            self.check_status("samples", 403, headers={"sec-fetch-site": "cross-site"})
            self.check_status("overview", 422, content=b"{}")
            overview.assert_not_called()
            samples.assert_not_called()

    def test_aliases_and_failure_do_not_turn_into_zero(self):
        with patch.object(personal_statistics, "overview", side_effect=WagerError(503, "storage_unavailable", "暂不可用")) as read:
            result = self.check_status("overview?from=2026-11-01&to=2026-11-01&market=spread", 503)
            self.assertEqual(result, {"code": "storage_unavailable", "detail": "暂不可用"})
            query, = read.call_args.args
            self.assertEqual((query.start, query.to, query.market), (date(2026, 11, 1), date(2026, 11, 1), "spread"))
        with patch.object(personal_statistics, "samples", side_effect=WagerError(409, "stale", "请刷新")) as read:
            self.check_status("samples?version=old&metric=hit_rate&preset=7d&inclusion=excluded", 409)
            query, = read.call_args.args
            self.assertEqual((query.version, query.inclusion, query.preset), ("old", "excluded", "7d"))
