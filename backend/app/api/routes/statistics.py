"""Read-only personal statistics. No schedule, model or laboratory requests."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.api.routes.wagers import WagerRoute
from app.api.statistics_types import Overview, Period, SampleQuery, Samples
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services import personal_statistics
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
