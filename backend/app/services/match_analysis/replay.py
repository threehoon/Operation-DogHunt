"""只读重放 V1 归档：python -m app.services.match_analysis.replay [--event ID]。

只使用归档指明的赛前版本；赛果仅在两张卡都生成之后配对。没有匹配比分不计分。
"""
import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import fmean

from app.integrations.odds import PROJECT_ROOT
from app.schemas.chat import OddsSelection
from app.services.chat.context.payload import build_payload
from app.services.odds.board import build_board, parse_time
from app.services.odds.schedule import us_date
from app.services.odds.signals import board_lines


def eligible(trace: dict, card: dict) -> bool:
    if not trace.get('reply_complete') or card.get('version') != 'match_analysis_v1':
        return False
    try:
        start, end = parse_time(trace['started_at']), parse_time(trace['ended_at'])
        return (start <= end < parse_time(card['commence_time']) and bool(card['sources']['odds'])
                and all(parse_time(s) <= start for s in card['sources'].values() if s))
    except (TypeError, ValueError, AttributeError, KeyError):
        return False


def _records(paths):
    for path in sorted(paths):
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            continue
        if isinstance(record, dict):
            yield record


def pairs(root: Path):
    latest = {}
    for trace in _records((root/'traces').glob('*.json')):
        for key, card in (trace.get('analysis_cards') or {}).items():
            if eligible(trace, card):
                at = parse_time(trace['started_at'])
                if key not in latest or latest[key][0] < at:
                    latest[key] = (at, card)
    files = {name: {r['fetched_at']: r for r in _records((root/name).glob('*/'+filename+'.json'))}
             for name, filename in [('odds','snapshot'), ('season','season'), ('schedule','schedule'),
                                    ('team_stats','team_stats'), ('injuries','injuries')]}
    for key, (at, old) in latest.items():
        inputs = {}
        for name, versions in files.items():
            stamp = old['sources'].get(name)
            if not stamp:
                continue
            record = versions.get(stamp)
            if not record or parse_time(record.get('capture_completed_at') or stamp) > at:
                break
            inputs[name] = record
        else:
            board = build_board(inputs.pop('odds'), at)
            event = next((e for e in board.events if e.id == key), None)
            if not event or (event.home_team, event.away_team, event.commence_time) != (old['home'],old['away'],old['commence_time']):
                continue
            board = board.model_copy(update={'events':[event]})
            selection = OddsSelection(event_id=key, bookmaker_key=old['book']) if old.get('book') else None
            history = [(s, board_lines(build_board(r, at))) for s, r in files['odds'].items()
                       if parse_time(r.get('capture_completed_at') or s) <= parse_time(old['sources']['odds'])]
            data = build_payload(board, selection, history=sorted(history), as_of=at, **inputs)
            yield old, data['analysis'][key]


def report(root: Path) -> dict:
    cards = list(pairs(root))
    games = { (g['date'],g['home'],g['away']): (g['home_score'],g['away_score'])
              for season in _records((root/'season').glob('*/season.json')) for g in season['games']
              if g.get('home_score') and g.get('away_score') }
    result = {'replayed': len(cards)}
    for market in ('total','spread'):
        rows, verdicts = [], Counter()
        for old, new in cards:
            final = games.get((us_date(old['commence_time']).isoformat(),old['home'],old['away']))
            first, second = old[market], new[market]
            line = old['consensus_total'] if market == 'total' else old['consensus_home_point']
            if not (final and first and second and first.get('expected')) or second['estimate'] is None or line is None:
                continue
            actual = sum(final) if market == 'total' else final[0]-final[1]
            baseline = line if market == 'total' else -line
            rows.append((actual, first, second, baseline))
            if second['status'] == 'pass':
                verdicts['pass'] += 1
            else:
                sign = 1 if second['side'] in ('Over',old['home']) else -1
                diff = (actual-second['point'])*sign if market == 'total' else actual*sign+second['point']
                verdicts['win' if diff > 0 else 'loss' if diff < 0 else 'push'] += 1
        if rows:
            intervals = [(x,b) for x,_,b,_ in rows if b['expected']]
            result[market] = dict(n=len(rows), decisions=dict(verdicts),
                v1_mae=round(fmean(abs(x-fmean(a['expected'])) for x,a,_,_ in rows),2),
                v2_mae=round(fmean(abs(x-b['estimate']) for x,_,b,_ in rows),2),
                market_mae=round(fmean(abs(x-m) for x,_,_,m in rows),2),
                v1_inside=sum(a['expected'][0] <= x <= a['expected'][1] for x,a,_,_ in rows),
                v2_inside=sum(b['expected'][0] <= x <= b['expected'][1] for x,b in intervals),
                v2_interval_n=len(intervals))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--event')
    event_id = parser.parse_args().event
    data = PROJECT_ROOT/'data'
    if event_id:
        pair = next((pair for pair in pairs(data) if pair[0]['event_id'] == event_id), None)
        if not pair:
            parser.error('没有该场可重放的 V1 赛前记录')
        print(json.dumps(dict(before=pair[0], after=pair[1]), ensure_ascii=False))
    else:
        print(json.dumps(report(data), ensure_ascii=False, indent=2))
