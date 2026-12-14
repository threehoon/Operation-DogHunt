"""P0-03：只在研究输出中移除一个已知限制。缺可执行报价时不产生方向或赛果。"""
import argparse
from collections import Counter
import json
from math import isfinite
from pathlib import Path

from app.services.odds.board import parse_time, STALE_SECONDS
from .diagnostics import inspect, RULES


def number(value):
    return type(value) in (int,float) and isfinite(value)


def shadow(row):
    """用当时固定平台、真实双边同线和价格，构造不看赛果的影子方向。"""
    q = row['quote']; c = row['choice']; spread = row['market']=='spread'
    if not c or not q or not row['book'] or q.get('key') != row['market']+'s':
        return None,'no_quote'
    try:
        at = parse_time(row['as_of']); tip=parse_time(row['tip'])
        snap=parse_time(row['sources']['odds']['fetched_at']); updated=parse_time(q['last_update'])
        if not updated <= snap <= at < tip or (at-updated).total_seconds()>STALE_SECONDS or 'QUOTE_TIME' in row['gates']:
            return None,'quote_time'
    except (TypeError,KeyError,ValueError,AttributeError):
        return None,'quote_time'
    pos, neg = (row['home'],row['away']) if spread else ('Over','Under')
    outcomes = q.get('outcomes') or []
    pair={o.get('name'):o for o in outcomes}
    if len(outcomes)!=2 or set(pair)!={pos,neg}:
        return None,'no_pair'
    if any(not number(o.get('point')) for o in outcomes):
        return None,'no_line'
    line=pair[pos]['point']
    if pair[neg]['point']!=(-line if spread else line):
        return None,'line_mismatch'
    if any(not number(o.get('price')) or o['price']<=1 for o in outcomes):
        return None,'no_price'
    estimate=c.get('estimate'); threshold=-line if spread else line
    if not number(estimate):
        return None,'no_estimate'
    if estimate==threshold:
        return None,'on_line'
    side=pos if estimate>threshold else neg
    return dict(side=side,point=pair[side]['point'],price=pair[side]['price'],threshold=threshold),None


def simulate(row, removed):
    c=row['choice'] or {}; gates=set(row['gates'])
    if c.get('status')=='lean':
        group='original_lean'
    elif gates=={removed} and removed!='UNMAPPED':
        group='only_removed'
    else:
        group='still_blocked'
    bet, missing=shadow(row)
    out=dict(group=group, original=c.get('status'), original_side=c.get('side'), removed=removed,
             remaining=sorted(gates-{removed}), shadow_side=bet['side'] if bet else None, shadow_quote=bet,
             has_final=row['label']['score'] is not None, missing=missing, result=None)
    if group!='only_removed' or not bet:
        return out
    score=row['label']['score']
    if score is None:
        return dict(out,missing='no_final')
    if row['market']=='spread':
        margin=(score[0]-score[1])*(1 if bet['side']==row['home'] else -1)+bet['point']
    else:
        margin=(sum(score)-bet['point'])*(1 if bet['side']=='Over' else -1)
    return dict(out,result='win' if margin>0 else 'loss' if margin<0 else 'push')


def experiment(path, only=None):
    original=inspect(path); codes=sorted({r[1] for r in RULES}|{'NO_QUOTE'})
    if only is not None and only not in codes:
        raise ValueError('未知限制编号：'+only)
    summary, rows = {}, []
    for code in ([only] if only else codes):
        for market in ('spread','total'):
            simulated=[dict(event_id=r['event_id'],market=market,**simulate(r,code)) for r in original['rows'] if r['market']==market]
            rows.extend(simulated)
            results=Counter(s['result'] for s in simulated if s['result']); groups=Counter(s['group'] for s in simulated)
            missing=Counter(s['missing'] for s in simulated if s['group']=='only_removed' and s['missing'])
            summary.setdefault(code,{})[market]=dict(n=len(simulated),groups=dict(groups),no_final=sum(not s['has_final'] for s in simulated),new_scored=sum(results.values()),
                win=results['win'],loss=results['loss'],push=results['push'],new_missing=dict(missing),
                shadow_unavailable=dict(Counter(s['missing'] for s in simulated if s['shadow_side'] is None)))
    return dict(batch_id=original['batch_id'],kind='historical_single_gate_simulation',summary=summary,rows=rows)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('batch',type=Path);p.add_argument('--remove');p.add_argument('--event')
    a=p.parse_args(); x=experiment(a.batch,a.remove)
    print(json.dumps([r for r in x['rows'] if r['event_id']==a.event] if a.event else x['summary'],ensure_ascii=False,indent=2))
