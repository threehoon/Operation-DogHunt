"""Read-only performance groups, with the evidence behind each denominator."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field, model_validator

from app.api.routes.statistics import unique_filters
from app.api.routes.wagers import WagerRoute
from app.api.statistics_types import Period
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services.forecast import evaluation


class EvaluationQuery(Period):
    source: Literal['daily', 'chat'] | None = None
    phase: Literal['240', '60', '15', 'first', 'final', 'reference'] | None = None
    engine: Literal['program', 'model'] | None = None
    market: Literal['spread', 'total'] | None = None
    decision: Literal['recommend', 'lean', 'pass', 'insufficient', 'unrecognized'] | None = None
    protocol: Literal['daily-v1', 'chat-v1'] | None = None
    version: str | None = Field(None, pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode='after')
    def coherent(self):
        sources = {self.source, self.protocol and self.protocol.split('-')[0]}
        if self.phase:
            sources.add('daily' if self.phase.isdigit() else 'chat')
        if len(sources - {None}) > 1:
            raise ValueError('incompatible source, protocol or phase')
        return self


router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute,
                   dependencies=[Depends(unique_filters)])


@router.get('/evaluation')
def report(query: Annotated[EvaluationQuery, Query()]) -> dict:
    return evaluation.report(query)
