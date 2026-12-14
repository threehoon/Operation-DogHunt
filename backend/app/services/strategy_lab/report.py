"""P0-04: build a local, read-only report from verified control batches."""
import argparse
from collections import Counter
import os
from pathlib import Path
from statistics import fmean
import tempfile

from .ablation import shadow, simulate
from .diagnostics import inspect
from .report_view import render


def verdict(market, home, away, side, point, score):
    if side not in ((home, away) if market == 'spread' else ('Over', 'Under')):
        raise ValueError('方向与玩法或对阵不符')
    if market == 'spread':
        margin = (score[0] - score[1]) * (1 if side == home else -1) + point
    else:
        margin = (sum(score) - point) * (1 if side == 'Over' else -1)
    return 'win' if margin > 0 else 'loss' if margin < 0 else 'push'


def comparison(r):
    choice, old = r['choice'] or {}, r['before'] or {}
    score, market = r['label']['score'], r['market']
    line = r['consensus']
    actual = None if score is None else (sum(score) if market == 'total' else score[0] - score[1])
    baseline = -line if market == 'spread' and line is not None else line
    _, problem = shadow(r)
    quote_state = 'valid' if problem in (None, 'on_line', 'no_estimate') else problem
    status = choice.get('status')
    side = choice.get('side') if status == 'lean' else None
    eligible = quote_state == 'valid' and status in ('lean', 'pass')
    result = None
    if eligible and status == 'lean':
        if not any(o['name'] == side and o['point'] == choice['point'] for o in r['quote']['outcomes']):
            raise ValueError('原卡与双边报价不符')
        if score is not None:
            result = verdict(market, r['home'], r['away'], side, choice['point'], score)
    return dict(event_id=r['event_id'], home=r['home'], away=r['away'], as_of=r['as_of'],
                book=r['book'], old_book=old.get('book'), score=score, actual=actual,
                market=baseline, v1=fmean(old['expected']) if old.get('expected') else None,
                v2=choice.get('estimate'), v2_status=status, quote_state=quote_state,
                quotes=(r['quote'] or {}).get('outcomes', []), eligible=eligible,
                side=side, result=result, scenarios=choice.get('scenarios') or [], gates=r['gates'],
                simulation=[simulate(r, code) for code in sorted(r['gates']) if code != 'UNMAPPED'])


def summary(rows, version):
    paired = [r for r in rows if r['paired']]
    intervals = [r for r in rows if r['actual'] is not None and r['interval']]
    eligible = [r for r in rows if r['eligible']]
    outcomes = Counter(r['result'] for r in eligible)
    settled = outcomes['win'] + outcomes['loss']
    n = len(rows)
    scored = sum(r['score'] is not None for r in rows)
    return dict(n=n, scored=scored, no_final=n-scored, error_n=len(paired),
                mae=round(fmean(r['error'] for r in paired), 2) if paired else None,
                bias=round(fmean(r['estimate'] - r['actual'] for r in paired), 2) if paired else None,
                interval_n=len(intervals), inside=sum(r['interval'][0] <= r['actual'] <= r['interval'][1] for r in intervals),
                no_interval=sum(not r['interval'] for r in rows),
                no_estimate=sum(r['estimate'] is None for r in rows),
                missing_quote=sum(r['quote_state'] not in ('valid', 'quote_time') for r in rows),
                stale_quote=sum(r['quote_state'] == 'quote_time' for r in rows),
                unusable_leans=sum(r['status'] == 'lean' and not r['eligible'] for r in rows),
                decision_n=len(eligible), decisions=sum(r['status'] == 'lean' for r in eligible) if version == 'v2' else None,
                wins=outcomes['win'], losses=outcomes['loss'], pushes=outcomes['push'],
                hit_rate=outcomes['win']/settled if settled else None)


def views(rows):
    result = {}
    for market in ('spread', 'total'):
        games = [r for r in rows if r['market'] == market]
        base = [comparison(r) for r in games]
        result[market] = {}
        for v in ('v1', 'v2', 'market'):
            details = []
            for r, game in zip(base, games):
                chosen = {'v1': game['before'], 'v2': game['choice'], 'market': None}[v] or {}
                paired = all(r[k] is not None for k in ('actual', 'v1', 'v2', 'market'))
                error = abs(r[v] - r['actual']) if r[v] is not None and r['actual'] is not None else None
                item = dict(r, estimate=r[v], paired=paired, error=error, interval=chosen.get('expected'),
                            status=r['v2_status'] if v == 'v2' else '仅对照')
                if v != 'v2':
                    item.update(side=None, result=None, eligible=False)
                details.append(item)
            result[market][v] = dict(rows=details, summary=summary(details, v))
    return result


def export(paths, dest):
    if dest.exists():
        raise FileExistsError(dest)
    if dest.suffix.lower() != '.html':
        raise ValueError('输出应为新 HTML 文件')
    batches = []
    for path in paths:
        verified = inspect(path)
        if any(b['id'] == verified['batch_id'] for b in batches):
            raise ValueError('批次重复')
        batches.append(dict(id=verified['batch_id'], views=views(verified['rows'])))
    html = render(dict(batches=batches))
    with tempfile.NamedTemporaryFile(dir=dest.parent) as tmp:
        tmp.write(html.encode('utf-8'))
        tmp.flush()
        os.link(tmp.name, dest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batches', type=Path, nargs='+')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    export(args.batches, args.output)
    print(args.output.resolve())
