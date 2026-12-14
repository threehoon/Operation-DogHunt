"""Manual review only: no model task, memory write or approval operation."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.routes.statistics import unique_filters
from app.api.routes.wagers import WagerRoute
from app.api.wager_boundary import STATISTICS_PREFIX
from app.core.applog import redact
from app.services.forecast import notes
from app.services.wagers import WagerError


class ReviewQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    game_id: UUID
    game_revision: int = Field(ge=1, le=2**31 - 1)
    market: Literal['spread', 'total']


Prose = Annotated[str, Field(max_length=500)] | None
Reference = Annotated[str, Field(pattern=r'^prediction:[a-f0-9-]{36}$')]


class ReviewInput(ReviewQuery):
    game_revision: int = Field(strict=True, ge=1, le=2**31 - 1)
    expected_version: int = Field(strict=True, ge=0, lt=2**31 - 1)
    client_request_id: UUID
    evidence_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    evidence_ids: list[Reference] = Field(max_length=32)
    category: Literal['data', 'algorithm', 'model', 'interaction', 'incident', 'unknown']
    status: Literal['draft', 'confirmed']
    fact_note: Prose = None
    hypothesis: Prose = None
    support: Prose = None
    counterexample: Prose = None
    unknowns: Prose = None
    conclusion: Prose = None

    @field_validator('fact_note', 'hypothesis', 'support', 'counterexample', 'unknowns', 'conclusion')
    @classmethod
    def clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if '\x00' in value or redact(value) != value:
            raise ValueError('invalid or sensitive review text')
        return value.strip() or None

    @model_validator(mode='after')
    def validate_review(self):
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError('duplicate evidence')
        if not any((self.fact_note, self.hypothesis, self.support, self.counterexample, self.unknowns, self.conclusion)):
            raise ValueError('empty review')
        if self.hypothesis and not all((self.support, self.counterexample, self.unknowns)):
            raise ValueError('hypothesis needs supporting, contrary and unknown evidence')
        return self


router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute,
                   dependencies=[Depends(unique_filters)])


@router.get('/reviews')
def read_reviews(query: Annotated[ReviewQuery, Query()]) -> dict:
    return notes.history(query)


@router.post('/reviews')
def save_review(data: ReviewInput, request: Request) -> dict:
    if request.query_params:
        raise WagerError(422, 'validation_error', '提交复盘时请将全部字段放入请求正文。')
    return notes.append(data)
