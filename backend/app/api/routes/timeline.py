"""Revision-bound, local-only game history."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.routes.statistics import unique_filters
from app.api.routes.wagers import WagerRoute
from app.api.statistics_types import Period
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services.forecast import timeline


class GamesQuery(Period):
    source: Literal['daily', 'chat', 'wager'] | None = None
    engine: Literal['program', 'model'] | None = None
    market: Literal['spread', 'total'] | None = None
    team: str | None = Field(None, pattern=r'^[A-Z]{2,3}$')
    result: Literal['pending', 'final', 'home_win', 'away_win'] | None = None
    review_category: Literal['data', 'algorithm', 'model', 'interaction', 'incident', 'unknown'] | None = None
    review_status: Literal['all', 'none', 'draft', 'confirmed'] | None = None
    limit: int = Field(50, ge=1, le=100)
    offset: int = Field(0, ge=0, le=2**31 - 1)

    @model_validator(mode='after')
    def check_review(self):
        if self.review_status == 'none' and self.review_category:
            raise ValueError('unreviewed games cannot have a review category')
        return self


class DetailQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    game_revision: int = Field(ge=1, le=2**31 - 1)
    prediction_id: UUID | None = None
    origin: Literal['games', 'evaluation', 'comparison'] = 'games'


router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute,
                   dependencies=[Depends(unique_filters)])


@router.get('/games')
def games(query: Annotated[GamesQuery, Query()]) -> dict:
    return timeline.games(query)


@router.get('/games/{game_id}')
def detail(game_id: UUID, query: Annotated[DetailQuery, Query()]) -> dict:
    return timeline.detail(game_id, query)
