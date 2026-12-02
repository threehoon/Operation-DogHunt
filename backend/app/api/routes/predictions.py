"""Read-only view of the configured local spread trial ledger."""

import logging
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response

from app.core.config import Settings, get_settings
from app.services import calibration
from app.services.spread_pilot.ledger import dashboard
from app.services.spread_pilot.method import VERSION

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/predictions", tags=["predictions"])


@router.get("/spread-pilot")
def spread_pilot(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    response.headers["Cache-Control"] = "no-store"
    try:
        return dashboard(settings.spread_pilot_ledger_path, settings.spread_pilot_book, VERSION)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        logger.warning("全场让分试点账本无法读取。")
        raise HTTPException(status_code=503, detail="暂时无法读取全场让分试点账本。") from None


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
