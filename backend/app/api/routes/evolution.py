"""The browser may inspect registered research, never select a path or start a run."""
import sqlite3

from fastapi import APIRouter, Request

from app.core.config import get_settings
from app.services.strategy_lab import releases

from app.api.routes.wagers import WagerRoute
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services.forecast import evolution
from app.services.wagers import WagerError

router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute)


@router.get('/evolution')
def report(request: Request) -> dict:
    if request.query_params:
        raise WagerError(422, 'validation_error', '研究报告不接受查询参数。')
    return evolution.report()


@router.get('/releases')
def rehearsal(request: Request) -> dict:
    if request.query_params:
        raise WagerError(422, 'validation_error', '演练记录不接受查询参数。')
    try:
        return releases.read(get_settings().research_releases)
    except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError, RecursionError):
        raise WagerError(503, 'release_unavailable', '无法核实演练记录，请检查版本历史。') from None
