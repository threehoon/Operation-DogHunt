"""每日自动预测的后台循环。仅在 FORECAST_DAILY_AUTO=true 时启动。"""
from __future__ import annotations

import asyncio
from contextlib import suppress
from contextvars import Context
import logging

from app.core.config import Settings
from app.services.forecast import daily_auto

logger = logging.getLogger(__name__)


class ForecastDailyJob:
    """按固定间隔在线程里执行 tick，避免取数与同步数据库阻塞事件循环。"""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.task: asyncio.Task | None = None
        self.stopping = False
        self._wake: asyncio.Event | None = None

    def start(self) -> None:
        if not self.settings.forecast_daily_auto:
            return
        if self.task is not None:
            return
        self.stopping = False
        self._wake = asyncio.Event()
        self.task = asyncio.create_task(self._loop(), context=Context(), name="forecast-daily")

    async def _loop(self) -> None:
        daily_auto.set_scheduler_running(True)
        try:
            while not self.stopping:
                try:
                    await asyncio.to_thread(daily_auto.tick_once, self.settings)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # 循环不能因单次 tick 失败退出
                    logger.warning("forecast_daily.tick failed (%s)", type(exc).__name__)
                if self.stopping:
                    break
                assert self._wake is not None
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self.settings.forecast_daily_interval_seconds)
                    self._wake.clear()
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            pass
        finally:
            daily_auto.set_scheduler_running(False)

    async def close(self) -> None:
        self.stopping = True
        if self._wake is not None:
            self._wake.set()
        task, self.task = self.task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        finished = await asyncio.to_thread(daily_auto.shutdown)
        if not finished:
            logger.warning("forecast_daily.shutdown timeout; in-flight work still pending")
