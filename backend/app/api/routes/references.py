"""Lookups never mark a decision or start a chat."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict

from app.api.routes.wagers import WagerRoute
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services.forecast import references
from app.services.wagers import WagerError

router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute)


class Mark(BaseModel):
    model_config = ConfigDict(extra='forbid')
    prediction_id: UUID


@router.get('/predictions')
def predictions(request: Request, request_id: Annotated[str, Query(pattern=r'^[a-zA-Z0-9_-]{1,200}$')] | None = None,
                prediction_id: UUID | None = None) -> dict:
    if len(request.query_params.multi_items()) != 1 or (request_id is None) == (prediction_id is None):
        raise WagerError(422, 'invalid_lookup', '请提供一个调用编号或判断编号。')
    return {'items': references.lookup(request_id=request_id, prediction_id=prediction_id)}


@router.post('/references')
def mark(request: Request, data: Mark) -> dict:
    if request.query_params:
        raise WagerError(422, 'invalid_mark', '请只提交判断编号。')
    return references.mark(data.prediction_id)
