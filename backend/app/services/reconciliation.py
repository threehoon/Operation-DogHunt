"""Manual outcome and cash confirmation; previews never reserve a key or update a wager."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, localcontext

from sqlalchemy.orm import Session

from app.api.wager_inputs import ReceiptItem, ReconciliationBatch, ReconciliationItem, ReconciliationReceipt
from app.models.wagers import ReconciliationRequest, Wager, WagerReconciliation
from app.repositories import wagers as repo
from app.services.wagers import WagerError, number, request_hash, trade_snapshot, transaction

CENT = Decimal("0.01")
RISK_UNIT = Decimal("0.000001")


@dataclass(frozen=True)
class Calculation:
    risk_amount: Decimal | None
    net: Decimal | None


def calculate(wager: Wager, status: str) -> Calculation:
    """Price a user-specified outcome only; never infer an outcome from a matchup."""
    stake, odds = wager.stake, wager.odds
    risk = stake if wager.amount_basis == "risk" else None
    if (stake is None or wager.amount_basis not in ("risk", "to_win") or wager.odds_format != "american"
            or odds is None or abs(odds) < 100):
        return Calculation(risk, None)
    with localcontext() as context:
        context.prec = 50
        # Divide last so a repeating ratio cannot change a half-cent tie.
        numerator, denominator = (odds, Decimal(100)) if odds > 0 else (Decimal(100), -odds)
        if wager.amount_basis == "to_win":
            risk = stake * denominator / numerator
            win = stake
        else:
            win = stake * numerator / denominator
        net = {"win": win, "loss": -risk, "push": Decimal(0), "void": Decimal(0)}.get(status)
        return Calculation(risk, None if net is None else net.quantize(CENT, rounding=ROUND_HALF_UP))


def _proposal(row: Wager, item: ReconciliationItem, commit: bool) -> ReceiptItem:
    base = dict(id=row.id, revision=row.revision + int(commit), currency=row.currency,
                action=item.action, reason=item.reason)
    if item.action == "revoke":
        if row.reconciliation_version is None:
            raise WagerError(409, "not_reconciled", "这笔注单没有可撤销的核对。")
        return ReceiptItem(**base, status=row.status, actual_net=None, risk_amount=None, actual_settled_at=None,
                           calculated_net=None, calculated_risk=None, difference=None, discrepancy=False)
    if item.actual_settled_at and row.placed_at and item.actual_settled_at < row.placed_at:
        raise WagerError(422, "validation_error", "实际结算时间不能早于成交时间。")
    calculated = calculate(row, item.status)
    risk = calculated.risk_amount
    if risk is not None:
        risk = risk.quantize(RISK_UNIT, rounding=ROUND_HALF_UP)
    net = Decimal(item.actual_net) if item.actual_net is not None else None
    difference = None if net is None or calculated.net is None else net - calculated.net
    wrong_sign = net is not None and (
        (item.status == "win" and net < 0) or (item.status == "loss" and net > 0)
        or (item.status in {"push", "void"} and net != 0)
    )
    discrepancy = (bool(difference) or wrong_sign or row.status not in ("pending", item.status)
                   or (item.risk_amount is not None and risk is not None and Decimal(item.risk_amount) != risk))
    return ReceiptItem(**base, status=item.status, actual_net=item.actual_net, risk_amount=item.risk_amount,
                       actual_settled_at=item.actual_settled_at, calculated_net=number(calculated.net),
                       calculated_risk=number(risk), difference=number(difference), discrepancy=discrepancy)


def _checked_proposal(session, row, item, commit, rules, bulk):
    from app.services.forecast import scoring

    result = _proposal(row, item, commit)
    if item.action == 'revoke' or not scoring._standard_line(row.market_type, row.side, row.line):
        return result
    confirmed = item.full_game_ot or (row.id, row.revision) in rules
    result.full_game_ot = confirmed
    game, problem = scoring._game_for_wager(session, row)
    final = scoring._latest(session, game) if game else None
    if problem:
        result.score_warning = problem
    elif final and scoring._needs_refresh(game, final, session.get(scoring.Game, game.game_id).result_observed_at):
        result.score_warning = '本机赛程已变化，请重新读取终场并逐笔核对。'
    elif not final:
        if game and scoring._last_recorded(session, game):
            result.score_warning = '终场已撤回，请逐笔核对。'
        elif (confirmed or bulk) and scoring.local_final_available(row):
            result.score_warning = '本机有尚未核实的终场，请先读取终场。'
    elif confirmed:
        result.score_status = scoring._verdict(scoring._margin(row.market_type, row.side, row.line, final))
        if result.score_status != item.status:
            result.score_warning = '手填结果和已确认规则下的终场不一致。'
    elif bulk:
        result.score_warning = '有匹配的终场，请确认全场规则或改为逐笔核对。'
    if result.score_warning and (confirmed or bulk):
        result.discrepancy = True
    return result


def _receipt(batch: ReconciliationBatch, items: list[ReceiptItem]) -> ReconciliationReceipt:
    currencies = {item.currency for item in items}
    currency = currencies.pop() if len(currencies) == 1 else None
    # Unknown net or mixed currencies cannot be represented as one cash total.
    total = None
    if currency and all(item.actual_net is not None for item in items):
        total = sum(Decimal(item.actual_net) for item in items)
    return ReconciliationReceipt(mode=batch.mode, items=items, count=len(items), currency=currency, total_net=number(total))


def _commit(session: Session, request: ReconciliationRequest, rows: dict, receipt: ReconciliationReceipt) -> None:
    now = datetime.now(UTC)
    for item in receipt.items:
        row = rows[item.id]
        if item.discrepancy and receipt.count > 1:
            raise WagerError(422, "single_required", "有差异的注单请逐笔核对。")
        if (item.discrepancy or row.reconciliation_version is not None) and not item.reason:
            raise WagerError(422, "reason_required", "请填写差异、订正或撤销理由。")
        values = item.model_dump(exclude={"id", "revision", "score_status", "score_warning", "full_game_ot"})
        for key in ("actual_net", "risk_amount", "calculated_net", "calculated_risk", "difference"):
            if values[key] is not None:
                values[key] = Decimal(values[key])
        session.add(WagerReconciliation(
            **values, wager_id=row.id, version=item.revision, client_request_id=request.client_request_id,
            actor="local", confirmed_at=now, snapshot=dict(trade_snapshot(row),
                score_status=item.score_status, score_warning=item.score_warning,
                full_game_ot=item.full_game_ot),
        ))
    session.flush()  # The composite current-version FK must already have a target.
    for item in receipt.items:
        values = {"reconciliation_version": None}
        if item.action == "confirm":
            values.update(repo.settlement_values(item.status, now), reconciliation_version=item.revision)
        if repo.compare_and_swap(session, item.id, item.revision - 1, now, values) is None:
            raise WagerError(409, "revision_conflict", "注单已更新，请重新核对。")
    request.receipt = receipt.model_dump(mode="json")


def reconcile(batch: ReconciliationBatch) -> ReconciliationReceipt:
    commit = batch.mode == "commit"
    with transaction() as session:
        if commit:
            digest = request_hash(batch.model_dump(mode="json", exclude={"client_request_id"}))
            reserved = repo.reserve_request(session, batch.client_request_id, digest)
            request = session.get(ReconciliationRequest, batch.client_request_id)
            if not reserved:
                if request.request_hash != digest:
                    raise WagerError(409, "idempotency_conflict", "此请求标识已用于另一批核对。")
                return ReconciliationReceipt.model_validate(request.receipt)
        from app.services.forecast.archive import _lock_archive
        from app.services.forecast.rules import confirmed_rules

        _lock_archive(session, shared=True)
        rows = repo.batch_rows(session, [item.id for item in batch.items], lock=commit)
        conflicts = [
            {"id": str(item.id), "revision": rows[item.id].revision if item.id in rows else None}
            for item in batch.items if item.id not in rows or rows[item.id].revision != item.revision
        ]
        if conflicts:
            raise WagerError(409, "revision_conflict", "部分注单已更新或不存在，请重新核对。", conflicts=conflicts)
        rules = confirmed_rules(session)
        receipt = _receipt(batch, [_checked_proposal(session, rows[item.id], item, commit, rules, len(rows) > 1)
                                   for item in batch.items])
        if commit:
            _commit(session, request, rows, receipt)
        return receipt
