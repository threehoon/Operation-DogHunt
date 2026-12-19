"""Local statistics reads and explicit calibration review decisions."""

from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field

from fastapi import APIRouter, Depends, Query, Request

from app.api.routes.wagers import WagerRoute
from app.api.statistics_types import Overview, Period, SampleQuery, Samples
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services import personal_statistics
from app.services.forecast.learning import approval, dashboard
from app.services.wagers import WagerError


async def unique_filters(request: Request) -> None:
    params = request.query_params
    # Never silently take the last of two version tokens or date ranges.
    if len(params.multi_items()) != len(params) or "start" in params:
        raise WagerError(422, "validation_error", "筛选条件不能重复，日期请使用 from 和 to。")


router = APIRouter(prefix=STATISTICS_PREFIX, tags=["statistics"], route_class=WagerRoute,
                   dependencies=[Depends(unique_filters)])


@router.get("/overview")
def overview(query: Annotated[Period, Query()]) -> Overview:
    return personal_statistics.overview(query)


@router.get("/samples")
def samples(query: Annotated[SampleQuery, Query()]) -> Samples:
    return personal_statistics.samples(query)


class LearningDecision(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    id: str = Field(pattern=r'^[a-f0-9]{64}$')
    version: str = Field(pattern=r'^[a-f0-9]{64}$')
    action: Literal['approve','reject','withdraw']
    actor: str = Field(min_length=1,max_length=60)
    reason: str = Field(min_length=1,max_length=240)


@router.get('/learning')
def learning_summary():
    return dashboard.read()


@router.post('/learning/decision')
def learning_decision(data: LearningDecision):
    return approval.decide(data.id,data.action,data.actor,data.reason,data.version)
