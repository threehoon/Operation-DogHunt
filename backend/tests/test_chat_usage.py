"""聊天用量面板的离线验证：只读临时目录里的归档，不碰真实数据。"""

import _isolation  # noqa: F401  先于任何 app 模块：测试库、日志目录与记忆开关（见 _isolation.py）
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from app.core.config import Settings, get_settings
from app.main import create_app
from app.services.chat import usage


def archive(outcome="done", meta=None, started="2026-12-02T01:00:00+00:00", ended="2026-12-02T01:00:20+00:00",
            tokens=(1000, 200)):
    body = {"outcome": outcome, "started_at": started, "ended_at": ended,
            "usage": None if tokens is None else {"input_tokens": tokens[0], "output_tokens": tokens[1]}}
    if meta is not None:
        body["meta"] = meta
    return body


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))

    def dump(self, name, record):
        (self.dir / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    def test_averages_latency_and_tokens(self):
        self.dump("a", archive(meta={"elapsed_ms": 1000, "first_token_ms": 200, "tool_calls": []}, tokens=(100, 10)))
        self.dump("b", archive(meta={"elapsed_ms": 3000, "first_token_ms": 600, "tool_calls": []}, tokens=(300, 30)))
        report = usage.report(self.dir)
        self.assertEqual(report["answered"], 2)
        self.assertEqual(report["elapsed_ms"], {"average": 2000, "max": 3000})
        self.assertEqual(report["first_token_ms"], {"average": 400})
        self.assertEqual(report["tokens"], {"input": 400, "output": 40})
        self.assertIsNone(report["cost"])  # 没配置价格就不编钱数

    def test_unfinished_and_broken_records_are_skipped(self):
        self.dump("a", archive(meta={"elapsed_ms": 1000, "first_token_ms": None, "tool_calls": []}))
        self.dump("b", archive(outcome="disconnected"))
        self.dump("c", archive(outcome="error"))
        (self.dir / "d.json").write_text("{坏", encoding="utf-8")
        report = usage.report(self.dir)
        self.assertEqual((report["answered"], report["unreadable"]), (1, 1))
        self.assertEqual(report["first_token_ms"]["average"], None)

    def test_old_archives_fall_back_to_the_recorded_times(self):
        self.dump("a", archive(tokens=(5, 5)))  # 没有 meta，只有开始/结束时间
        report = usage.report(self.dir)
        self.assertEqual(report["elapsed_ms"], {"average": 20000, "max": 20000})

    def test_window_counts_answered_rows_not_files(self):
        # 52 条完成的回答 + 最新一条断连：断连不占名额，窗口仍然是 50 次真回答。
        for index in range(52):
            self.dump(f"done-{index:02d}", archive(meta={"elapsed_ms": 100, "first_token_ms": 10, "tool_calls": []},
                                                   tokens=(10, 1)))
        newest = self.dir / "zz-disconnected.json"
        newest.write_text(json.dumps(archive(outcome="disconnected", meta={"elapsed_ms": 9999})), encoding="utf-8")
        report = usage.report(self.dir)
        self.assertEqual(report["answered"], 50)
        self.assertLess(report["elapsed_ms"]["max"], 9999)  # 断连那次的耗时没有混进来

    def test_one_side_price_is_enough(self):
        self.dump("a", archive(meta={"elapsed_ms": 1000, "first_token_ms": 1, "tool_calls": []}, tokens=(1_000_000, 1_000_000)))
        only_input = usage.report(self.dir, input_price=2.0)
        self.assertEqual(only_input["cost"]["total"], 2.0)
        only_output = usage.report(self.dir, output_price=1.0)
        self.assertEqual(only_output["cost"]["total"], 1.0)

    def test_tool_calls_are_counted_by_name(self):
        calls = [{"name": "market_board", "ok": True, "ms": 3}, {"name": "injuries", "ok": False, "ms": 9}]
        self.dump("a", archive(meta={"elapsed_ms": 1000, "first_token_ms": 1, "tool_calls": calls}))
        self.dump("b", archive(meta={"elapsed_ms": 1000, "first_token_ms": 1, "tool_calls": calls[:1]}))
        report = usage.report(self.dir)
        self.assertEqual(report["tool_calls"], {"total": 3, "by_name": {"market_board": 2, "injuries": 1}})

    def test_cost_uses_the_configured_prices(self):
        self.dump("a", archive(meta={"elapsed_ms": 1, "first_token_ms": 1, "tool_calls": []}, tokens=(1_000_000, 1_000_000)))
        report = usage.report(self.dir, input_price=0.5, output_price=2.0)
        self.assertEqual(report["cost"], {"input_per_million": 0.5, "output_per_million": 2.0, "total": 2.5})

    def test_only_the_most_recent_window_is_summarised(self):
        for index in range(usage.WINDOW + 3):
            self.dump(f"t{index:03d}", archive(meta={"elapsed_ms": 1, "first_token_ms": 1, "tool_calls": []}))
        self.assertEqual(usage.report(self.dir)["answered"], usage.WINDOW)


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: Settings()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def test_report_is_served_without_caching(self):
        with patch.object(usage, "report", return_value={"answered": 1, "window": 50}):
            response = await self.client.get("/api/v1/chat/usage")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["answered"], 1)

    async def test_failure_is_a_503_that_also_skips_caching(self):
        with patch.object(usage, "report", side_effect=OSError("坏了")):
            response = await self.client.get("/api/v1/chat/usage")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["detail"], "暂时无法统计聊天用量。")


if __name__ == "__main__":
    unittest.main()
