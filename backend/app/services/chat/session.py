"""会话层：把一份快照钉在一段对话上。

追问期间盘口会变，不钉住就会出现「同一场前后两次分析用了不同快照却不说明」。
钉住之后，一次对话里始终用同一份快照；确实需要新数据时由用户开始新对话，
而不是让模型悄悄换数字。

只钉选场会话：没选场时快照是按问题里的球队裁剪过的，换队追问必须重新取数，
否则会把上一队的比赛当成这一场的资料。
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field

TTL_SECONDS = 30 * 60
MAX_SESSIONS = 32


def fingerprint(payload: dict) -> str:
    """快照指纹：同样的数据永远得到同样的值，用来在日志和提示里指认同一次快照。"""
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()[:12]


def detail(payload: dict) -> str:
    events = payload.get("events")
    count = len(events) if isinstance(events, list) else 0
    fetched = payload.get("fetched_at") or "未取到时间"
    return f"盘口快照 {fetched}（{count} 场）"


@dataclass
class Pin:
    """一段对话钉住的快照，以及它已经产出过几轮回答。"""

    session_id: str
    payload: dict
    ref: str
    detail: str
    selection: dict | None
    # 组装这份快照时的来源时间戳与统计，追问轮直接沿用，日志才不会因为「没重读」全变成 None。
    sources: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    turns: int = 0
    created_at: float = 0.0
    last_used: float = 0.0

    @property
    def reused(self) -> bool:
        return self.turns >= 1


def pin_from(session_id: str, payload: dict, selection: dict | None,
             sources: dict | None = None, stats: dict | None = None) -> Pin:
    return Pin(session_id=session_id, payload=payload, ref=fingerprint(payload),
               detail=detail(payload), selection=selection,
               sources=dict(sources or {}), stats=dict(stats or {}))


def block(pin: Pin) -> str:
    """已经有回答的会话才需要交代：快照是钉住的，改结论必须指出改的是哪一条。"""
    if not pin.reused:
        return ""
    return f"""<session>
这段对话从第 1 轮起钉住同一份快照：{pin.detail}（指纹 {pin.ref}），本次是第 {pin.turns + 1} 轮。
即使本地数据已经更新，也继续用这份快照，不要自行换成新数字。
如果这次回答要改动上一轮的结论，先说清楚改的是哪一条（倾向 / 把握档位 / 预计范围 / 因素权重），
再说新增了什么依据；没有新依据就保持原结论。
确实需要最新盘口时，直接说明需要新快照，由用户开始新对话，不要假设新数字。
</session>
"""


class Sessions:
    """进程内的会话表：有上限、会过期，重启即清空（会话本来就是易失的）。

    过期有两条线：闲置超过 ttl，或者创建后已超过 ttl（快照不因为一直被追问就无限活下去）。
    轮次只由 answer() 推进，只统计真正产出过回答的轮次。
    """

    def __init__(self, ttl: float = TTL_SECONDS, limit: int = MAX_SESSIONS,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl
        self._limit = limit
        self._clock = clock
        self._items: dict[str, Pin] = {}

    def get(self, session_id: str) -> Pin | None:
        pin = self._items.get(session_id)
        if pin is None:
            return None
        now = self._clock()
        if now - pin.last_used > self._ttl or now - pin.created_at > self._ttl:
            self._items.pop(session_id, None)
            return None
        return pin

    def hit(self, session_id: str) -> Pin | None:
        """命中只刷新使用时间；轮次要等这一轮真的回答完才推进。"""
        pin = self.get(session_id)
        if pin is not None:
            pin.last_used = self._clock()
        return pin

    def answer(self, session_id: str) -> None:
        """一轮回答真正产出后推进轮次：失败或断连的那一轮不算，重试仍是同一轮。"""
        pin = self._items.get(session_id)
        if pin is not None:
            pin.turns += 1
            pin.last_used = self._clock()

    def put(self, pin: Pin) -> None:
        now = self._clock()
        pin.created_at = pin.created_at or now
        pin.last_used = now
        self._items[pin.session_id] = pin
        while len(self._items) > self._limit:
            oldest = min(self._items.values(), key=lambda item: item.last_used)
            self._items.pop(oldest.session_id, None)

    def drop(self, session_id: str) -> None:
        self._items.pop(session_id, None)

    def clear(self) -> None:
        self._items.clear()

    def __len__(self) -> int:
        return len(self._items)


_STORE = Sessions()


def store() -> Sessions:
    return _STORE
