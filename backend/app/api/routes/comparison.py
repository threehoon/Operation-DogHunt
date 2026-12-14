"""Compare a ticket with its own explicitly linked, archived decision."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field, model_validator

from app.api.routes.statistics import unique_filters
from app.api.routes.wagers import WagerRoute
from app.api.statistics_types import Period
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services.forecast import comparison


class ComparisonQuery(Period):
    relation: Literal['same', 'opposite', 'watch', 'unanalyzed', 'incomparable'] | None = None
    decision_source: Literal['ai', 'personal', 'joint', 'external', 'unmarked'] | None = None
    outcome: Literal['both_right', 'ai_only', 'personal_only', 'both_wrong', 'push', 'excluded'] | None = None
    version: str | None = Field(None, min_length=1, max_length=128)
    cursor: str | None = Field(None, pattern=r'^[1-9][0-9]{0,11}:[0-9a-f]{32}$')
    limit: int = Field(50, ge=1, le=100)

    @model_validator(mode='after')
    def version_for_cursor(self):
        if self.cursor and not self.version:
            raise ValueError('a continuation requires the original report version')
        return self


router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute,
                   dependencies=[Depends(unique_filters)])


@router.get('/comparison')
def report(query: Annotated[ComparisonQuery, Query()]) -> dict:
    return comparison.report(query)
