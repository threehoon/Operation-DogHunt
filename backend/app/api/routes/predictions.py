"""全场让分试点：只读台账/校准，加上网页侧的记清单、锁定、结算三个写入动作。"""

import logging
import sqlite3
from datetime import date, datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.core.config import Settings, get_settings
from app.services import calibration
from app.services.spread_pilot import web
from app.services.spread_pilot.ledger import dashboard
from app.services.spread_pilot.method import VERSION

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/predictions", tags=["predictions"])

NO_STORE = {"Cache-Control": "no-store"}


@router.get("/spread-pilot")
def spread_pilot(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    response.headers["Cache-Control"] = "no-store"
    try:
        return dashboard(settings.spread_pilot_ledger_path, settings.spread_pilot_book, VERSION)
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


@router.post("/spread-pilot/plan")
def save_spread_plan(request: PlanRequest, response: Response,
                     settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """固定今天的比赛清单；之后锁定的场次才算正式样本。"""
    response.headers["Cache-Control"] = "no-store"
    return _writes(lambda: web.save_plan(settings.spread_pilot_ledger_path, settings.spread_pilot_book,
                                        request.day, datetime.now(timezone.utc)))


@router.post("/spread-pilot/games/{event_id}/freeze")
def freeze_spread_game(event_id: str, response: Response,
                       settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """在开赛前 60–45 分钟把这一场的判断写进台账。"""
    response.headers["Cache-Control"] = "no-store"
    return _writes(lambda: web.freeze(settings.spread_pilot_ledger_path, settings.spread_pilot_book,
                                      event_id, datetime.now(timezone.utc)))


@router.post("/spread-pilot/games/{event_id}/settle")
def settle_spread_game(event_id: str, response: Response,
                       settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """按赛季最终比分结算；比赛还没打完时返回 pending。"""
    response.headers["Cache-Control"] = "no-store"
    return _writes(lambda: web.settle(settings.spread_pilot_ledger_path, settings.spread_pilot_book,
                                      event_id, datetime.now(timezone.utc)))
