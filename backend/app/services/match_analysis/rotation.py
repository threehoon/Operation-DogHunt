"""按球员赛季场均出场时间给待核出场状态分级，只放行角色球员。

DunkAPI 伤病名单的 player_id 与 CBS 球员历史库的编号不同源，不能用编号直接关联。
这里只接受规范化后完全相同的姓名、且历史库里只有一名同名球员，任何缺失、同名
歧义、未出场样本或读取失败都返回 None，由调用方保持原来的阻断。
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from functools import lru_cache
from pathlib import Path

from app.integrations import player_history

# 赛季场均达到此值视为主力或主要轮换，出场待定仍阻断。
ROTATION_MINUTES = 20.0


def normalize_name(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", text)


@lru_cache(maxsize=4)
def _index(path: str, mtime: float) -> dict[str, float | None]:
    result: dict[str, float | None] = {}
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        rows = connection.execute(
            "select player, avg(minutes) from player_games where played = 1 group by player_id"
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        connection.close()
    for name, minutes in rows:
        key = normalize_name(name or "")
        if not key or minutes is None:
            continue
        if key in result:
            result[key] = None  # 同名多号，无法确认是哪名球员。
        else:
            result[key] = float(minutes)
    return result


def build_index(root: Path | str | None = None) -> dict[str, float | None]:
    """把当前球员历史的分钟索引固化成可随快照保存的普通字典。

    固定批次回放必须与当前数据库状态无关，因此采集时把这份索引写进批次输入，
    回放时只读快照，不再查询可变的 SQLite 文件。"""
    path = player_history.db_path(root)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    return dict(sorted(_index(str(path), mtime).items()))


def season_minutes(player: str, root: Path | str | None = None) -> float | None:
    """返回唯一匹配球员的赛季场均分钟；无法唯一确认时返回 None。"""
    path = player_history.db_path(root)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    return _index(str(path), mtime).get(normalize_name(player or ""))


def is_minor(pending: dict, index: dict | None = None, root: Path | str | None = None) -> float | None:
    """出场待核但属于低出场时间角色球员时返回其场均分钟，否则 None。

    index 为快照索引时只读它；为 None 时按实时数据库查询。"""
    if pending.get("status") == "Out":
        return None
    if index is not None:
        minutes = index.get(normalize_name(pending.get("player") or ""))
    else:
        minutes = season_minutes(pending.get("player") or "", root)
    if minutes is None or minutes >= ROTATION_MINUTES:
        return None
    return minutes
