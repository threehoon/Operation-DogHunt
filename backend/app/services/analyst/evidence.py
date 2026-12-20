"""Time-evidence classification, inventory anchors and stable report digests."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import re
from collections import Counter
from app.services.forecast.evolution import _local, _unique
from app.services.strategy_lab.capture import ISO, PROVIDERS
from app.services.strategy_lab.diagnostics import CONTROL_ID, CONTROL_RELATIVE
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]

# Section 2 anchors, in table order.
INVENTORY_SOURCES = (
    dict(source='odds', directory='odds', filename='snapshot.json', anchor='20261214T145542Z-7e798e5d',
         measure='raw_events', label='The Odds API 盘口快照',
         supports='平台、开赛时刻、双方线与十进制价格、更新时刻与盘中变化',
         limits='条目存在不保证已及时锁定，第一份本地报价未必是开盘'),
    dict(source='schedule', directory='schedule', filename='schedule.json', anchor='20261214T145544Z-2188c201',
         measure='games', label='BALLDONTLIE 赛程',
         supports='比赛 ID、比赛日、主客、状态、改期线索、连续赛程与休息',
         limits='未覆盖日期不能视为休息日，未见加时标识不能判无加时'),
    dict(source='season', directory='season', filename='season.json', anchor='20261214T145550624885Z-541f34d3',
         measure='games', label='BALLDONTLIE 整季比分',
         supports='主客均分、近期得失分、交锋与逐日误差',
         limits='没有逐场投篮、篮板、真实回合和当时已知阵容'),
    dict(source='team_stats', directory='team_stats', filename='team_stats.json',
         anchor='20261214T145548376333Z-51ecc30b', measure='teams', label='DunkAPI 球队统计',
         supports='赛季节奏、每百回合攻防、有效命中率对位和球队风格',
         limits='不能推断任意历史日期的当时状态或真实回合'),
    dict(source='injuries', directory='injuries', filename='injuries.json',
         anchor='20261214T145544759437Z-0a791f71', measure='teams', label='DunkAPI 伤病',
         supports='球员、状态、伤情、预计回归与观察边界',
         limits='未出现的队不表示健康；没有首发、分钟、轮换和真实发布时间'),
)

CAPABILITY_GAPS = (
    '逐场球队技术统计（回合、效率与加时拆分）',
    '赛前首发、预计分钟、轮换与球员影响',
    '对手允许三分/罚球、篮下与转换明细',
    '版本化场地与赛事类型标签；当时已知的逐场历史状态',
)


def parse_time(value):
    if not isinstance(value, str) or not ISO.fullmatch(value):
        raise ValueError('missing timestamp')
    text = value.strip()
    if text.endswith('Z'):
        text = text[:-1] + '+00:00'
    stamp = datetime.fromisoformat(text)
    if stamp.tzinfo is None:
        raise ValueError('timestamp needs timezone')
    return stamp.astimezone(timezone.utc)


def time_text(value):
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = parse_time(value)
        except (ValueError, OverflowError):
            return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return value.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def with_digest(report):
    body = {k: v for k, v in report.items() if k != 'digest'}
    return {**body, 'digest': digest(body)}


def source_evidence(name, meta, *, as_of=None, cutoff=None, source_version=None,
                    unit=None, sample_n=None, content_hash=None):
    """Project one source timing record into the report evidence contract.

    ``cutoff`` is the observation/cutoff at which availability is being
    judged (e.g. a r3 row's ``as_of``).  Ordinary chat archives have no saved
    read clock: their evidence remains visible, but time precision/on_time stay
    unknown instead of borrowing the fetch time as the analysis clock.
    """
    meta = {'fetched_at': meta} if isinstance(meta, str) else meta
    present = isinstance(meta, dict) and bool(meta)
    meta = meta if present else {}
    reasons = []
    precision = 'unknown'
    on_time = None
    available = bound = None
    state = 'missing'
    clock = as_of or cutoff
    try:
        fetched = parse_time(meta['fetched_at']) if meta.get('fetched_at') is not None else None
        capture = parse_time(meta['capture_completed_at']) if meta.get('capture_completed_at') is not None else None
        published = parse_time(meta['published_at']) if meta.get('published_at') is not None else None
        upper = parse_time(meta['available_by']) if meta.get('available_by') is not None else None
        target = min(parse_time(x) for x in (as_of, cutoff) if x) if clock else None
        if not present:
            reasons.append('SOURCE_MISSING')
        elif not fetched:
            reasons.append('FETCH_TIME_MISSING')
        elif ((capture and capture < fetched) or (upper and upper < (capture or fetched))):
            state = 'conflict'
            reasons.append('INVALID_COMPLETION_ORDER')
        elif capture or (upper and meta.get('basis') in
                         ('seen_in_completed_pre_tip_card', 'post_fetch_second_upper_bound')):
            precision = 'exact' if capture else 'upper_bound'
            bound = max(capture or upper, published or fetched)
            available = bound if capture else None
            on_time = bound <= target if target else None
            state = 'valid' if target else 'not_applicable'
            if on_time is False:
                state = 'late'
                reasons.append('AVAILABLE_AFTER_AS_OF')
            if target and name in ('injuries', 'team_stats'):
                if (target - fetched).total_seconds() > {'injuries': 12, 'team_stats': 36}[name] * 3600:
                    if state != 'late':
                        state = 'stale'
                    reasons.append('SOURCE_STALE')
        else:
            reasons.append('COMPLETION_UNKNOWN')
        if not clock:
            reasons.append('AS_OF_UNKNOWN')
    except (ValueError, TypeError, OverflowError):
        state = 'conflict'
        reasons.append('INVALID_TIME_EVIDENCE')
    rejected = meta.get('reason')
    if rejected:
        state = {'missing_source': 'missing', 'late_source': 'late', 'unproven_completion': 'missing',
                 'stale_source': 'stale'}.get(rejected, 'conflict')
        reasons.insert(0, rejected)
        if state == 'late':
            on_time = False
    return dict(source=name, source_version=source_version or 'archive-v1', present=present,
                content_hash=meta.get('sha256') or meta.get('source_hash') or content_hash, content_blob=meta.get('blob'),
                snapshot_id=meta.get('blob') or meta.get('snapshot_id'), available_at=time_text(available),
                available_by=time_text(bound), as_of=time_text(clock), published_at=time_text(meta.get('published_at')),
                fetched_at=time_text(meta.get('fetched_at')), capture_completed_at=time_text(meta.get('capture_completed_at')),
                basis=meta.get('basis'), state=state, reasons=reasons, primary_reason=next(iter(reasons), None),
                precision=precision, timing_state=state, on_time=on_time, unit=unit, sample_n=sample_n)


def timing(rows, as_of):
    kinds = {r['precision'] for r in rows}
    state = next((s for s in ('conflict', 'late', 'stale', 'missing') if any(r['state'] == s for r in rows)), 'valid')
    upper = [parse_time(r['available_by']) for r in rows if r['available_by']]
    return dict(state=state if as_of else 'not_applicable', as_of=as_of,
                available_by=time_text(max(upper)) if upper and len(upper) == len(rows) else None,
                precision=next(iter(kinds)) if len(kinds) == 1 else 'mixed',
                on_time=False if any(r['on_time'] is False for r in rows) else
                True if rows and all(r['on_time'] for r in rows) else None,
                note='按原分析读取时刻核对，时间上界不等于精确完成时间。' if as_of else '原档案未保存统一读取时刻，不能据此认定准时。')


def readiness(pairs):
    result = {}
    for row, scorable in pairs:
        counts = result.setdefault(row['source'], dict(expected=0, on_time=0, valid=0, scorable=0, reasons=Counter()))
        counts['expected'] += 1
        counts['on_time'] += int(row['on_time'] is True)
        counts['valid'] += int(row['state'] == 'valid')
        counts['scorable'] += int(row['state'] == 'valid' and scorable)
        counts['reasons'].update(row['reasons'])
    return result


def _safe_file(root: Path, relative: str) -> Path | None:
    try:
        path = _local(root / relative).resolve()
        root_resolved = root.resolve()
        path.relative_to(root_resolved)
        if not path.is_file():
            return None
        return path
    except (OSError, ValueError):
        return None


def _count_measures(source: str, data: dict):
    if source == 'odds':
        items = data.get('raw_events') if isinstance(data.get('raw_events'), list) else data.get('events')
        return len(items or []) if isinstance(items, list) else None
    if source in ('schedule', 'season'):
        games = data.get('games')
        if not isinstance(games, list):
            return None
        if source == 'schedule':
            return len(games)
        return len(games)
    if source == 'team_stats':
        teams = data.get('teams')
        if isinstance(teams, dict):
            counts = [len(v) for v in teams.values() if isinstance(v, dict)]
            return {'teams': len(teams), 'metrics_total': sum(counts), 'metrics_each': counts[:1]}
        if isinstance(teams, list):
            return {'teams': len(teams)}
        return None
    if source == 'injuries':
        teams = data.get('teams')
        if isinstance(teams, dict):
            return {'teams': len(teams), 'records': sum(len(v) for v in teams.values() if isinstance(v, list)),
                    'report_date': data.get('report_date')}
        return None
    return None


def _describe_file(root: Path, relative: str, source: str, filename: str):
    path = _safe_file(root, relative)
    result = {'source': source, 'path': relative, 'exists': path is not None, 'reason': 'missing'}
    if path is None:
        result.update({'sha256': None, 'fetched_at': None, 'capture_completed_at': None,
                       'explicit_completion': False, 'count': None, 'readable': False})
        return result
    try:
        raw = path.read_bytes()
        data = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(data, dict) or _count_measures(source, data) is None:
            raise ValueError('invalid source')
        if data.get('provider') != PROVIDERS[source]:
            raise ValueError('wrong provider')
        fetched = parse_time(data.get('fetched_at'))
        if 'capture_completed_at' in data and parse_time(data['capture_completed_at']) < fetched:
            raise ValueError('invalid completion')
        if data.get('published_at'):
            parse_time(data['published_at'])
        result['reason'] = None if data.get('capture_completed_at') else 'completion_unknown'
        result.update({
            'sha256': hashlib.sha256(raw).hexdigest(),
            'fetched_at': data.get('fetched_at'),
            'capture_completed_at': data.get('capture_completed_at'),
            'explicit_completion': bool(data.get('capture_completed_at')),
            'count': _count_measures(source, data),
            'readable': True,
            'provider': data.get('provider'),
        })
    except (OSError, ValueError, TypeError, OverflowError):
        result['reason'] = 'invalid_snapshot'
        result.update({'sha256': None, 'fetched_at': None, 'capture_completed_at': None,
                       'explicit_completion': False, 'count': None, 'readable': False})
    return result


def _scan_daily(root: Path, spec: dict):
    folder = root / 'data' / spec['directory']
    files = completed = unreadable = 0
    latest = None
    reasons = Counter()
    try:
        paths = list(_local(folder).glob(f"*/{spec['filename']}"))
    except (ValueError, OSError):
        paths = []
        reasons['unsafe_directory'] += 1
    for item in sorted(paths):
        files += 1
        key = item.parent.name
        if not re.fullmatch(r'[0-9]{8}T[0-9]{6}(?:[0-9]{6})?Z-[0-9a-f]{8}', key):
            reasons['invalid_id'] += 1
            unreadable += 1
            continue
        try:
            datetime.strptime(key.split('Z')[0][:15], '%Y%m%dT%H%M%S')
        except ValueError:
            unreadable += 1
            reasons['invalid_id'] += 1
            continue
        row = _describe_file(root, item.relative_to(root).as_posix(), spec['source'], spec['filename'])
        if row['reason']:
            reasons[row['reason']] += 1
        if not row['readable']:
            unreadable += 1
            continue
        completed += int(row['explicit_completion'])
        if not latest or parse_time(row['fetched_at']) >= parse_time(latest['fetched_at']):
            latest = dict(row, id=key)
    return dict(files=files, explicit_completed_files=completed, unreadable_files=unreadable,
                latest=latest, reasons=reasons)


def _verify_control(root: Path):
    from ..strategy_lab import batch, diagnostics
    path = _safe_file(root, CONTROL_RELATIVE)
    result = {'path': CONTROL_RELATIVE, 'exists': bool(path), 'batch_id': None,
              'sha256': None, 'verified': False, 'error': None, 'counts': None}
    if not path:
        result['error'] = 'control_not_found'
        return result
    try:
        raw = path.read_bytes()
        result['sha256'] = hashlib.sha256(raw).hexdigest()
        verified = diagnostics.verified_control(path)
        envelope = json.loads(raw)
        if (envelope.get('batch_id') != CONTROL_ID or verified.get('batch_id') != CONTROL_ID
                or batch.digest(envelope.get('batch')) != CONTROL_ID or raw != path.read_bytes()):
            raise ValueError('batch changed during verification')
        rows = verified.get('rows') or []
        decisions = {d: 0 for d in ('pass', 'lean', 'recommend', 'insufficient')}
        markets = set()
        market_rows = 0
        for item in rows:
            after = item.get('after') or {}
            for market in ('spread', 'total'):
                if market not in after:
                    continue
                value = after.get(market)
                status = value.get('status') if isinstance(value, dict) else value
                if market in ('spread', 'total'):
                    markets.add(market)
                    market_rows += 1
                if status in decisions:
                    decisions[status] += 1
        events = {r.get('event_id') for r in rows}
        result.update({
            'batch_id': verified.get('batch_id'), 'verified': True,
            'counts': {'events': len(events), 'rows': market_rows,
                       'markets': sorted(markets),
                       'decisions': decisions},
        })
    except Exception as exc:  # malformed/incompatible fixed batch is a data error, not a crash
        result['error'] = type(exc).__name__
    return result


def inventory(root: Path | None = None, *, now=None):
    """Read-only inventory of fixed anchors and the daily source directory.

    Directory totals are explicitly *not* coverage.  Only the fixed anchors
    are hashed; the latest files are described from their stored timestamps.
    """
    root = Path(root) if root is not None else PROJECT_ROOT
    anchors, sources, gaps = [], [], []
    for spec in INVENTORY_SOURCES:
        relative = f"data/{spec['directory']}/{spec['anchor']}/{spec['filename']}"
        described = _describe_file(root, relative, spec['source'], spec['filename'])
        anchor = {'anchor_id': spec['anchor'], **described}
        anchors.append(anchor)
        scan = _scan_daily(root, spec)
        latest = scan['latest']
        entry = {
            **spec, 'directory_path': f"data/{spec['directory']}",
            'files': scan['files'], 'explicit_completed_files': scan['explicit_completed_files'],
            'unreadable_files': scan['unreadable_files'],
            'latest': latest, 'reasons': scan['reasons'],
            'anchor': anchor,
            'explicit_completion_count_is_not_coverage': True,
        }
        if not described['exists']:
            gaps.append(f"{spec['source']}: 固定锚点缺失")
        elif not described['readable']:
            gaps.append(f"{spec['source']}: 固定锚点内容或时间无效")
        elif not described['explicit_completion']:
            gaps.append(f"{spec['source']}: 固定锚点没有明确 capture_completed_at")
        sources.append(entry)
    control = _verify_control(root)
    if not control['exists']:
        gaps.append('control: 固定 r3 文件缺失')
    elif not control['verified']:
        gaps.append(f"control: 固定批次未通过核验 ({control['error']})")
    return {
        'kind': 'analyst_inventory',
        'observed_at': time_text(now or datetime.now(timezone.utc)),
        'anchors': anchors,
        'sources': sources,
        'control': control,
        'capability_gaps': list(CAPABILITY_GAPS),
        'gaps': gaps,
        'notes': [
            '目录文件数和明确完成份数只描述资料存量，不是任何玩法或时点的覆盖率。',
            '固定锚点和最近可解析原件均展示 SHA-256，目录计数不等于比赛可用数量。',
            '固定 r3 是历史回放锚点；当前日常路径与试点路径分开列出。',
        ],
    }
