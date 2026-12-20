"""本地可重建的球员逐场历史索引。

原缓存 JSON 保留不动；这里把已核实的整队终场版本按原采集时间追加到 SQLite，
供离线查询每个球员在该场的分钟、编号和技术统计。读取只使用已有数据库，
数据库缺失或损坏时由调用方降级到原 JSON。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

from app.integrations import previous_box
from app.integrations.nba_report import CODES

DB_NAME = "player_history.sqlite3"
_TOP_KEYS = ("game_date", "away", "home", "team", "source", "single_source",
             "status", "url", "fetched_at")
_STAT_KEYS = ("pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "ast", "tov")
logger = logging.getLogger(__name__)


def db_path(root: Path | str | None = None) -> Path:
    base = Path(root) if root is not None else previous_box.CACHE_ROOT
    return base / DB_NAME


def _game_for_record(record: dict) -> dict | None:
    try:
        day = date.fromisoformat(record["game_date"])
        away, home, team = record["away"], record["home"], record["team"]
    except (KeyError, TypeError, ValueError):
        return None
    if (not isinstance(away, str) or not isinstance(home, str)
            or away not in CODES or home not in CODES or away == home):
        return None
    if team == away:
        venue = "away"
    elif team == home:
        venue = "home"
    else:
        return None
    return dict(day=day, away=away, home=home, venue=venue)


def _parse_stamp(text) -> datetime | None:
    if not isinstance(text, str):
        return None
    try:
        stamp = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        return None
    return stamp


def _observed_at(text: str) -> str:
    stamp = _parse_stamp(text)
    if stamp is None:
        raise ValueError("fetched_at must be a timezone-aware timestamp")
    return stamp.astimezone(timezone.utc).isoformat()


def _validated(record: dict, clock: datetime | None = None) -> dict | None:
    if not isinstance(record, dict):
        return None
    game = _game_for_record(record)
    if game is None:
        return None
    stamp = _parse_stamp(record.get("fetched_at"))
    if stamp is None:
        return None
    clock = datetime.now(timezone.utc) if clock is None else clock
    if stamp > clock:
        return None
    if not previous_box._valid(game, record, now=clock, max_age=None):
        return None
    try:
        return previous_box._clean_record(record)
    except (KeyError, TypeError):
        return None


def _payload(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _content_digest(record: dict, observed: str | None = None) -> str:
    if observed is None:
        observed = _observed_at(record["fetched_at"])
    return _digest(_payload({**record, "fetched_at": observed}))


def _version_meta(record: dict) -> tuple[str, str, str, str]:
    observed = _observed_at(record["fetched_at"])
    payload = _payload(record)
    return observed, payload, _digest(payload), _content_digest(record, observed)


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS box_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_date TEXT NOT NULL,
            away TEXT NOT NULL,
            home TEXT NOT NULL,
            venue TEXT NOT NULL,
            team TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            payload TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            UNIQUE (game_date, away, home, venue, observed_at, content_sha256)
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_box_versions_game"
        " ON box_versions (game_date, away, home, venue, observed_at)"
    )
    conn.execute("""
        CREATE TABLE IF NOT EXISTS player_games (
            version_id INTEGER NOT NULL REFERENCES box_versions(id) ON DELETE CASCADE,
            game_date TEXT NOT NULL,
            away TEXT NOT NULL,
            home TEXT NOT NULL,
            venue TEXT NOT NULL,
            team TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            player TEXT NOT NULL,
            player_id TEXT,
            minutes INTEGER NOT NULL,
            played INTEGER NOT NULL,
            pts INTEGER,
            fgm INTEGER,
            fga INTEGER,
            fg3m INTEGER,
            fg3a INTEGER,
            ftm INTEGER,
            fta INTEGER,
            ast INTEGER,
            tov INTEGER,
            PRIMARY KEY (version_id, player)
        )
    """)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_player_games_player"
        " ON player_games (player, game_date)"
    )
    conn.commit()


def _write_connection(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        _ensure_schema(conn)
    except Exception:
        conn.close()
        raise
    return conn


def _read_connection(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def _insert(conn: sqlite3.Connection, record: dict) -> bool:
    game = _game_for_record(record)
    if game is None:
        return False
    observed, payload, payload_sha, content_sha = _version_meta(record)
    with conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO box_versions"
            " (game_date, away, home, venue, team, fetched_at, observed_at,"
            " payload, payload_sha256, content_sha256)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (record["game_date"], record["away"], record["home"], game["venue"],
             record["team"], record["fetched_at"], observed, payload, payload_sha, content_sha),
        )
        if cursor.rowcount == 0:
            return False
        version_id = cursor.lastrowid
        for player in record["players"]:
            stats = player.get("stats") or {}
            conn.execute(
                "INSERT INTO player_games"
                " (version_id, game_date, away, home, venue, team, fetched_at, observed_at,"
                " player, player_id, minutes, played, pts, fgm, fga, fg3m, fg3a, ftm, fta, ast, tov)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (version_id, record["game_date"], record["away"], record["home"], game["venue"],
                 record["team"], record["fetched_at"], observed, player["player"], player.get("player_id"),
                 player["minutes"], int(player["played"]),
                 *(stats.get(key) for key in _STAT_KEYS)),
            )
    return True


def write(record: dict, root: Path | str | None = None) -> bool:
    """校验并追加一条整队版本；重复版本返回 False，存储异常交给调用方处理。"""
    cleaned = _validated(record)
    if cleaned is None:
        return False
    conn = _write_connection(db_path(root))
    try:
        return _insert(conn, cleaned)
    finally:
        conn.close()


def versions(game: dict, now: datetime, max_age=None,
             root: Path | str | None = None) -> list[dict]:
    """只读返回该场在截止时点可用且重新通过身份/白名单校验的索引版本。"""
    try:
        day = game["day"]
        game_date = day.isoformat()
        away, home, venue = game["away"], game["home"], game["venue"]
    except (KeyError, TypeError, AttributeError):
        return []
    if (not isinstance(day, date) or isinstance(day, datetime)
            or not isinstance(away, str) or not isinstance(home, str)
            or venue not in ("away", "home")):
        return []
    path = db_path(root)
    if not path.is_file():
        return []
    try:
        conn = _read_connection(path)
        try:
            rows = conn.execute(
                "SELECT game_date, away, home, venue, team, fetched_at, observed_at,"
                " payload, payload_sha256, content_sha256 FROM box_versions"
                " WHERE game_date = ? AND away = ? AND home = ? AND venue = ? ORDER BY id",
                (game_date, away, home, venue),
            ).fetchall()
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ValueError) as exc:
        logger.warning("球员历史库读取失败，忽略本地索引 %s", type(exc).__name__)
        return []
    result = []
    for row in rows:
        try:
            (row_date, row_away, row_home, row_venue, row_team, row_fetched,
             row_observed, payload, row_payload_sha, row_content_sha) = row
            if not isinstance(payload, str) or _digest(payload) != row_payload_sha:
                continue
            record = json.loads(payload)
            if not isinstance(record, dict):
                continue
            if not previous_box._valid(game, record, now=now, max_age=max_age):
                continue
            cleaned = previous_box._clean_record(record)
            record_game = _game_for_record(cleaned)
            if record_game is None or payload != _payload(cleaned):
                continue
            observed = _observed_at(cleaned["fetched_at"])
            columns = (row_date, row_away, row_home, row_venue, row_team,
                       row_fetched, row_observed)
            expected = (cleaned["game_date"], cleaned["away"], cleaned["home"],
                        record_game["venue"], cleaned["team"], cleaned["fetched_at"], observed)
            if columns != expected:
                continue
            if _content_digest(cleaned, observed) != row_content_sha:
                continue
            result.append(cleaned)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return result


def _scan(root: Path) -> dict:
    try:
        files = sorted(root.rglob("*.json")) if root.is_dir() else []
    except OSError:
        files = []
    entries, invalid = [], 0
    for path in files:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            invalid += 1
            continue
        cleaned = _validated(record)
        if cleaned is None:
            invalid += 1
            continue
        game = _game_for_record(cleaned)
        if game is None:
            invalid += 1
            continue
        try:
            observed, _payload_value, _payload_sha, content_sha = _version_meta(cleaned)
        except (KeyError, TypeError, ValueError):
            invalid += 1
            continue
        key = (cleaned["game_date"], cleaned["away"], cleaned["home"], game["venue"],
               observed, content_sha)
        entries.append((key, cleaned))
    return dict(files=files, entries=entries, valid_files=len(entries), invalid_files=invalid)


def _read_db_info(path: Path) -> dict:
    info = dict(database_exists=path.is_file(), db_versions=0, db_player_rows=0,
                keys=set(), db_error=None)
    if not info["database_exists"]:
        return info
    try:
        conn = _read_connection(path)
        try:
            info["db_versions"] = conn.execute("SELECT COUNT(*) FROM box_versions").fetchone()[0]
            info["db_player_rows"] = conn.execute("SELECT COUNT(*) FROM player_games").fetchone()[0]
            info["keys"] = set(conn.execute(
                "SELECT game_date, away, home, venue, observed_at, content_sha256 FROM box_versions"
            ).fetchall())
        finally:
            conn.close()
    except (sqlite3.Error, OSError, ValueError) as exc:
        info["db_error"] = f"{type(exc).__name__}: {exc}"
        info["db_versions"] = 0
        info["db_player_rows"] = 0
        info["keys"] = set()
    return info


def inventory(root: Path | str | None = None) -> dict:
    """只读盘点缓存 JSON 与现有数据库；绝不创建或修改数据库。"""
    base = Path(root) if root is not None else previous_box.CACHE_ROOT
    scan = _scan(base)
    path = db_path(base)
    info = _read_db_info(path)
    keys = {entry[0] for entry in scan["entries"]}
    return {
        "mode": "inventory",
        "readonly": True,
        "cache_root": str(base),
        "database": str(path),
        "database_exists": info["database_exists"],
        "cache_files": len(scan["files"]),
        "valid_files": scan["valid_files"],
        "invalid_files": scan["invalid_files"],
        "unique_valid_versions": len(keys),
        "pending_versions": None if info["db_error"] else len(keys - info["keys"]),
        "db_versions": info["db_versions"],
        "db_player_rows": info["db_player_rows"],
        "db_error": info["db_error"],
    }


def apply(root: Path | str | None = None) -> dict:
    """离线幂等导入原缓存中的有效整队版本，不改写 JSON，不访问网络。"""
    base = Path(root) if root is not None else previous_box.CACHE_ROOT
    scan = _scan(base)
    path = db_path(base)
    report = {
        "mode": "apply",
        "readonly": False,
        "cache_root": str(base),
        "database": str(path),
        "cache_files": len(scan["files"]),
        "valid_files": scan["valid_files"],
        "invalid_files": scan["invalid_files"],
        "inserted_versions": 0,
        "duplicate_versions": 0,
        "errors": 0,
        "db_versions": 0,
        "db_player_rows": 0,
        "db_error": None,
    }
    if scan["entries"]:
        conn = None
        try:
            conn = _write_connection(path)
            for _, cleaned in scan["entries"]:
                try:
                    inserted = _insert(conn, cleaned)
                except sqlite3.Error as exc:
                    report["errors"] += 1
                    report["db_error"] = f"{type(exc).__name__}: {exc}"
                    break
                report["inserted_versions" if inserted else "duplicate_versions"] += 1
        except (sqlite3.Error, OSError) as exc:
            report["errors"] += 1
            report["db_error"] = f"{type(exc).__name__}: {exc}"
        finally:
            if conn is not None:
                conn.close()
    info = _read_db_info(path)
    report["db_versions"] = info["db_versions"]
    report["db_player_rows"] = info["db_player_rows"]
    if info["db_error"] and report["db_error"] is None:
        report["db_error"] = info["db_error"]
        report["errors"] += 1
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="本地球员逐场历史库：默认只读盘点；--apply 离线幂等导入，不访问网络。")
    parser.add_argument("--apply", action="store_true",
                        help="将缓存目录中校验通过的 JSON 整队版本幂等写入 SQLite，不改写 JSON。")
    parser.add_argument("--root", type=Path, default=None,
                        help="可选缓存目录；默认使用 previous_box.CACHE_ROOT。")
    args = parser.parse_args(argv)
    report = apply(args.root) if args.apply else inventory(args.root)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    if args.apply and (report["db_error"] is not None or report["errors"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
