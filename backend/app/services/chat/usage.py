"""聊天用量与成本：从归档里统计最近的回答，给统计页一个真实面板。

数据来源只有 `data/traces/*.json`：每份归档带 `meta`（本轮耗时、首字延迟、工具调用）、
`usage`（输入输出 token）和 `outcome`。老归档没有 `meta` 时用 `started_at`/`ended_at` 兜底算总耗时。

成本只在配置了每百万 token 价格时折算：任一侧配了价就按各自单价算（没配的那侧按 0），两侧都没配返回 None，
页面显示 token 而不是假的钱数。窗口按「最近 50 次已完成的回答」计，中途断连的记录不占名额。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from app.core import applog

logger = logging.getLogger(__name__)

# 面板只看最近这些已完成的回答：窗口太长会和校准一样被归档轮转悄悄改变口径。
WINDOW = 50


def _ordered(trace_dir: Path) -> list[Path]:
    """归档按写入时间从新到旧；读不到时间的（正在被轮转、刚被删）直接跳过。"""
    try:
        items = [path for path in trace_dir.glob("*.json") if path.is_file()]
    except OSError:
        return []
    stamped = []
    for path in items:
        try:
            stamped.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return [path for _, path in sorted(stamped, reverse=True)]


def _seconds(started: object, ended: object) -> int | None:
    """用归档里的开始/结束时间兜底算总耗时（老归档没有 meta）。"""
    if not isinstance(started, str) or not isinstance(ended, str):
        return None
    try:
        delta = datetime.fromisoformat(ended) - datetime.fromisoformat(started)
    except ValueError:
        return None
    return max(0, int(delta.total_seconds() * 1000))


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _int(value: object, fallback: int | None = None) -> int | None:
    return value if isinstance(value, int) else fallback


def _row(record: dict) -> dict | None:
    """一条归档里面板要用的字段；连回答都没有（中途断连）的记录不计入延迟平均。"""
    if record.get("outcome") != "done":
        return None
    meta = _dict(record.get("meta"))
    usage = _dict(record.get("usage"))
    elapsed = _int(meta.get("elapsed_ms"))
    if elapsed is None:
        elapsed = _seconds(record.get("started_at"), record.get("ended_at"))
    return {
        "elapsed_ms": elapsed,
        "first_token_ms": _int(meta.get("first_token_ms")),
        "input_tokens": _int(usage.get("input_tokens"), 0),
        "output_tokens": _int(usage.get("output_tokens"), 0),
        "tools": [item["name"] for item in _dict_list(meta.get("tool_calls")) if isinstance(item.get("name"), str)],
    }


def _dict_list(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _average(values: list[int]) -> int | None:
    return round(sum(values) / len(values)) if values else None


def report(trace_dir: Path | None = None, *, input_price: float = 0.0, output_price: float = 0.0) -> dict:
    """最近若干次回答的数量、延迟、token、工具使用与（可选）成本。"""
    directory = Path(trace_dir) if trace_dir is not None else applog.trace_dir()
    rows: list[dict] = []
    unreadable = 0
    # 窗口按「已完成的回答」数，不是按文件数：断连的归档不占名额，否则一次连挂就会少算一次真回答。
    for path in _ordered(directory):
        if len(rows) >= WINDOW:
            break
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            unreadable += 1
            continue
        row = _row(record) if isinstance(record, dict) else None
        if row is not None:
            rows.append(row)
    elapsed = [row["elapsed_ms"] for row in rows if isinstance(row["elapsed_ms"], int)]
    first = [row["first_token_ms"] for row in rows if isinstance(row["first_token_ms"], int)]
    inputs = sum(row["input_tokens"] for row in rows)
    outputs = sum(row["output_tokens"] for row in rows)
    tools: dict[str, int] = {}
    for row in rows:
        for name in row["tools"]:
            tools[name] = tools.get(name, 0) + 1
    cost = None
    if input_price > 0 or output_price > 0:
        cost = round((inputs * input_price + outputs * output_price) / 1_000_000, 6)
    return {
        "window": WINDOW,
        "answered": len(rows),
        "unreadable": unreadable,
        "elapsed_ms": {"average": _average(elapsed), "max": max(elapsed) if elapsed else None},
        "first_token_ms": {"average": _average(first)},
        "tokens": {"input": inputs, "output": outputs},
        "tool_calls": {"total": sum(tools.values()), "by_name": dict(sorted(tools.items(), key=lambda item: -item[1]))},
        "cost": None if cost is None else {
            "input_per_million": input_price, "output_per_million": output_price, "total": cost,
        },
    }
