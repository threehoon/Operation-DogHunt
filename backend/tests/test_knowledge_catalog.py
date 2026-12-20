import _isolation  # noqa: F401
import copy
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.knowledge import catalog

BASE_KINDS = {
    "BAS": "method",
    "DAT": "evidence",
    "ANA": "method",
    "PRE": "forecast",
    "DEC": "decision",
    "REV": "review",
    "CAS": "case",
}
PATHS = {
    "BAS-01": "foundations/分析总纲.md",
    "BAS-02": "foundations/指标与比赛口径.md",
    "DAT-01": "data/赛前证据与数据缺口.md",
    "ANA-01": "analysis/球队实力与近期状态.md",
    "ANA-02": "analysis/伤病与轮换.md",
    "ANA-03": "analysis/赛程体能与战术对位.md",
    "ANA-04": "analysis/盘口与市场变化.md",
    "ANA-05": "analysis/球员角色与替代能力.md",
    "ANA-06": "analysis/教练调整与战术对位.md",
    "ANA-07": "analysis/比赛性质与比赛战意.md",
    "ANA-08": "analysis/历史交锋与相似比赛.md",
    "PRE-01": "forecast/全场大小分.md",
    "PRE-02": "forecast/全场让分.md",
    "DEC-01": "decision/判断等级与反证.md",
    "DEC-02": "decision/独立判断.md",
    "REV-01": "review/复盘与经验审核.md",
    "CAS-01": "review/案例-同样观望不同原因.md",
}
OPTIONAL_TOPICS = {
    "ANA-05": ["player_role", "rotation_change"],
    "ANA-06": ["tactical_matchup", "coaching_change"],
    "ANA-07": ["competition_context", "motivation_claim"],
    "ANA-08": ["head_to_head", "similar_games"],
}
COMMON = ["BAS-01", "BAS-02", "DAT-01", "ANA-01", "ANA-02", "ANA-03", "ANA-04"]
TOTAL_ROUTE = [
    "BAS-02",
    "BAS-01",
    "DAT-01",
    "ANA-02",
    "ANA-05",
    "ANA-01",
    "ANA-04",
    "ANA-06",
    "ANA-07",
    "ANA-03",
    "ANA-08",
    "PRE-01",
    "DEC-02",
]
SPREAD_ROUTE = [
    "BAS-02",
    "BAS-01",
    "DAT-01",
    "ANA-02",
    "ANA-05",
    "ANA-01",
    "ANA-04",
    "ANA-06",
    "ANA-07",
    "ANA-03",
    "ANA-08",
    "PRE-02",
    "DEC-02",
]
OPTIONAL_IDS = ("ANA-05", "ANA-06", "ANA-07", "ANA-08")


def make_doc(
    entry_id,
    *,
    version='"0.1"',
    status="draft",
    kind=None,
    markets=None,
    extra_header="",
):
    kind = kind if kind is not None else BASE_KINDS[entry_id.split("-", 1)[0]]
    if markets is None:
        if entry_id == "PRE-01":
            markets = "[total]"
        elif entry_id == "PRE-02":
            markets = "[spread]"
        else:
            markets = "[spread, total]"
    return f"""---
id: {entry_id}
version: {version}
status: {status}
kind: {kind}
markets: {markets}
{extra_header}---

# {entry_id} 测试标题

[返回知识库](../README.md)

## 要回答的问题

问题 {entry_id}。

## 所需证据

证据 {entry_id}。

## 怎么分析

分析 {entry_id}。参见[不存在的关联页](../analysis/不存在.md)。

## 什么会推翻判断

反证 {entry_id}。

## 缺数据怎么办

缺口 {entry_id}。

## 交给下一步

下一步 {entry_id}。

## 依据

SECRET_BASIS_{entry_id} [不存在的依据](../../outside.md)
"""


class KnowledgeCatalogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = (Path(self._tmp.name) / "knowledge").resolve()
        self.root.mkdir()
        self.docs = {entry_id: make_doc(entry_id) for entry_id in PATHS}
        self.catalog = {
            "format": "doghunt-knowledge-0.2",
            "scope": "nba-regular-season-pregame-full-game",
            "entries": dict(PATHS),
            "preview_routes": {"total": ["REV-01"], "spread": ["CAS-01"]},
            "independent_routes": {
                "total": list(TOTAL_ROUTE),
                "spread": list(SPREAD_ROUTE),
            },
            "optional_topics": copy.deepcopy(OPTIONAL_TOPICS),
            "review_only": ["REV-01", "CAS-01"],
            "published": [],
        }
        self._write_docs()
        self._write_catalog()

    def _write_docs(self):
        for entry_id, text in self.docs.items():
            path = self.root / PATHS[entry_id]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def _write_catalog(self):
        (self.root / "catalog.json").write_text(
            json.dumps(self.catalog, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _set_doc(self, entry_id, text):
        self.docs[entry_id] = text
        path = self.root / PATHS[entry_id]
        path.write_text(text, encoding="utf-8")

    def _set_route(self, market, route):
        self.catalog["independent_routes"][market] = route
        self._write_catalog()

    def _assert_invalid(self, market="total", topics=(), *, root=None):
        with self.assertRaises(ValueError):
            catalog.load_route(market, topics, root=self.root if root is None else root)

    def test_default_root_is_repository_knowledge_directory(self):
        expected = Path(__file__).resolve().parents[2] / "docs" / "knowledge"
        self.assertEqual(catalog.DEFAULT_ROOT.resolve(), expected)
        self.assertEqual(catalog.FORMAT, "doghunt-knowledge-0.2")
        self.assertEqual(catalog.MAX_ROUTE_CHARS, 20_000)

    def test_total_route_returns_only_common_route_and_strips_navigation_and_basis(self):
        before = {
            p.relative_to(self.root): p.read_bytes()
            for p in self.root.rglob("*")
            if p.is_file()
        }
        rows = catalog.load_route("total", root=self.root)
        expected_ids = [
            entry_id
            for entry_id in TOTAL_ROUTE
            if entry_id not in OPTIONAL_IDS
        ]
        self.assertEqual([row["id"] for row in rows], expected_ids)
        self.assertEqual(rows[-1]["id"], "DEC-02")
        self.assertNotIn("PRE-02", [row["id"] for row in rows])
        for row in rows:
            self.assertEqual(set(row), {"id", "version", "sha256", "text"})
            self.assertEqual(row["version"], "0.1")
            raw = (self.root / PATHS[row["id"]]).read_bytes()
            self.assertEqual(row["sha256"], hashlib.sha256(raw).hexdigest())
            self.assertEqual(len(row["sha256"]), 64)
            self.assertNotIn("返回知识库", row["text"])
            self.assertNotIn("SECRET_BASIS_", row["text"])
            self.assertNotIn("## 依据", row["text"])
            self.assertIn("## 要回答的问题", row["text"])
            self.assertIn("不存在的关联页", row["text"])  # link text kept, target not read
            self.assertTrue(row["text"].startswith(f"# {row['id']} 测试标题"))
        after = {
            p.relative_to(self.root): p.read_bytes()
            for p in self.root.rglob("*")
            if p.is_file()
        }
        self.assertEqual(after, before)

    def test_reviewed_and_draft_are_both_loadable(self):
        self._set_doc("BAS-01", make_doc("BAS-01", status="reviewed"))
        rows = catalog.load_route("total", root=self.root)
        self.assertIn("BAS-01", [row["id"] for row in rows])

    def test_spread_uses_pre02_and_optional_topics_intersect_route(self):
        rows = catalog.load_route("spread", root=self.root)
        ids = [row["id"] for row in rows]
        self.assertIn("PRE-02", ids)
        self.assertNotIn("PRE-01", ids)
        self.assertTrue(set(OPTIONAL_IDS).isdisjoint(ids))

        rows = catalog.load_route("spread", ("rotation_change",), root=self.root)
        ids = [row["id"] for row in rows]
        self.assertIn("ANA-05", ids)
        for entry_id in ("ANA-06", "ANA-07", "ANA-08", "PRE-01"):
            self.assertNotIn(entry_id, ids)
        self.assertEqual(
            ids,
            [entry_id for entry_id in SPREAD_ROUTE if entry_id not in OPTIONAL_IDS or entry_id == "ANA-05"],
        )

        rows = catalog.load_route(
            "total", ("tactical_matchup", "head_to_head"), root=self.root
        )
        ids = [row["id"] for row in rows]
        self.assertIn("ANA-06", ids)
        self.assertIn("ANA-08", ids)
        self.assertNotIn("ANA-05", ids)
        self.assertNotIn("ANA-07", ids)
        self.assertEqual(ids[-1], "DEC-02")
        self.assertIn("PRE-01", ids)

    def test_duplicate_topics_allowed_and_all_optional_only_when_triggered(self):
        rows = catalog.load_route(
            "total", ("player_role", "player_role"), root=self.root
        )
        self.assertEqual(
            [row["id"] for row in rows].count("ANA-05"), 1
        )
        route_without_ana05 = [entry_id for entry_id in TOTAL_ROUTE if entry_id != "ANA-05"]
        self._set_route("total", route_without_ana05)
        self.assertEqual(
            len(catalog.load_route("total", root=self.root)), len(route_without_ana05) - 3
        )
        self._assert_invalid("total", ("player_role",))

    def test_unknown_market_or_topic_is_rejected(self):
        self._assert_invalid("moneyline")
        self._assert_invalid("total", ("unknown_topic",))
        self._assert_invalid("total", ("",))
        self._assert_invalid("total", "player_role")

    def test_route_validation_rejects_wrong_composition_review_and_duplicates(self):
        cases = {
            "missing-common": lambda r: [x for x in r if x != "BAS-02"],
            "missing-pre": lambda r: [x for x in r if x != "PRE-01"],
            "wrong-pre": lambda r: [("PRE-02" if x == "PRE-01" else x) for x in r],
            "old-decision": lambda r: [("DEC-01" if x == "DEC-02" else x) for x in r],
            "decision-not-last": lambda r: [x for x in r if x != "DEC-02"] + ["DEC-02", "PRE-01"],
            "review-entry": lambda r: r[:-1] + ["REV-01", "DEC-02"],
            "case-entry": lambda r: r[:-1] + ["CAS-01", "DEC-02"],
            "duplicate": lambda r: r[:-1] + ["BAS-01", "DEC-02"],
            "unknown-id": lambda r: r[:-1] + ["ANA-99", "DEC-02"],
            "empty": lambda r: [],
        }
        original = list(self.catalog["independent_routes"]["total"])
        for name, mutate in cases.items():
            with self.subTest(name=name):
                self._set_route("total", mutate(original))
                self._assert_invalid("total")
        self._set_route("total", original)
        self.catalog["independent_routes"].pop("total")
        self._write_catalog()
        self._assert_invalid("total")

    def test_independent_routes_only_and_missing_routes_rejected(self):
        # preview_routes in the fixture are deliberately unusable.
        self.assertEqual(catalog.load_route("spread", root=self.root)[-2]["id"], "PRE-02")
        self.catalog["preview_routes"] = {
            "total": ["REV-01", "CAS-01", "DEC-01"],
            "spread": ["DEC-01"],
        }
        self._write_catalog()
        self.assertEqual(catalog.load_route("total", root=self.root)[-1]["id"], "DEC-02")
        self.catalog.pop("independent_routes")
        self._write_catalog()
        self._assert_invalid("total")

    def test_retired_and_invalid_header_fields_are_rejected(self):
        mutations = {
            "retired": make_doc("BAS-01", status="retired"),
            "published-status": make_doc("BAS-01", status="published"),
            "unknown-status": make_doc("BAS-01", status="bogus"),
            "unquoted-version": make_doc("BAS-01", version="0.1"),
            "non-numeric-version": make_doc("BAS-01", version='"v1"'),
            "three-part-version": make_doc("BAS-01", version='"0.1.0"'),
            "review-kind": make_doc("BAS-01", kind="review"),
            "case-kind": make_doc("BAS-01", kind="case"),
            "wrong-kind": make_doc("BAS-01", kind="forecast"),
            "wrong-pre-kind": make_doc("PRE-01", kind="decision"),
            "unknown-kind": make_doc("BAS-01", kind="novel"),
            "empty-markets": make_doc("BAS-01", markets="[]"),
            "duplicate-markets": make_doc("BAS-01", markets="[total, total]"),
            "unknown-market": make_doc("BAS-01", markets="[moneyline]"),
            "pre01-both-markets": make_doc("PRE-01", markets="[total, spread]"),
            "wrong-id": make_doc("BAS-01").replace("id: BAS-01", "id: ANA-99", 1),
            "missing-version": make_doc("BAS-01").replace('version: "0.1"\n', "", 1),
            "unknown-header": make_doc("BAS-01", extra_header="owner: test\n"),
            "duplicate-header": make_doc("BAS-01", extra_header="status: reviewed\n"),
            "no-frontmatter": make_doc("BAS-01").replace("---\n", "", 1),
        }
        for name, text in mutations.items():
            with self.subTest(name=name):
                self._set_doc("BAS-01", text)
                self._assert_invalid("total")

    def test_markets_must_include_selected_market(self):
        self._set_doc("BAS-01", make_doc("BAS-01", markets="[total]"))
        self.assertEqual(catalog.load_route("total", root=self.root)[0]["id"], "BAS-02")
        self._assert_invalid("spread")
        self._set_doc("BAS-01", make_doc("BAS-01"))
        self._set_doc("PRE-02", make_doc("PRE-02", markets="[total]"))
        self._assert_invalid("spread")

    def test_required_sections_h1_and_fences(self):
        base = make_doc("BAS-01")
        mutations = {
            "missing-section": base.replace("## 什么会推翻判断\n\n反证 BAS-01。\n", ""),
            "missing-basis": base.replace("## 依据\n\nSECRET_BASIS_BAS-01 [不存在的依据](../../outside.md)\n", ""),
            "duplicate-section": base.replace("## 所需证据", "## 所需证据\n\n重复。\n\n## 所需证据"),
            "empty-section": base.replace("反证 BAS-01。", ""),
            "extra-h1": base.replace("# BAS-01 测试标题", "# BAS-01 测试标题\n\n# 第二个标题"),
            "no-h1": base.replace("# BAS-01 测试标题", "标题 BAS-01"),
        }
        for name, text in mutations.items():
            with self.subTest(name=name):
                self._set_doc("BAS-01", text)
                self._assert_invalid("total")

        fenced = base.replace(
            "分析 BAS-01。参见[不存在的关联页](../analysis/不存在.md)。",
            "分析 BAS-01。\n\n```markdown\n# 围栏里的假标题\n## 要回答的问题\n```\n\n"
            "参见[不存在的关联页](../analysis/不存在.md)。",
        )
        self._set_doc("BAS-01", fenced)
        rows = catalog.load_route("total", root=self.root)
        self.assertIn("围栏里的假标题", [r for r in rows if r["id"] == "BAS-01"][0]["text"])

    def test_catalog_structure_format_and_published_are_validated(self):
        original = copy.deepcopy(self.catalog)
        mutations = {
            "wrong-format": lambda c: c.update(format="doghunt-knowledge-0.1"),
            "wrong-scope": lambda c: c.update(scope="other-scope"),
            "missing-scope": lambda c: c.pop("scope"),
            "missing-published": lambda c: c.pop("published"),
            "nonempty-published": lambda c: c.update(published=[{"id": "BAS-01"}]),
            "missing-optional-key": lambda c: c["optional_topics"].pop("ANA-08"),
            "extra-optional-key": lambda c: c["optional_topics"].update({"ANA-01": ["x"]}),
            "unknown-topic-in-catalog": lambda c: c["optional_topics"].update({"ANA-05": ["unknown_topic"]}),
            "review-only-unknown": lambda c: c["review_only"].append("ANA-01"),
            "duplicate-path": lambda c: c["entries"].update({"ANA-09": PATHS["ANA-01"]}),
            "bad-id": lambda c: c["entries"].update({"bad": "analysis/x.md"}),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                self.catalog = copy.deepcopy(original)
                mutate(self.catalog)
                self._write_catalog()
                self._assert_invalid("total")
        self.catalog = copy.deepcopy(original)
        self._write_catalog()

        bad_json = json.dumps(original, ensure_ascii=False)
        duplicate_key = bad_json.replace(
            '"format": "doghunt-knowledge-0.2",',
            '"format": "doghunt-knowledge-0.2",\n  "format": "doghunt-knowledge-0.2",',
            1,
        )
        (self.root / "catalog.json").write_text(duplicate_key, encoding="utf-8")
        self._assert_invalid("total")
        (self.root / "catalog.json").write_text("{not json", encoding="utf-8")
        self._assert_invalid("total")
        (self.root / "catalog.json").write_bytes(b"\xff\xfe")
        self._assert_invalid("total")
        (self.root / "catalog.json").unlink()
        self._assert_invalid("total")

    def test_paths_symlinks_and_missing_files_are_rejected(self):
        bad_paths = {
            "traversal": "../outside.md",
            "absolute": str((self.root / "analysis" / "x.md").resolve()),
            "backslash": "analysis\\x.md",
            "dot-segment": "analysis/./x.md",
            "wrong-root": "other/x.md",
            "wrong-suffix": "analysis/x.txt",
        }
        self.catalog["entries"]["BAS-01"] = "analysis/不存在.md"
        self._write_catalog()
        self._assert_invalid("total")
        for name, path in bad_paths.items():
            with self.subTest(name=name):
                self.catalog["entries"]["BAS-01"] = path
                self._write_catalog()
                self._assert_invalid("total")
        self.catalog["entries"]["BAS-01"] = PATHS["BAS-01"]
        self._write_catalog()

        outside = Path(self._tmp.name) / "outside"
        outside.mkdir()
        outside_doc = outside / "secret.md"
        outside_doc.write_text(make_doc("BAS-01"), encoding="utf-8")
        outside_catalog = outside / "catalog.json"
        outside_catalog.write_text(json.dumps(self.catalog, ensure_ascii=False), encoding="utf-8")

        link_file = self.root / "analysis" / "link.md"
        try:
            os.symlink(outside_doc, link_file)
        except (OSError, NotImplementedError):
            self.skipTest("symlink is unavailable")
        self.catalog["entries"]["BAS-01"] = "analysis/link.md"
        self._write_catalog()
        self._assert_invalid("total")
        self.catalog["entries"]["BAS-01"] = PATHS["BAS-01"]
        self._write_catalog()

        link_dir = self.root / "analysis" / "linkdir"
        os.symlink(outside, link_dir)
        self.catalog["entries"]["BAS-01"] = "analysis/linkdir/secret.md"
        self._write_catalog()
        self._assert_invalid("total")
        self.catalog["entries"]["BAS-01"] = PATHS["BAS-01"]
        self._write_catalog()

        catalog_path = self.root / "catalog.json"
        catalog_path.unlink()
        os.symlink(outside_catalog, catalog_path)
        self._assert_invalid("total")

        root_link = Path(self._tmp.name) / "linked-root"
        os.symlink(self.root, root_link)
        self._assert_invalid("total", root=root_link)

    def test_entry_encoding_and_raw_fingerprint(self):
        path = self.root / PATHS["BAS-01"]
        raw = self.docs["BAS-01"].encode("utf-8").replace(b"\n", b"\r\n")
        path.write_bytes(raw)
        rows = catalog.load_route("total", root=self.root)
        row = next(r for r in rows if r["id"] == "BAS-01")
        self.assertEqual(row["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertNotIn("返回知识库", row["text"])
        path.write_bytes(b"\xff\xfe")
        self._assert_invalid("total")

    def test_text_budget_is_20000_characters_with_no_partial_result(self):
        total = sum(
            len(row["text"]) for row in catalog.load_route("total", root=self.root)
        )
        with patch.object(catalog, "MAX_ROUTE_CHARS", total):
            rows = catalog.load_route("total", root=self.root)
            self.assertEqual(len(rows), 9)
        with patch.object(catalog, "MAX_ROUTE_CHARS", total - 1):
            self._assert_invalid("total")
        text = make_doc("BAS-01").replace(
            "分析 BAS-01。", "分析 BAS-01。" + "长" * 25_000
        )
        self._set_doc("BAS-01", text)
        self._assert_invalid("total")


if __name__ == "__main__":
    unittest.main()
