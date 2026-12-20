"""全场让分试点：只读台账/校准，加上网页侧的记清单、锁定、结算三个写入动作。"""

import logging
import sqlite3
from datetime import date, datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.services import calibration
from app.services.spread_pilot import web
from app.services.spread_pilot.ledger import dashboard
from app.services.spread_pilot.method import VERSION

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/predictions", tags=["predictions"])

NO_STORE = {"Cache-Control": "no-store"}


@router.get("/spread-pilot")
def spread_pilot(response: Response, settings: Annotated[Settings, Depends(get_settings)],
                 include_score_status: bool = False) -> dict:
    response.headers["Cache-Control"] = "no-store"
    try:
        payload = dashboard(settings.spread_pilot_ledger_path, settings.spread_pilot_book, VERSION)
        if include_score_status:
            payload.update(web.settlement_readiness(payload["records"], datetime.now(timezone.utc)))
        return payload
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        logger.warning("全场让分试点账本无法读取。")
        raise HTTPException(status_code=503, detail="暂时无法读取全场让分试点账本。",
                            headers=dict(NO_STORE)) from None


@router.get("/calibration")
def calibration_report(response: Response) -> dict:
    """按把握档位的命中率：读聊天归档与赛季最终比分，只读不改账本。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return calibration.report()
    except (OSError, ValueError, TypeError, KeyError):
        logger.warning("命中率校准无法读取。")
        # raise 会换掉注入的 Response，头部要在这里再给一次，否则 503 会被缓存。
        raise HTTPException(status_code=503, detail="暂时无法计算命中率校准。",
                            headers={"Cache-Control": "no-store"}) from None


class PlanRequest(BaseModel):
    """要保存清单的东岸比赛日；同一天只能有一份清单。"""

    day: date


class ExpectedSources(BaseModel):
    odds_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    season_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class FreezeRequest(BaseModel):
    # The browser binds the write to what it showed. Empty legacy requests still work.
    expected_sources: ExpectedSources | None = None


def _reject(exc: LookupError | ValueError) -> HTTPException:
    if isinstance(exc, LookupError):
        detail = web.explain([str(exc)])
    else:
        detail = f"没有写成：{exc}"
    # raise 会换掉注入的 Response，头部要在这里再给一次，否则 422 会被缓存。
    return HTTPException(status_code=422, detail=detail, headers=dict(NO_STORE))


def _writes(action) -> dict:
    try:
        return action()
    except KeyError:
        # 账本 payload 缺字段：属于「读坏了」，不是用户操作问题，别当成原因码回 422。
        logger.warning("全场让分试点账本记录缺字段。")
        raise HTTPException(status_code=503, detail="暂时无法写入全场让分试点账本。",
                            headers=dict(NO_STORE)) from None
    except (LookupError, ValueError) as exc:
        raise _reject(exc) from None
    except (OSError, sqlite3.Error, TypeError):
        logger.warning("全场让分试点账本无法写入。")
        raise HTTPException(status_code=503, detail="暂时无法写入全场让分试点账本。",
                            headers=dict(NO_STORE)) from None


@router.get("/spread-pilot/candidates")
def spread_pilot_candidates(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """按最新盘口快照列出每场的判断、锁定窗口与还缺什么。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return web.candidates(settings.spread_pilot_ledger_path, settings.spread_pilot_book,
                              datetime.now(timezone.utc))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        logger.warning("全场让分试点候选无法读取。")
        raise HTTPException(status_code=503, detail="暂时无法读取全场让分试点候选。",
                            headers=dict(NO_STORE)) from None


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@router.post("/spread-pilot/plan")
def save_spread_plan(request: PlanRequest, response: Response,
                     settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """固定今天的比赛清单；之后锁定的场次才算正式样本。"""
    response.headers["Cache-Control"] = "no-store"
    return _writes(lambda: web.save_plan(settings.spread_pilot_ledger_path, settings.spread_pilot_book,
                                        request.day, _utc_now))


@router.post("/spread-pilot/games/{event_id}/freeze")
def freeze_spread_game(event_id: str, response: Response,
                       settings: Annotated[Settings, Depends(get_settings)],
                       request: FreezeRequest | None = None) -> dict:
    """在开赛前 60–45 分钟把这一场的判断写进台账。"""
    response.headers["Cache-Control"] = "no-store"
    expected = request.expected_sources if request else None
    sources = (expected.odds_sha256, expected.season_sha256) if expected else None
    return _writes(lambda: web.freeze(settings.spread_pilot_ledger_path, settings.spread_pilot_book,
                                      event_id, _utc_now, expected_sources=sources))


@router.post("/spread-pilot/games/{event_id}/settle")
def settle_spread_game(event_id: str, response: Response,
                       settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """按赛季最终比分结算；比赛还没打完时返回 pending。"""
    response.headers["Cache-Control"] = "no-store"
    return _writes(lambda: web.settle(settings.spread_pilot_ledger_path, settings.spread_pilot_book,
                                      event_id, datetime.now(timezone.utc)))


# ---------------------------------------------------------------------------
# 每日自动预测（方案：/tmp/plan_daily.md）
# ---------------------------------------------------------------------------
import re as _re  # noqa: E402

from app.services.forecast import daily_auto, daily_history  # noqa: E402
from app.services.wagers import WagerError  # noqa: E402

_DAY_RE = _re.compile(r"^\d{4}-\d{2}-\d{2}$")


@router.get("/today")
def predictions_today(response: Response, settings: Annotated[Settings, Depends(get_settings)],
                      day: str | None = None) -> dict:
    """当日（默认当前美东比赛日）全部比赛的规则结论、AI 解释与状态。"""
    response.headers["Cache-Control"] = "no-store"
    if day is not None and not _DAY_RE.match(day):
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD。", headers=dict(NO_STORE))
    try:
        return daily_auto.today(day, settings=settings)
    except daily_auto.InactiveDayError as exc:
        raise HTTPException(status_code=409, detail=exc.message, headers=dict(NO_STORE)) from None
    except ValueError:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD。", headers=dict(NO_STORE)) from None
    except (WagerError, OSError, sqlite3.Error):
        logger.warning("每日预测今日视图暂时不可用。")
        raise HTTPException(status_code=503, detail="暂时无法读取今日预测，请稍后重试。",
                            headers=dict(NO_STORE)) from None


@router.post("/preview/{source_id}")
def predictions_preview(response: Response, source_id: Annotated[int, Path(gt=0)], day: str) -> dict:
    """Generate and save a pregame view from currently available local snapshots."""
    response.headers["Cache-Control"] = "no-store"
    try:
        day = date.fromisoformat(day).isoformat() if _DAY_RE.fullmatch(day) else ''
        if not day:
            raise ValueError
    except ValueError:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD。", headers=dict(NO_STORE)) from None
    try:
        return daily_auto.preview(source_id, day)
    except daily_auto.InactiveDayError as exc:
        raise HTTPException(status_code=409, detail=exc.message, headers=dict(NO_STORE)) from None
    except WagerError as exc:
        message = '暂时无法保存赛前分析，请稍后重试。' if exc.status == 503 else exc.detail
        raise HTTPException(status_code=exc.status, detail=message, headers=dict(NO_STORE)) from None


@router.get("/history/days")
def predictions_history_days(response: Response) -> dict:
    """已保存每日规则预测的比赛日列表；只读，不取数也不初始化调度进度。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return daily_history.days()
    except daily_history.HistoryUnavailableError:
        logger.warning("每日预测历史日期暂时不可用。")
        raise HTTPException(status_code=503, detail="暂时无法读取已保存的预测记录，请稍后重试。",
                            headers=dict(NO_STORE)) from None


@router.get("/history")
def predictions_history(response: Response, day: str | None = None) -> dict:
    """按比赛日回看已保存的规则结论与 AI 复核；不取数、不调用模型、不写预测或账本。"""
    response.headers["Cache-Control"] = "no-store"
    if day is None:
        raise HTTPException(status_code=422, detail="请选择要查看的比赛日（YYYY-MM-DD）。",
                            headers=dict(NO_STORE))
    try:
        return daily_history.day(day)
    except ValueError:
        raise HTTPException(status_code=422, detail="日期格式应为 YYYY-MM-DD。",
                            headers=dict(NO_STORE)) from None
    except daily_history.HistoryUnavailableError:
        logger.warning("每日预测历史记录暂时不可用。")
        raise HTTPException(status_code=503, detail="暂时无法读取已保存的预测记录，请稍后重试。",
                            headers=dict(NO_STORE)) from None


@router.get("/status")
def predictions_status(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """调度状态、预算用量与今日计数。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return daily_auto.status(settings=settings)
    except (WagerError, OSError, sqlite3.Error):
        logger.warning("每日预测调度状态暂时不可用。")
        raise HTTPException(status_code=503, detail="暂时无法读取调度状态，请稍后重试。",
                            headers=dict(NO_STORE)) from None


@router.post("/refresh")
def predictions_refresh(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """手动触发一次取数 + tick；仍受取数冷却与预算约束。"""
    response.headers["Cache-Control"] = "no-store"
    try:
        return daily_auto.refresh(settings)
    except daily_auto.DailyRefreshError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message, headers=dict(NO_STORE)) from None
    except (WagerError, OSError, sqlite3.Error):
        logger.warning("每日预测手动更新失败。")
        raise HTTPException(status_code=503, detail="更新失败，请稍后重试。", headers=dict(NO_STORE)) from None
