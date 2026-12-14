"""Personal review evidence and explicit proposal only. No verification or approval writes."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from app.api.routes.statistics import unique_filters
from app.api.routes.wagers import WagerRoute
from app.api.wager_boundary import STATISTICS_PREFIX
from app.core.applog import redact
from app.services.forecast import candidates
from app.services.wagers import WagerError


class CandidateQuery(BaseModel):
    model_config = ConfigDict(extra='forbid')
    market: Literal['spread', 'total'] | None = None


HypothesisID = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class Proposal(BaseModel):
    model_config = ConfigDict(extra='forbid')
    hypothesis_id: HypothesisID
    actor: str = Field(min_length=1, max_length=64)
    confirm: StrictBool

    @field_validator('actor')
    @classmethod
    def named_actor(cls, value: str) -> str:
        if not value.strip() or not value.isprintable() or redact(value) != value:
            raise ValueError('invalid operator')
        return value.strip()

    @field_validator('confirm')
    @classmethod
    def explicit_confirmation(cls, value: bool) -> bool:
        if not value:
            raise ValueError('explicit confirmation required')
        return value


router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute,
                   dependencies=[Depends(unique_filters)])


@router.get('/candidates')
def read_candidates(query: Annotated[CandidateQuery, Query()]) -> dict:
    return candidates.report(query.market)


@router.post('/candidates/propose')
def propose(data: Proposal, request: Request) -> dict:
    if request.query_params:
        raise WagerError(422, 'validation_error', '提交候选时请将全部字段放入请求正文。')
    return candidates.propose(data)


@router.get('/candidates/{hypothesis_id}')
def read_status(hypothesis_id: HypothesisID, request: Request) -> dict:
    if request.query_params:
        raise WagerError(422, 'validation_error', '查询审核状态只需假设编号。')
    return candidates.status(hypothesis_id)
