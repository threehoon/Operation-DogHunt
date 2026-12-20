"""Local-only read-only analyst reports.

No endpoint writes recommendations, predictions, scores, wagers or cash data.
"""
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.routes.wagers import WagerRoute
from app.api.wager_boundary import ANALYST_PREFIX, STATISTICS_PREFIX
from app.services.analyst import archive, control, evidence
from app.services.wagers import WagerError

Market = Literal['spread', 'total']
BASE = STATISTICS_PREFIX + '/analyst'
LEGACY = ANALYST_PREFIX + '/reports'


def _strict(request: Request):
    params = request.query_params
    event_id = request.path_params.get('event_id')
    if (len(params.multi_items()) != len(params) or (not request.path_params and params)
            or (event_id is not None and not re.fullmatch(r'[a-zA-Z0-9_-]{1,200}', event_id))):
        raise WagerError(422, 'validation_error', '不接受未知、重复参数或无效事件编号。')


class JudgmentQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    market: Market | None = None


class EventQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str | None = Field(None, min_length=1, max_length=200, pattern=r'^[A-Za-z0-9_:-]+$')
    market: Market | None = None


router = APIRouter(dependencies=[Depends(_strict)], tags=['analyst'], route_class=WagerRoute)


@router.get(LEGACY + '/inventory', include_in_schema=False)
@router.get(BASE + '/inventory')
def inventory() -> dict:
    """资料存量与固定锚点清单；不是覆盖率。"""
    return evidence.inventory()


@router.get(LEGACY + '/judgments/{prediction_id}', include_in_schema=False)
@router.get(BASE + '/predictions/{prediction_id}')
def judgment(prediction_id: UUID, query: Annotated[JudgmentQuery, Query()]) -> dict:
    return archive.report_for_prediction(str(prediction_id), market=query.market)


@router.get(LEGACY + '/events/{event_id}', include_in_schema=False)
@router.get(BASE + '/events/{event_id}')
def event(event_id: str, query: Annotated[EventQuery, Query()]) -> dict:
    return archive.report_for_event(event_id, request_id=query.request_id, market=query.market)


@router.get(LEGACY + '/control/events', include_in_schema=False)
@router.get(BASE + '/control')
def control_events() -> dict:
    return control.list_events()


@router.get(LEGACY + '/control/events/{event_id}', include_in_schema=False)
@router.get(BASE + '/control/{event_id}')
def control_event(event_id: str, query: Annotated[JudgmentQuery, Query()]) -> dict:
    return control.report_for_event(event_id, market=query.market)
