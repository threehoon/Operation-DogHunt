"""Explicit full-game including overtime, no early settlement. Never changes cash."""
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.comparison import ComparisonRule
from app.models.wagers import Wager
from app.services.wagers import WagerError, transaction


def confirmed_rules(session: Session) -> set[tuple[UUID, int]]:
    r = ComparisonRule
    latest = (select(func.max(r.id).label('id')).join(Wager, Wager.id == r.wager_id)
              .where(Wager.revision == r.revision).group_by(r.wager_id).subquery())
    rows = session.execute(select(r.wager_id, r.revision).join(latest, latest.c.id == r.id).where(r.confirmed))
    return {(key, revision) for key, revision in rows}


def record(*, wager_id: UUID, revision: int, confirmed: bool, client_request_id: UUID) -> dict:
    receipt = dict(wager_id=wager_id, revision=revision, confirmed=confirmed)
    with transaction() as session:
        # Serialize duplicate request IDs even when sent for different tickets.
        session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': client_request_id.int >> 65})
        prior = session.scalar(select(ComparisonRule).filter_by(client_request_id=client_request_id))
        if prior:
            if any(getattr(prior, key) != value for key, value in receipt.items()):
                raise WagerError(409, 'rule_conflict', '请求编号已用于另一项操作，请刷新。')
            return receipt
        wager = session.get(Wager, wager_id, with_for_update=True)
        if wager is None:
            raise WagerError(404, 'no_wager', '没有找到这笔注单。')
        if wager.revision != revision:
            raise WagerError(409, 'stale_rule', '注单已修改，请刷新后重新核对规则。')
        session.add(ComparisonRule(**receipt, client_request_id=client_request_id, recorded_at=datetime.now(UTC)))
    return receipt
