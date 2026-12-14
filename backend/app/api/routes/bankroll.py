"""Bankroll follows the same local-only and no-store boundary as statistics."""

from typing import Annotated

from fastapi import APIRouter, Body, Depends, Query

from app.api.bankroll_types import Bankroll, Receipt, Settings, Transfer
from app.api.routes.statistics import unique_filters
from app.api.routes.wagers import WagerRoute
from app.api.statistics_types import Period
from app.api.wager_boundary import STATISTICS_PREFIX
from app.services import bankroll

router = APIRouter(prefix=STATISTICS_PREFIX, tags=["statistics"], route_class=WagerRoute)


@router.get("/bankroll", dependencies=[Depends(unique_filters)])
def read_account(query: Annotated[Period, Query()]) -> Bankroll:
    return bankroll.overview(query)


@router.post("/bankroll")
def update_account(command: Annotated[Settings | Transfer, Body(discriminator="kind")]) -> Receipt:
    return bankroll.record(command)
