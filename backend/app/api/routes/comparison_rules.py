"""Confirm or revoke the settlement rule for a single wager revision."""
from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from app.api.routes.wagers import WagerRoute
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services.forecast import rules
from app.services.wagers import WagerError

router = APIRouter(prefix=STATISTICS_PREFIX, tags=['statistics'], route_class=WagerRoute)


class RuleChange(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_request_id: UUID
    wager_id: UUID
    revision: int = Field(strict=True, gt=0, le=2147483647)
    confirmed: StrictBool


@router.post('/comparison/rule')
def change(request: Request, data: RuleChange) -> dict:
    if request.query_params:
        raise WagerError(422, 'invalid_rule', '请仅提交本笔注单的规则确认信息。')
    return rules.record(**data.model_dump())
