"""球员逐场历史库：隔离样例验证版本、截止时间、校验和离线补录。"""
import _isolation  # noqa: F401
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from app.integrations import player_history as history
from app.integrations import previous_box as box
from app.integrations.nba_report import TEAM_BY_ABBR

DAL, BKN = (TEAM_BY_ABBR[c] for c in ("DAL", "BKN"))
OLD_PLAYER = dict(player="Kyrie Irving", minutes=20, played=True)
STATS = dict(pts=17, fgm=6, fga=12, fg3m=1, fg3a=4, ftm=4, fta=5, ast=3, tov=1)
FULL_PLAYER = dict(player="Kyrie Irving", minutes=24, played=True, player_id="123", stats=STATS)
TEAMMATE = dict(player="Andrew Nembhard", minutes=18, played=True, player_id="456",
                stats=dict(pts=8, fgm=3, fga=7, fg3m=1, fg3a=3, ftm=1, fta=2, ast=5, tov=1))


def record(day, stamp, players, **changes):
    base = dict(game_date=day.isoformat(), away=DAL, home=BKN, team=DAL,
                source="CBS Sports", single_source=True, status="matched",
                url=box.box_url(day, DAL, BKN), fetched_at=stamp.isoformat(), players=players)
    base.update(changes)
    return base


def game_for(day):
    return dict(day=day, away=DAL, home=BKN, venue="away")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class PlayerHistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(box, "CACHE_ROOT", self.root))
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.day = (self.now - timedelta(days=1)).date()
        self.T1 = self.now - timedelta(hours=2)
        self.T2 = self.now - timedelta(minutes=10)
        self.T3 = self.now - timedelta(minutes=2)
        self.T4 = self.now - timedelta(seconds=30)
        self.game = game_for(self.day)

    def save_json(self, game, rec, name):
        folder = box._folder(game)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(json.dumps(rec), encoding="utf-8")

    def insert_raw_version(self, rec, payload=None):
        cleaned = box._clean_record(rec)
        observed = datetime.fromisoformat(rec["fetched_at"]).astimezone(timezone.utc).isoformat()
        body = canonical(cleaned)
        stored_payload = body if payload is None else payload
        conn = sqlite3.connect(history.db_path())
        try:
            conn.execute(
                "INSERT INTO box_versions (game_date, away, home, venue, team, fetched_at,"
                " observed_at, payload, payload_sha256, content_sha256)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (cleaned["game_date"], cleaned["away"], cleaned["home"], self.game["venue"],
                 cleaned["team"], cleaned["fetched_at"], observed, stored_payload,
                 digest(stored_payload), digest(canonical(dict(cleaned, fetched_at=observed)))))
            conn.commit()
        finally:
            conn.close()

    def test_remember_preserves_json_and_indexes_queryable_whole_team_record(self):
        rec = record(self.day, self.T1, [FULL_PLAYER, TEAMMATE])
        box.remember(self.game, rec)
        files = list(self.root.rglob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text(encoding="utf-8")), rec)
        self.assertTrue(history.db_path().is_file())
        self.assertEqual(box.historical(self.game, self.T1), rec)
        self.assertEqual(history.versions(self.game, self.T1), [rec])
        conn = sqlite3.connect(history.db_path())
        try:
            versions = conn.execute(
                "SELECT game_date, away, home, venue, team, fetched_at, payload FROM box_versions").fetchall()
            players = conn.execute(
                "SELECT player, player_id, minutes, played, pts, fgm, fga, fg3m, fg3a, ftm, fta, ast, tov"
                " FROM player_games ORDER BY player").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(versions), 1)
        self.assertEqual(versions[0][:6], (self.day.isoformat(), DAL, BKN, "away", DAL,
                                           self.T1.isoformat()))
        self.assertEqual(json.loads(versions[0][6]), rec)
        self.assertEqual(players, [
            ("Andrew Nembhard", "456", 18, 1, 8, 3, 7, 1, 3, 1, 2, 5, 1),
            ("Kyrie Irving", "123", 24, 1, 17, 6, 12, 1, 4, 4, 5, 3, 1),
        ])

    def test_correction_appends_versions_and_cutoff_selects_latest_whole_record(self):
        v1 = record(self.day, self.T1, [OLD_PLAYER])
        v2 = record(self.day, self.T2, [FULL_PLAYER])
        box.remember(self.game, v1)
        box.remember(self.game, v2)
        self.assertIsNone(box.historical(self.game, self.T1 - timedelta(seconds=1)))
        self.assertEqual(box.historical(self.game, self.T1), v1)
        self.assertEqual(box.historical(self.game, self.T1 + timedelta(seconds=1)), v1)
        self.assertEqual(box.historical(self.game, self.T2), v2)
        self.assertEqual(len(list(self.root.rglob("*.json"))), 2)
        conn = sqlite3.connect(history.db_path())
        try:
            versions = conn.execute("SELECT fetched_at FROM box_versions ORDER BY id").fetchall()
            players = conn.execute(
                "SELECT fetched_at, player, player_id, minutes, played, pts, ast"
                " FROM player_games ORDER BY fetched_at").fetchall()
        finally:
            conn.close()
        self.assertEqual(versions, [(self.T1.isoformat(),), (self.T2.isoformat(),)])
        self.assertEqual(players, [
            (self.T1.isoformat(), "Kyrie Irving", None, 20, 1, None, None),
            (self.T2.isoformat(), "Kyrie Irving", "123", 24, 1, 17, 3),
        ])

    def test_newer_json_candidate_beats_stale_database(self):
        old = record(self.day, self.T1, [OLD_PLAYER])
        box.remember(self.game, old)
        newer = record(self.day, self.T2, [FULL_PLAYER])
        self.save_json(self.game, newer, "newer.json")
        self.assertEqual(box.historical(self.game, self.T2), newer)
        self.assertEqual(history.versions(self.game, self.T2), [old])

    def test_database_only_versions_preserve_old_minutes_and_respect_cutoffs(self):
        rec = record(self.day, self.T1, [OLD_PLAYER])
        self.assertTrue(history.write(rec))
        self.assertFalse(list(self.root.rglob("*.json")))
        self.assertIsNone(box.historical(self.game, self.T1 - timedelta(seconds=1)))
        self.assertEqual(box.historical(self.game, self.T1), rec)
        now = datetime.now(timezone.utc)
        old_time = now - timedelta(hours=25)
        old_day = now.date() - timedelta(days=3)
        old_game = game_for(old_day)
        stale = record(old_day, old_time, [OLD_PLAYER])
        self.assertTrue(history.write(stale))
        live_result = dict(stale, fetched_at=now.isoformat())
        with patch.object(box, "_live_fetch", return_value=live_result) as live:
            self.assertEqual(box.historical(old_game, now), stale)
            result = box.fetch(old_game)
            live.assert_called_once()
            self.assertEqual(result, live_result)
        recent_time = now - timedelta(hours=2)
        recent_day = now.date() - timedelta(days=2)
        recent_game = game_for(recent_day)
        recent = record(recent_day, recent_time, [FULL_PLAYER])
        self.assertTrue(history.write(recent))
        with patch.object(box, "_live_fetch", side_effect=AssertionError("24h 内不应联网")) as live:
            self.assertEqual(box.fetch(recent_game), dict(recent, cached=True))
            live.assert_not_called()

    def test_missing_or_corrupt_database_degrades_readonly_to_json(self):
        self.assertIsNone(box.historical(self.game, self.T1))
        self.assertEqual(history.versions(self.game, self.T1), [])
        self.assertFalse(history.db_path().exists())
        rec = record(self.day, self.T1, [FULL_PLAYER])
        self.save_json(self.game, rec, "cache.json")
        history.db_path().write_bytes(b"not a sqlite database")
        with patch.object(box, "_live_fetch", side_effect=AssertionError("不应联网")):
            self.assertEqual(box.historical(self.game, self.T1), rec)
            self.assertEqual(box.fetch(self.game), dict(rec, cached=True))
        self.assertEqual(history.versions(self.game, self.T1), [])
        report = history.inventory()
        self.assertTrue(report["database_exists"])
        self.assertIsNotNone(report["db_error"])
        self.assertEqual(report["valid_files"], 1)
        self.assertIsNone(report["pending_versions"])

    def test_database_payload_is_revalidated_on_read(self):
        good = record(self.day, self.T1, [OLD_PLAYER])
        self.assertTrue(history.write(good))
        bad_stats = record(self.day, self.T2, [dict(FULL_PLAYER, stats=dict(STATS, pts=99))])
        self.insert_raw_version(bad_stats)
        self.assertEqual(box.historical(self.game, self.T2), good)
        bad_team = record(self.day, self.T3, [FULL_PLAYER], team=BKN)
        self.insert_raw_version(bad_team)
        self.assertEqual(box.historical(self.game, self.T3), good)
        dirty = record(self.day, self.T4, [dict(FULL_PLAYER, note="drop")], raw_page="<html>")
        self.insert_raw_version(dirty, payload=canonical(dirty))
        self.assertEqual(box.historical(self.game, self.T4), good)

    def test_json_cache_extra_fields_are_stripped_after_validation(self):
        dirty = record(self.day, self.T2, [dict(FULL_PLAYER, note="drop")], raw_page="<html>")
        self.save_json(self.game, dirty, "dirty.json")
        expected = record(self.day, self.T2, [FULL_PLAYER])
        self.assertEqual(box.historical(self.game, self.T2), expected)
        self.assertNotIn("raw_page", box.historical(self.game, self.T2))
        self.assertNotIn("note", box.historical(self.game, self.T2)["players"][0])

    def test_timezone_equivalent_duplicate_is_idempotent_and_keeps_first_timestamp(self):
        shifted = self.T2.astimezone(timezone(timedelta(hours=8)))
        first = record(self.day, self.T2, [FULL_PLAYER],
                       fetched_at=self.T2.isoformat().replace("+00:00", "Z"))
        second = record(self.day, shifted, [FULL_PLAYER])
        self.assertNotEqual(first["fetched_at"], second["fetched_at"])
        self.assertTrue(history.write(first))
        self.assertFalse(history.write(second))
        conn = sqlite3.connect(history.db_path())
        try:
            rows = conn.execute("SELECT fetched_at, observed_at FROM box_versions").fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [(first["fetched_at"], self.T2.isoformat())])
        self.assertEqual(history.versions(self.game, self.T2), [first])
        self.assertEqual(box.historical(self.game, self.T2), first)

    def test_future_records_are_not_valid_for_import_or_inventory(self):
        future = datetime.now(timezone.utc) + timedelta(days=2)
        future_rec = record(self.day, future, [FULL_PLAYER])
        self.assertFalse(history.write(future_rec))
        self.assertFalse(history.db_path().exists())
        self.save_json(self.game, future_rec, "future.json")
        report = history.inventory()
        self.assertFalse(report["database_exists"])
        self.assertEqual((report["cache_files"], report["valid_files"], report["invalid_files"],
                          report["pending_versions"]), (1, 0, 1, 0))
        applied = history.apply()
        self.assertEqual((applied["valid_files"], applied["invalid_files"],
                          applied["inserted_versions"], applied["errors"]), (0, 1, 0, 0))
        self.assertFalse(history.db_path().exists())

    def test_metadata_fetched_at_mismatch_is_ignored(self):
        good = record(self.day, self.T1, [OLD_PLAYER])
        self.assertTrue(history.write(good))
        v2 = record(self.day, self.T2, [FULL_PLAYER])
        self.assertTrue(history.write(v2))
        conn = sqlite3.connect(history.db_path())
        try:
            conn.execute("UPDATE box_versions SET fetched_at = ? WHERE fetched_at = ?",
                         (self.T3.isoformat(), v2["fetched_at"]))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(box.historical(self.game, self.T2), good)
        self.assertEqual(box.historical(self.game, self.T3), good)

    def test_payload_time_edit_even_with_recomputed_digests_is_ignored_until_metadata_agrees(self):
        good = record(self.day, self.T1, [OLD_PLAYER])
        self.assertTrue(history.write(good))
        v2 = record(self.day, self.T2, [FULL_PLAYER])
        self.assertTrue(history.write(v2))
        changed = dict(v2, fetched_at=self.T3.isoformat())
        changed_payload = canonical(changed)
        changed_observed = self.T3.isoformat()
        conn = sqlite3.connect(history.db_path())
        try:
            conn.execute(
                "UPDATE box_versions SET payload = ?, payload_sha256 = ?, content_sha256 = ?"
                " WHERE fetched_at = ?",
                (changed_payload, digest(changed_payload),
                 digest(canonical(dict(changed, fetched_at=changed_observed))), v2["fetched_at"]))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(box.historical(self.game, self.T2), good)
        self.assertEqual(box.historical(self.game, self.T3), good)

    def test_body_or_content_digest_mismatch_is_ignored(self):
        good = record(self.day, self.T1, [OLD_PLAYER])
        self.assertTrue(history.write(good))
        v2 = record(self.day, self.T2, [FULL_PLAYER])
        self.assertTrue(history.write(v2))
        cleaned = box._clean_record(v2)
        expected_content = digest(canonical(dict(cleaned, fetched_at=self.T2.isoformat())))
        conn = sqlite3.connect(history.db_path())
        try:
            conn.execute("UPDATE box_versions SET content_sha256 = ? WHERE fetched_at = ?",
                         ("0" * 64, v2["fetched_at"]))
            conn.commit()
            self.assertEqual(box.historical(self.game, self.T2), good)
            conn.execute("UPDATE box_versions SET content_sha256 = ?, payload_sha256 = ?"
                         " WHERE fetched_at = ?",
                         (expected_content, "0" * 64, v2["fetched_at"]))
            conn.commit()
            self.assertEqual(box.historical(self.game, self.T2), good)
        finally:
            conn.close()

    def test_database_write_failure_does_not_affect_original_flow(self):
        rec = record(self.day, self.T1, [FULL_PLAYER])
        with patch.object(history, "write", side_effect=RuntimeError("disk full")):
            box.remember(self.game, rec)
        files = list(self.root.rglob("*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text(encoding="utf-8")), rec)
        self.assertFalse(history.db_path().exists())
        self.assertEqual(box.historical(self.game, self.T1), rec)

    def test_same_timestamp_conflict_disables_latest_version_but_identical_duplicates_agree(self):
        v1 = record(self.day, self.T1, [OLD_PLAYER])
        v2 = record(self.day, self.T2, [FULL_PLAYER])
        box.remember(self.game, v1)
        box.remember(self.game, v2)
        self.save_json(self.game, v2, "duplicate.json")
        self.assertEqual(box.historical(self.game, self.T2), v2)
        other = record(self.day, self.T2, [dict(FULL_PLAYER, minutes=25)])
        self.save_json(self.game, other, "conflict.json")
        self.assertEqual(box.historical(self.game, self.T1), v1)
        self.assertIsNone(box.historical(self.game, self.T2))
        self.assertIsNone(box.historical(self.game, self.T2 + timedelta(hours=1)))

    def test_cli_inventory_is_readonly_and_apply_is_idempotent_offline(self):
        v1 = record(self.day, self.T1, [OLD_PLAYER])
        v2 = record(self.day, self.T2, [FULL_PLAYER])
        self.save_json(self.game, v1, "one.json")
        shifted_v1 = record(self.day, self.T1.astimezone(timezone(timedelta(hours=8))), [OLD_PLAYER])
        self.save_json(self.game, shifted_v1, "one-shifted.json")
        self.save_json(self.game, v2, "two.json")
        folder = box._folder(self.game)
        (folder / "broken.json").write_text("{", encoding="utf-8")
        original = {p.name: p.read_bytes() for p in folder.glob("*.json")}
        backend = Path(__file__).resolve().parents[1]

        def cli(*args):
            return subprocess.run(
                [sys.executable, "-m", "app.integrations.player_history",
                 "--root", str(self.root), *args],
                cwd=backend, capture_output=True, text=True, timeout=30)

        first = cli()
        self.assertEqual(first.returncode, 0, first.stderr)
        report = json.loads(first.stdout)
        self.assertEqual(report["mode"], "inventory")
        self.assertIs(report["readonly"], True)
        self.assertIs(report["database_exists"], False)
        self.assertEqual((report["cache_files"], report["valid_files"], report["invalid_files"]), (4, 3, 1))
        self.assertEqual((report["unique_valid_versions"], report["pending_versions"]), (2, 2))
        self.assertEqual((report["db_versions"], report["db_player_rows"], report["db_error"]), (0, 0, None))
        self.assertFalse(history.db_path().exists())

        applied = cli("--apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        report = json.loads(applied.stdout)
        self.assertEqual(report["mode"], "apply")
        self.assertEqual((report["cache_files"], report["valid_files"], report["invalid_files"]), (4, 3, 1))
        self.assertEqual((report["inserted_versions"], report["duplicate_versions"], report["errors"]),
                         (2, 1, 0))
        self.assertEqual((report["db_versions"], report["db_player_rows"], report["db_error"]),
                         (2, 2, None))
        self.assertTrue(history.db_path().is_file())
        self.assertEqual({p.name: p.read_bytes() for p in folder.glob("*.json")}, original)

        again = cli("--apply")
        self.assertEqual(again.returncode, 0, again.stderr)
        report = json.loads(again.stdout)
        self.assertEqual((report["inserted_versions"], report["duplicate_versions"], report["errors"]),
                         (0, 3, 0))
        self.assertEqual((report["db_versions"], report["db_player_rows"]), (2, 2))
        self.assertEqual(box.historical(self.game, self.T2), v2)


if __name__ == "__main__":
    unittest.main()
