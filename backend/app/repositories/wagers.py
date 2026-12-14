"""SQL statements for stable listing and atomic PostgreSQL writes."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import case, func, select, true, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.models.wagers import ReconciliationRequest, Wager, WagerReconciliation


def by_request_id(session: Session, request_id: UUID) -> Wager | None:
    return session.scalar(select(Wager).where(Wager.client_request_id == request_id))


def list_page(session: Session, game_date: date | None, status: str | None,
              limit: int, offset: int, reconciled: bool | None = None, unchecked: bool = False) -> tuple[list[Wager], int]:
    filters = []
    if unchecked:
        filters.extend([Wager.status != "pending", Wager.reconciliation_version.is_(None)])
    if reconciled is not None:
        filters.append(Wager.reconciliation_version.is_not(None) if reconciled else Wager.reconciliation_version.is_(None))
    if game_date is not None:
        filters.append(Wager.game_date == game_date)
    if status is not None:
        filters.append(Wager.status == status)
    order = (Wager.game_date.desc(), Wager.created_at.desc(), Wager.id.desc())
    page = select(Wager).where(*filters).order_by(*order).limit(limit).offset(offset).subquery()
    record = aliased(Wager, page)
    total = select(func.count().label("total")).select_from(Wager).where(*filters).subquery()
    # A single statement keeps total and page on the same MVCC snapshot, even for an empty page.
    rows = session.execute(
        select(record, total.c.total).select_from(total).outerjoin(page, true())
        .order_by(record.game_date.desc(), record.created_at.desc(), record.id.desc())
    ).all()
    return [wager for wager, _ in rows if wager is not None], rows[0].total


def insert_once(session: Session, values: dict) -> Wager | None:
    statement = insert(Wager).values(**values).on_conflict_do_nothing(index_elements=[Wager.client_request_id])
    return session.scalar(statement.returning(Wager))


def compare_and_swap(session: Session, wager_id: UUID, revision: int,
                     now: datetime, values: dict) -> Wager | None:
    statement = (
        update(Wager).where(Wager.id == wager_id, Wager.revision == revision)
        .values(**values, updated_at=func.greatest(Wager.updated_at, now), revision=Wager.revision + 1)
        .returning(Wager)
    )
    return session.scalar(statement.execution_options(populate_existing=True, synchronize_session=False))


def reserve_request(session: Session, request_id: UUID, digest: str) -> bool:
    # Unique-key arbitration happens before any row locks. The uncommitted receipt
    # cannot be seen by a retry; either the entire transaction or nothing survives.
    statement = insert(ReconciliationRequest).values(client_request_id=request_id, request_hash=digest, receipt={})
    return session.scalar(statement.on_conflict_do_nothing().returning(ReconciliationRequest.client_request_id)) is not None


def batch_rows(session: Session, ids: list[UUID], *, lock: bool) -> dict[UUID, Wager]:
    statement = select(Wager).where(Wager.id.in_(ids)).order_by(Wager.id)
    if lock:
        statement = statement.with_for_update()
    return {row.id: row for row in session.scalars(statement)}


def history(session: Session, row: Wager) -> list[WagerReconciliation]:
    # Limit to the revision observed when reading the parent (READ COMMITTED).
    return list(session.scalars(select(WagerReconciliation).where(
        WagerReconciliation.wager_id == row.id, WagerReconciliation.version <= row.revision,
    ).order_by(WagerReconciliation.version.desc())))


def current_events(session: Session, rows: list[Wager]) -> dict[UUID, WagerReconciliation]:
    keys = [(row.id, row.reconciliation_version) for row in rows if row.reconciliation_version is not None]
    if not keys:
        return {}
    statement = select(WagerReconciliation).where(
        tuple_(WagerReconciliation.wager_id, WagerReconciliation.version).in_(keys)
    )
    return {row.wager_id: row for row in session.scalars(statement)}


def settlement_values(status: str, now: datetime) -> dict:
    return {
        "status": status,
        "settled_at": None if status == "pending" else case((Wager.status == status, Wager.settled_at), else_=now),
    }
