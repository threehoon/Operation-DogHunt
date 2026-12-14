"""Local-only NBA wager reads and manual writes."""

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException

from app.api.wager_boundary import WAGER_PREFIX, wager_error
from app.api.wager_inputs import (
    CorrectWager, CreateWager, LedgerPage, ReconciliationBatch, ReconciliationReceipt, WagerRecord,
)
from app.schemas.wagers import GameDate, GameOptions, Status, WagerSettlement
from app.services import reconciliation, wager_games, wagers


class WagerRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                return wager_error(422, "validation_error", "请检查比赛和注单字段。")
            except HTTPException as exc:
                if exc.status_code != 400:
                    raise
                return wager_error(422, "validation_error", "请检查比赛和注单字段。")
            except wagers.WagerError as exc:
                extra = {"current": exc.current.model_dump(mode="json")} if exc.current is not None else {}
                return wager_error(exc.status, exc.code, exc.detail, **extra, **exc.extra)

        return wrapped


router = APIRouter(prefix=WAGER_PREFIX, tags=["wagers"], route_class=WagerRoute)


@router.get("")
def list_wagers(game_date: GameDate | None = None, status: Status | None = None,
                limit: Annotated[int, Query(ge=1, le=100)] = 50,
                offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
                reconciled: bool | None = None, unchecked: bool = False) -> LedgerPage:
    return wagers.list_wagers(game_date, status, limit, offset, reconciled, unchecked)


@router.get("/games")
def list_games(game_date: GameDate | None = None) -> GameOptions:
    return wager_games.list_games(game_date or wager_games.eastern_day(datetime.now(timezone.utc)))


@router.post("/reconciliations")
def reconcile_wagers(data: ReconciliationBatch) -> ReconciliationReceipt:
    return reconciliation.reconcile(data)


@router.get("/{wager_id}")
def get_wager(wager_id: UUID) -> WagerRecord:
    return wagers.get_wager(wager_id)


@router.post("", status_code=201, responses={200: {"model": WagerRecord}})
def create_wager(data: CreateWager, response: Response) -> WagerRecord:
    record, created = wagers.create(data)
    if not created:
        response.status_code = 200
    return record


@router.patch("/{wager_id}")
def correct_wager(wager_id: UUID, data: CorrectWager) -> WagerRecord:
    return wagers.correct(wager_id, data)


@router.patch("/{wager_id}/settlement")
def settle_wager(wager_id: UUID, data: WagerSettlement) -> WagerRecord:
    return wagers.settle(wager_id, data)
