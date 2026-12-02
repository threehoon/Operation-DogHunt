"""按会话串行：同一段对话一次只跑一条回答，不同对话互不阻塞。

为什么不是一把全局锁：模型一次回答可能几十秒，全局锁会让两个人同时用时
第二个人直接收到 429——这跟「同一段对话不能并发改同一份钉住快照」是两件事。
所以占用按会话编号分：同一条对话的第二次请求仍然秒回 429（前端本就不该发），
换了对话就各自跑各自的。

这里不用 asyncio.Lock，而是记一个「正在跑」的集合：既然不允许排队，就没有等待者，
集合的增删在事件循环里天然是原子的，也不会留下 woken-up 状态要清理。
进程内状态，重启即清空。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

# 没有会话编号的请求（直接调接口、前端还没生成编号）不占用名额：
# 它们之间没有钉住的快照要保护，串行只会互相拖慢。
ANONYMOUS = ""

BUSY_MESSAGE = "这段对话的上一条回答还没结束，请等它完成，或点「新对话」再问。"


class Busy(RuntimeError):
    """同一段对话上一条回答还没结束。"""


class Gates:
    def __init__(self) -> None:
        self._busy: set[str] = set()

    def busy(self, key: str) -> bool:
        return key != ANONYMOUS and key in self._busy

    def any_busy(self) -> bool:
        return bool(self._busy)

    @contextmanager
    def hold(self, key: str) -> Iterator[None]:
        """占用这段对话；已被占用时抛 Busy，不排队。

        排队会让网页一直等一个可能很久的回答，而且取消时还要处理等待者，
        不如让前端拿到明确错误：同一条对话就是不能并发问。
        """
        if key == ANONYMOUS:
            yield
            return
        if key in self._busy:
            raise Busy(BUSY_MESSAGE)
        self._busy.add(key)
        try:
            yield
        finally:
            self._busy.discard(key)

    def clear(self) -> None:
        self._busy.clear()

    def __len__(self) -> int:
        return len(self._busy)


_GATES = Gates()


def gates() -> Gates:
    return _GATES


def key_of(session_id: str | None) -> str:
    return session_id or ANONYMOUS
