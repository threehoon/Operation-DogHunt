"""固定赛前 V2 对照：只读已有来源，不调用模型、供应商或正式存储。"""
import argparse
import hashlib
import json
import os
import tempfile
from collections import Counter
from datetime import timedelta
from pathlib import Path
from statistics import fmean

from app.integrations.odds import PROJECT_ROOT
from app.schemas.chat import OddsSelection
from app.services.chat.context.payload import build_payload
from app.services.match_analysis import forecast, decision, rotation
from app.services.odds.board import build_board, parse_time, STALE_SECONDS
from app.services.odds.schedule import us_date
from app.services.odds.signals import event_lines, market_signals, HISTORY_LIMIT

FILES = {'odds': 'snapshot', 'schedule': 'schedule', 'season': 'season', 'injuries': 'injuries', 'team_stats': 'team_stats'}
FORMAT = 'historical-v2-control/1'


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def digest(obj):
    return hashlib.sha256(canonical(obj)).hexdigest()


def engine():
    app = Path(__file__).resolve().parents[2]
    paths = [p for pat in ('services/match_analysis/*.py', 'services/odds/*.py', 'services/chat/context/*.py',
                           'schemas/*.py', 'integrations/odds.py') for p in app.glob(pat)]
    paths.append(PROJECT_ROOT/'scripts/fetch_nba_odds.py')
    paths.extend((Path(__file__).resolve(), Path(__file__).with_name('labels.py').resolve()))
    return {str(p.relative_to(PROJECT_ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}


class Exclude(ValueError):
    pass


def records(root, pattern, audit):
    for path in sorted(root.glob(pattern)):
        try:
            if path.is_symlink() or any((root/p).is_symlink() for p in path.relative_to(root).parents):
                raise ValueError('symlinked input')
            data = json.loads(path.read_bytes())
            if not isinstance(data, dict):
                raise ValueError
        except (OSError, ValueError):
            audit.append({'file': str(path.relative_to(root)), 'reason': 'unreadable'})
            continue
        yield path, data


def _candidates(root, audit):
    latest = {}
    for path, trace in records(root, 'traces/*.json', audit):
        cards = trace.get('analysis_cards') or {}
        if not isinstance(cards, dict):
            audit.append({'file': path.name, 'reason': 'invalid_cards'})
            continue
        for key, card in cards.items():
            ref = {'event_id': key, 'file': path.name}
            if not isinstance(card, dict) or card.get('version') != 'match_analysis_v1':
                audit.append(dict(ref, reason='not_v1'))
                continue
            try:
                if card.get('event_id') != key or not key:
                    raise Exclude('identity_mismatch')
                if trace.get('reply_complete') is not True or trace.get('outcome', 'done') not in ('done', 'ok'):
                    raise Exclude('incomplete')
                start, end, tip = map(parse_time, (trace['started_at'], trace['ended_at'], card['commence_time']))
                if not start <= end < tip:
                    raise Exclude('not_pre_tip')
                if not card['sources'].get('odds'):
                    raise Exclude('missing_odds_reference')
                if any(parse_time(s) > end for s in card['sources'].values() if s):
                    raise Exclude('late_source_reference')
                # Also verify archive-level source metadata, not just the card's versions.
                for k, val in (trace.get('sources') or {}).items():
                    if k not in FILES or not val:
                        continue
                    stamps = (val.get('fetched_at'), val.get('capture_completed_at')) if isinstance(val, dict) else (val,)
                    if any(parse_time(s) > end for s in stamps if s):
                        raise Exclude('late_source_reference')
                    if card['sources'].get(k) and stamps[0] != card['sources'][k]:
                        raise Exclude('source_mismatch')
            except Exclude as exc:
                audit.append(dict(ref, reason=str(exc)))
                continue
            except (KeyError, ValueError, TypeError, AttributeError):
                audit.append(dict(ref, reason='invalid_metadata'))
                continue
            candidate = (start, path.name, card, trace['started_at'], trace['ended_at'], trace.get('sources') or {})
            previous = latest.get(key)
            if previous is None or start > previous[0]:
                if previous:
                    audit.append(dict(ref, file=previous[1], reason='duplicate'))
                latest[key] = candidate
            else:
                audit.append(dict(ref, reason='duplicate'))
    return latest


def timing(name, rec, end, *, witnessed, archived_exact=None):
    stamp = parse_time(rec['fetched_at'])
    exact = rec.get('capture_completed_at')
    mode = 'capture_completed_at'
    if archived_exact is not None:
        archived = parse_time(archived_exact)
        if exact is not None and parse_time(exact) != archived:
            raise Exclude('capture_mismatch')
        if exact is None and name in ('schedule','odds') and not stamp <= archived < stamp + timedelta(seconds=1):
            raise Exclude('capture_mismatch')
        exact, mode = archived_exact, 'archived_capture_completed_at'
    if exact is not None:
        upper = parse_time(exact)
        if upper < stamp:
            raise Exclude('invalid_capture')

    elif name in ('schedule', 'odds'):
        upper = stamp + timedelta(seconds=1)  # post-fetch, stored truncated to seconds
        mode = 'post_fetch_second_upper_bound'
    elif witnessed:
        upper, mode = end, 'seen_in_completed_pre_tip_card'  # NOT the request time
    else:
        raise Exclude('unproven_capture')
    if upper > end or stamp > end:
        raise Exclude('late_capture')
    return {'fetched_at': rec['fetched_at'], 'capture_completed_at': exact,
            'available_by': upper.isoformat(), 'basis': mode}


def odds_input(rec, old, meta, *, history=False):
    key = old['event_id']
    raw = [r for r in rec['raw_events'] if r.get('id') == key]
    if not (history and not raw):
        if len(raw) != 1 or (raw[0]['home_team'], raw[0]['away_team'], parse_time(raw[0]['commence_time'])) != (old['home'], old['away'], parse_time(old['commence_time'])):
            raise Exclude('history_identity_mismatch' if history else 'identity_mismatch')
    bound = parse_time(meta['available_by'])
    for event in raw:
        for book in event.get('bookmakers', []):
            for market in book.get('markets', []):
                if market['key'] in ('spreads','totals') and market.get('last_update'):
                    updated = parse_time(market['last_update'])
                    if updated > bound or (updated == bound and meta['basis'] == 'post_fetch_second_upper_bound'):
                        raise Exclude('late_history_quote' if history else 'late_quote')
    return dict(fetched_at=rec['fetched_at'], raw_events=raw)


def collect(root):
    audit, blobs, games = [], {}, []
    latest = _candidates(root, audit)
    index = {}
    for name, filename in FILES.items():
        versions = index[name] = {}
        for path, rec in records(root, f'{name}/*/{filename}.json', audit):
            stamp = rec.get('fetched_at')
            try:
                parse_time(stamp)
            except (TypeError, ValueError, AttributeError):
                audit.append({'file': str(path.relative_to(root)), 'reason': 'invalid_metadata'})
                continue
            if stamp in versions:
                versions[stamp] = None  # ambiguous source version, never guess
            else:
                versions[stamp] = rec
    def identity(card):
        return (us_date(card['commence_time']), card.get('home'), card.get('away'))
    identities = Counter(identity(row[2]) for row in latest.values())
    for key, (_, file, old, start, end_text, archive_sources) in sorted(latest.items()):
        end = parse_time(end_text)
        ref = {'event_id': key, 'file': file}
        used, content = {}, {}
        try:
            if identities[identity(old)] > 1:
                audit.append(dict(ref, reason='ambiguous_game_identity'))
                continue
            for name in FILES:
                stamp = old['sources'].get(name)
                if not stamp:
                    continue
                if stamp not in index[name]:
                    raise Exclude('missing_snapshot')
                rec = index[name][stamp]
                if rec is None:
                    raise Exclude('ambiguous_snapshot')
                archive = archive_sources.get(name)
                exact = archive.get('capture_completed_at') if isinstance(archive, dict) else None
                meta = timing(name, rec, end, witnessed=True, archived_exact=exact)
                if name == 'odds':
                    value = odds_input(rec, old, meta)
                    board = build_board(value, end)
                    matched = [e for e in board.events if e.id == key]
                    if len(matched) != 1 or (matched[0].home_team, matched[0].away_team, parse_time(matched[0].commence_time)) != (old['home'], old['away'], parse_time(old['commence_time'])):
                        raise Exclude('identity_mismatch')
                    e = matched[0]
                    if old.get('book') and not any(b.key == old['book'] for b in e.bookmakers):
                        raise Exclude('missing_book')
                    sig = market_signals(board,[e],old.get('book'),[])[key]
                    for field, market, k in [('consensus_total','total','consensus'),('consensus_home_point','spread','consensus_home_point')]:
                        if old.get(field) is not None and old[field] != sig.get(market, {}).get(k):
                            raise Exclude('consensus_mismatch')
                else:
                    fields = {'season': ('season','games'), 'schedule': ('dates','form_from','games'),
                              'injuries': ('teams','report_date'), 'team_stats': ('season','teams','method','season_type')}[name]
                    value = {k: rec[k] for k in (*fields, 'provider','fetched_at','capture_completed_at') if k in rec}
                    if name == 'injuries':
                        value['teams'] = {k:v for k,v in value['teams'].items() if k in (old['home'], old['away'])}
                    if name in ('schedule','season'):
                        day = us_date(old['commence_time']).isoformat()
                        value['games'] = [g if g['date'] < day else {k:v for k,v in g.items() if k not in ('home_score','away_score')}
                                          for g in value['games'] if g['date'] < day or name == 'schedule']
                h = digest(value)
                used[name] = dict(meta, blob=h, source_hash=digest(rec))
                content[h] = value
            # Reproduce V2's bounded history, including empty entries occupying a window slot.
            cutoff = parse_time(old['sources']['odds'])
            history: list[dict] = []
            name = 'history'
            for stamp in sorted(index['odds'], key=parse_time, reverse=True):
                if parse_time(stamp) >= cutoff:
                    continue
                if len(history) == HISTORY_LIMIT-1:
                    break
                rec = index['odds'][stamp]
                if rec is None:
                    raise Exclude('ambiguous_history')
                try:
                    meta = timing('odds', rec, cutoff, witnessed=False)
                except Exclude as exc:
                    audit.append(dict(ref, source='history', fetched_at=stamp, reason=str(exc)))
                    continue
                hist_events = build_board(odds_input(rec, old, meta, history=True), end).events
                lines = {e.id:event_lines(e) for e in hist_events}
                history.append(dict(meta, lines=lines, source_hash=digest(rec)))
            history.sort(key=lambda h: parse_time(h['fetched_at']))
            before = {k:old.get(k) for k in ('version','event_id','home','away','commence_time','book','consensus_home_point','consensus_total')}
            for m in ('spread','total'):
                before[m] = {k: old[m].get(k) for k in ('point','side','book','confidence','expected')} if old.get(m) else None
            games.append(dict(event_id=key, before=before, started_at=start, as_of=end_text, sources=used,
                              history=history[-(HISTORY_LIMIT-1):], file=file))
            blobs.update(content)
        except Exclude as exc:
            audit.append(dict(ref, reason=str(exc), source=name))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            audit.append(dict(ref, reason='invalid_snapshot', detail=type(exc).__name__))
    return dict(games=games, blobs=blobs, audit=audit,
                rotation=rotation.build_index(root / 'injuries' / 'previous_boxes'))


def predictions(inputs):
    rows = []
    for g in inputs['games']:
        key, old, at = g['event_id'], g['before'], parse_time(g['as_of'])
        sources = {k: inputs['blobs'][meta['blob']] for k,meta in g['sources'].items()}
        board = build_board(sources.pop('odds'), at)
        book = old['book']
        selection = OddsSelection(event_id=key, bookmaker_key=book) if book else None
        history = [(h['fetched_at'], h['lines']) for h in g['history']]
        new = build_payload(board, selection, history=history, as_of=at,
                            rotation_index=inputs.get('rotation'), **sources)['analysis'][key]
        rows.append(dict(event_id=key, as_of=g['as_of'], before=old, after=new))
    return rows


def summarize(rows):
    result: dict = {'replayed': len(rows)}
    for market in ('total', 'spread'):
        paired, verdicts = [], Counter()
        for r in rows:
            old, new, score = r['before'], r['after'], r['label']['score']
            a, b = old[market], new[market]
            line = new['consensus_total' if market == 'total' else 'consensus_home_point']
            if not (score and a and a.get('expected') and b and b['estimate'] is not None and line is not None):
                continue
            actual = sum(score) if market == 'total' else score[0]-score[1]
            paired.append((actual, a, b, line if market == 'total' else -line))
            if b['status'] == 'pass':
                verdicts['pass'] += 1
            else:
                sign = 1 if b['side'] in (old['home'], 'Over') else -1
                diff = (actual-b['point'])*sign if market == 'total' else actual*sign+b['point']
                verdicts['win' if diff > 0 else 'loss' if diff < 0 else 'push'] += 1
        avg = lambda values: round(fmean(values), 2) if paired else None
        result[market] = dict(n=len(paired), decisions=dict(verdicts),
            v1_mae=avg(abs(x-fmean(a['expected'])) for x,a,_,_ in paired), v2_mae=avg(abs(x-b['estimate']) for x,_,b,_ in paired),
            market_mae=avg(abs(x-line) for x,_,_,line in paired),
            v1_inside=sum(a['expected'][0]<=x<=a['expected'][1] for x,a,_,_ in paired),
            v2_inside=sum(b['expected'][0]<=x<=b['expected'][1] for x,_,b,_ in paired if b['expected']),
            v2_interval_n=sum(bool(b['expected']) for _,_,b,_ in paired))
    return result


def freeze(root: Path, dest: Path):
    from .labels import freeze_labels
    if dest.exists():
        raise FileExistsError(dest)
    inputs = collect(root)
    rows = predictions(inputs)  # no results available to prediction
    labels = freeze_labels(root, [r['before'] for r in rows])
    pack = dict(format=FORMAT, strategy='match_analysis_v2', engine=engine(),
                params=dict(min_games=forecast.MIN_GAMES, prior=forecast.PRIOR, min_errors=decision.MIN_ERRORS,
                            history_limit=HISTORY_LIMIT, stale_seconds=STALE_SECONDS),
                inputs=inputs, labels=labels, labels_version=digest(labels), prediction_hash=digest(rows),
                summary_hash=digest(summarize([dict(r,label=labels[r['event_id']]) for r in rows])))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        try:
            f.write(canonical({'batch_id': digest(pack), 'batch': pack})); f.flush(); os.fsync(f.fileno())
            os.link(f.name, dest)  # atomic publication, cannot overwrite an existing batch
        finally:
            Path(f.name).unlink(missing_ok=True)


def replay(dest: Path):
    envelope = json.loads(dest.read_bytes())
    pack = envelope['batch']
    if pack['format'] != FORMAT or digest(pack) != envelope['batch_id'] or pack['engine'] != engine():
        raise ValueError('批次内容或策略源码与固定版本不符')
    rows = predictions(pack['inputs'])
    if digest(rows) != pack['prediction_hash']:
        raise ValueError('逐场预测不符，不能当作原对照批次')
    for row in rows:
        row['label'] = pack['labels'][row['event_id']]
    summary = summarize(rows)
    if digest(summary) != pack['summary_hash']:
        raise ValueError('评分汇总不符，不能当作原对照批次')
    return dict(batch_id=envelope['batch_id'], labels_version=pack['labels_version'], rows=rows,
                summary=summary, audit=pack['inputs']['audit'])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('freeze','replay')); p.add_argument('batch', type=Path)
    p.add_argument('--rows', action='store_true', help='包含逐场卡、赛果与排除记录')
    args = p.parse_args()
    if args.action == 'freeze':
        freeze(PROJECT_ROOT/'data', args.batch)
    out = replay(args.batch)
    print(json.dumps(out if args.rows else {k:v for k,v in out.items() if k not in ('rows','audit')}, ensure_ascii=False, indent=2))
