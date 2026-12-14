"""Group locally reviewed misses. Only explicit proposals cross into the review journal."""
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
import sqlite3
from unicodedata import normalize

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.applog import redact
from app.core.config import get_settings
from app.models.forecast_notes import Review
from app.services.forecast import archive, notes
from app.services.strategy_lab import batch, review
from app.services.wagers import WagerError, transaction

_REFUTATION = ('先固定异常条件和对照组，在未见比赛中逐日复验。若异常组的方向失误率不高于对照组，'
               '或差异区间包含零，则放弃假设。')
_JOURNAL_ERRORS = (ValueError, TypeError, OverflowError, KeyError, AttributeError, IndexError,
                   RecursionError, OSError, sqlite3.Error)
_STATES = {'propose': 'proposed', 'verify': 'verified', 'approve': 'approved', 'withdraw': 'withdrawn'}


def _case(session: Session, row: Review) -> tuple[dict, dict | None]:
    facts = row.facts
    case = dict(review_id=str(row.id), version=row.version, game_id=str(row.game_id),
                game_revision=row.game_revision, game_date=facts['game_date'], home_team=facts['home_team'],
                away_team=facts['away_team'], evidence_ids=sorted(row.evidence_ids), role='missing',
                support=row.support, counterexample=row.counterexample, unknowns=row.unknowns, fact_note=row.fact_note)
    if not notes.is_current(session, row):
        return dict(case, reason='赛程或证据已变更，请重新核对复盘。'), None
    if not row.evidence_ids:
        return dict(case, reason='未引用赛前判断。'), None
    selected = [p for p in facts['predictions'] if p['id'] in row.evidence_ids]
    verdicts = {p['verdict'] for p in selected}
    if any(p['decision'] not in ('lean', 'recommend') for p in selected):
        return dict(case, reason='引用包含观望或无明确方向的判断。'), None
    if verdicts == {'loss'}:
        case.update(role='support', reason='引用方向全部失误，仅支持复查，未证明原因。')
    elif verdicts == {'win'}:
        case.update(role='counterexample', reason='引用方向全部命中，作为反例。')
    else:
        return dict(case, reason='引用含走盘、未评分或结果不一致，无法归类。'), None

    # The review's identity and private annotations stay local. Rewording a note
    # must not re-register the very same hypothesis and frozen observations.
    ref = dict(game_id=case['game_id'], day=case['game_date'], home=case['home_team'], away=case['away_team'],
               game_revision=row.game_revision, as_of=max(p['locked_at'] for p in selected),
               batch_id=row.evidence_hash, evidence_ids=case['evidence_ids'])
    return case, ref


def _groups(session: Session, market: str | None = None):
    rows = defaultdict(list)
    for row in notes.latest_reviews(session):
        if row.status != 'confirmed' or (market and market != row.market) or not row.hypothesis:
            continue
        statement = ' '.join(normalize('NFC', row.hypothesis).split())
        if statement:
            rows[row.market, row.category, statement].append(row)
    for (kind, category, statement), members in rows.items():
        cases, support, counter = [], [], []
        games, fixtures = set(), set()
        for row in sorted(members, key=lambda r: (r.game_id, r.game_revision)):
            case, ref = _case(session, row)
            if ref:
                fixture = (ref['day'], ref['home'].casefold(), ref['away'].casefold())
                if ref['game_id'] in games or fixture in fixtures:
                    case.update(role='missing', reason='同一比赛只计一次。')
                else:
                    games.add(ref['game_id'])
                    fixtures.add(fixture)
                    (support if case['role'] == 'support' else counter).append(ref)
            cases.append(case)
        unavailable = len(cases) - len(games)
        reasons = []
        if len(games) < 2:
            reasons.append('需要至少两场可核对的独立比赛。')
        if not support:
            reasons.append('尚无可核对的方向失误案例。')
        payload = None if reasons else review._hypothesis(
            kind, 'forecast_' + category, statement, support, counter, unavailable, _REFUTATION)
        yield dict(hypothesis_id=payload['id'] if payload else None, market=kind, category=category,
                   statement=statement, refutation=_REFUTATION, sample_n=len(games), unavailable=unavailable,
                   cases=cases, reasons=reasons), payload


def _unavailable() -> WagerError:
    return WagerError(503, 'journal_unavailable', '无法核实实验室审核记录，请检查已配置的审核簿。')


def _path() -> Path:
    path = get_settings().research_journal
    if path is None or not path.is_absolute():
        raise _unavailable()
    return path


def _history(path: Path) -> dict:
    # Replay the whole journal once, including entries outside the current filter.
    try:
        history = defaultdict(list)
        for event in review.read_status(path)['events']:
            history[event['hypothesis']].append(event)
        return history
    except _JOURNAL_ERRORS:
        raise _unavailable() from None


def _status(history: dict, key: str) -> dict:
    rows = history.get(key, [])
    state = _STATES[rows[-1]['action']] if rows else 'absent'
    events = [dict(sequence=e['sequence'], action=e['action'], actor=redact(e['actor']),
                   recorded_at=e['recorded_at']) for e in rows]
    return dict(hypothesis_id=key, state=state, events=events,
                approval_hash=batch.digest(rows[-1]) if state == 'approved' else None)


def status(hypothesis_id: str) -> dict:
    """Read from the lab even if the underlying personal review has since changed."""
    return _status(_history(_path()), hypothesis_id)


def report(market: str | None = None) -> dict:
    with transaction() as session:
        if session.get_bind().dialect.name == 'postgresql':
            session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        groups = [group for group, _ in _groups(session, market)]
    try:
        history = _history(_path())
    except WagerError:
        history = None
    for group in groups:
        key = group['hypothesis_id']
        group['status'] = _status(history, key) if history is not None and key else None
        if history is None:
            group['reasons'].append('实验室审核簿不可用。')
        elif key in history:
            group['reasons'].append('该编号已有审核记录，不能重复提议。')
        group['can_submit'] = not group['reasons']
    return dict(as_of=datetime.now(UTC), journal_available=history is not None, groups=groups)


def propose(data) -> dict:
    path = _path()
    key = data.hypothesis_id
    with transaction() as session:
        # Serialize against new review versions and corrections while the journal
        # independently locks, replays and deduplicates the proposal by content.
        archive._lock_archive(session)
        payload = next((p for group, p in _groups(session) if group['hypothesis_id'] == key), None)
        if not payload:
            raise WagerError(409, 'stale_candidate', '候选证据已变更或不足，请刷新后重新核对。')
        try:
            created = review.Journal.propose_existing(path, key, data.actor, payload)
        except _JOURNAL_ERRORS:
            raise _unavailable() from None
    return dict(created=created, status=_status(_history(path), key))
