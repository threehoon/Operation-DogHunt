"""Local final score import (explicit write) and non-mutating reconciliation advice."""
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request

from app.api.routes.wagers import WagerRoute
from app.api.scoring_types import RefreshLocal, RefreshReport, Suggestion
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services.forecast import scoring
from app.services.wagers import WagerError

router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute)


@router.post('/results/refresh')
def refresh_results(request: Request, data: RefreshLocal) -> RefreshReport:
    if request.query_params:
        raise WagerError(422, 'validation_error', '只可读取本机已保存的赛程。')
    return scoring.refresh_results()


@router.get('/suggestions/{wager_id}')
def suggestion(request: Request, wager_id: UUID, rule: Literal['full_game_ot'] | None = None) -> Suggestion:
    if len(request.query_params.multi_items()) != int(rule is not None):
        raise WagerError(422, 'validation_error', '请只确认一次全场含加时规则。')
    return scoring.suggestion(wager_id, rule)
