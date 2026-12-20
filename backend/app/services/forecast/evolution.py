"""Read-only bridge to the lab's frozen control, audited day copies and review journal."""
from datetime import date
import json
from pathlib import Path
import sqlite3

from app.core.config import get_settings
from app.services.strategy_lab import publication, review, sampling, summary
from app.services.wagers import WagerError

_MANIFEST_BYTES = 128 * 1024
_PILOT_DAY = '2026-12-14'
_CREDIT_LIMIT = 80
_INPUT_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, KeyError, IndexError, AttributeError,
                 ArithmeticError, RecursionError, StopIteration)


def _local(path: Path) -> Path:
    if not path.is_absolute() or '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('expected an absolute, unlinked local path')
    return path


def _unique(pairs: list) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('duplicate key in research manifest')
    return fields


def _inputs(path: Path | None) -> tuple[dict, dict, list[str]]:
    if path is None:
        return {}, {}, []
    if not _local(path).is_file():
        raise ValueError('missing research manifest')
    with path.open('rb') as stream:
        source = stream.read(_MANIFEST_BYTES + 1)
    if len(source) > _MANIFEST_BYTES:
        raise ValueError('oversized research manifest')
    manifest = json.loads(source, object_pairs_hook=_unique)
    if not isinstance(manifest, dict) or manifest.keys() - {'days', 'selections'}:
        raise ValueError('unrecognized research manifest')
    days, selections = manifest.get('days', []), manifest.get('selections', {})
    if (not isinstance(days, list) or not isinstance(selections, dict)
            or selections.keys() - {'spread', 'total'}
            or any(not isinstance(s, dict) or not s for s in selections.values())):
        raise ValueError('invalid research inputs')
    audited = {}
    rejected = []
    for raw in days:
        directory = _local(Path(raw))
        # The lab reads only top-level snapshots, manifests and SQLite ledgers.
        if not directory.is_dir() or any(p.is_symlink() or not p.is_file() for p in directory.iterdir()):
            raise ValueError('expected a flat copy of the sampling day')
        try:
            evidence, _, _ = publication.audit(directory)
        except publication.ReplayMismatch as exc:
            day = date.fromisoformat(exc.day).isoformat()
            if day in audited or day in rejected:
                raise ValueError('duplicate research day') from None
            rejected.append(day)
            continue
        day = evidence['date_et']
        if day in audited or day in rejected:
            raise ValueError('duplicate research day')
        audited[day] = directory, evidence
    return audited, selections, rejected


def _reviews(path: Path | None) -> dict:
    if path is None:
        return dict(available=False, reason='尚未配置实验室审核簿。', items=[])
    try:
        events = review.read_status(_local(path))['events']
        markets = {e['hypothesis']: e['payload']['market'] for e in events if e['action'] == 'propose'}
        items = [dict(hypothesis_id=e['hypothesis'], market=markets[e['hypothesis']],
                      action=e['action'], recorded_at=e['recorded_at']) for e in events]
    except _INPUT_ERRORS:
        return dict(available=False, reason='无法核实审核历史，请检查实验室审核簿。', items=[])
    return dict(available=True, reason=None, items=items)


def _tracking(audited: dict) -> dict:
    # A sampler reservation is neither a provider bill nor an elapsed-time measurement.
    tracking = dict(task='P0-08', date_et=_PILOT_DAY, book=sampling.BOOK, offsets_minutes=sampling.OFFSETS,
                    scope='single_day', credit_limit=_CREDIT_LIMIT, can_start=False, actual_cost=None, elapsed_ms=None,
                    stop_conditions=['仅限原美东比赛日，授权不延续到其他日期。', '预扣达到上限后停止盘口请求。',
                                     '错过窗口不补采，终场齐备或轮询到期即停止。'], audit=None, reason=None)
    if _PILOT_DAY not in audited:
        return dict(tracking, reason='未提供该比赛日的已核验副本。')
    directory, evidence = audited[_PILOT_DAY]
    if not (directory / 'odds-attempts.jsonl').is_file():
        return dict(tracking, reason='缺少请求预扣日志，无法核实用量。')
    if (evidence['task'] != tracking['task'] or evidence['book'] != sampling.BOOK
            or tuple(evidence['offsets_minutes']) != sampling.OFFSETS):
        raise ValueError('unexpected pilot protocol')
    audit = {k: evidence[k] for k in ('batch_id', 'final', 'attempts', 'reserved_credits', 'sampling_coverage', 'paired')}
    # Display the last recorded schedule observation, never page load time.
    schedules = sorted(directory.glob('schedule-*.json'))
    if schedules:
        latest = json.loads(schedules[-1].read_bytes())
        observed = sampling.instant(latest.get('capture_completed_at'))
        if observed:
            audit['schedule_at'] = observed.isoformat()
    audit.update({k: evidence['coverage'][k] for k in ('expected', 'locked', 'pending', 'missed', 'missing',
                                                      'unregistered', 'awaiting_settlement', 'scored')})
    reasons = []
    if audit['reserved_credits'] > _CREDIT_LIMIT:
        reasons.append('预扣超过单日授权上限，本日不计入研究。')
    elif audit['reserved_credits'] == _CREDIT_LIMIT:
        reasons.append('预扣已达单日授权上限。')
    if not audit['final']:
        reasons.append('整日证据尚未齐备，不计入研究。')
    return dict(tracking, audit=audit, reason=''.join(reasons) or None)


def report() -> dict:
    settings = get_settings()
    try:
        audited, selections, rejected = _inputs(settings.research_inputs)
        tracking = _tracking(audited)
        tracking['excluded_days'] = rejected
        if _PILOT_DAY in rejected:
            tracking['reason'] = '锁定预测或快照与重放结果不一致，已隔离该日副本。'
        complete = {day: pair for day, pair in audited.items() if pair[1]['final']}
        pilot = tracking['audit']
        if not pilot or pilot['reserved_credits'] > _CREDIT_LIMIT:
            complete.pop(_PILOT_DAY, None)
        result = summary.report(control=_local(summary.CONTROL), days=[p for p, _ in complete.values()],
                                selections=selections)
        # summary independently replays completed days. Never join mismatched revisions.
        if result['batches'] != {day: e['batch_id'] for day, (_, e) in complete.items()}:
            raise ValueError('day changed between audit and projection')
    except _INPUT_ERRORS:
        raise WagerError(503, 'research_unavailable', '无法核实研究报告，请检查冻结批次和白名单副本。') from None
    return dict(result, review=_reviews(settings.research_journal), tracking=tracking)
