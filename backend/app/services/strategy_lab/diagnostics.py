"""P0-02：只解释冻结的 V2 原卡。理由文本随策略指纹固定；未识别理由不放行。"""
import argparse
from collections import Counter
import json
import re
from pathlib import Path

from . import batch

# Stable identifiers are independent of names, numbers and the number of messages for one gate.
RULES = (
    (('盘口时间失效','该玩法报价过期'), 'QUOTE_TIME','过期或时点不明','核对同平台双边报价、快照及玩法更新时间'),
    (('出场或轮换影响待核',), 'ROTATION','资料缺失','核对列名球员的赛前出场、预计分钟与轮换'),
    (('一方未列伤病',), 'INJURY_LIST','资料缺失','补双方赛前伤病名单'),
    (('需更新伤病',), 'INJURY_SOURCE','缺失或过期','补当时有效的双队伤病版本'),
    (('情景跨线',), 'SCENARIO','情景冲突','核对越线情景依据，不事后挑情景'),
    (('扣除走盘后',), 'PRICE_EVIDENCE','证据不足','核对经验分布、非走盘样本及该侧十进制赔率'),
    (('滚动误差仅',), 'ERROR_SAMPLE','证据不足','增加赛前已完赛的独立滚动误差样本'),
    (('体能不对称',), 'REST','证据不足','核对休息差及经独立验证的体能修正'),
    (('同档防守样本不足',), 'PEERS','证据不足','核对双方同档防守样本数'),
    (('共识变动',), 'MOVEMENT','情景冲突','核对开盘至当时的变动及当时消息'),
    (('双方各至少','完赛样本不足'), 'TEAM_SAMPLE','证据不足','补赛前完赛比分，不含本场'),
    (('有效的联盟与两队',), 'EFFICIENCY','资料缺失','补同季联盟与双方的回合和攻防效率'),
    (('主队有效命中率对位','客队有效命中率对位'), 'SHOOTING','资料缺失','补攻守双方的有效命中率'),
    (('赛程未匹配',), 'SCHEDULE','资料缺失','核对赛程与主客队'),
    (('已过开赛时间',), 'AFTER_TIP','过期或时点不明','无可补的赛前判断'),
    (('估计与盘口相同',), 'ON_LINE','证据不足','此估计无方向'),
    (('缺有效赔率',), 'PRICE','资料缺失','补固定平台的赛前赔率'),
)


MESSAGES = re.compile('|'.join((
    '盘口时间失效，请更新|该玩法报价过期或时间无法核实|出场或轮换影响待核：.+',
    '一方未列伤病，需核实名单|需更新伤病|情景跨线：.+，对照 .+',
    '扣除走盘后，经验频率的保守下界未超过赔率门槛|滚动误差仅 [0-9]+ 场，需至少 [0-9]+ 场',
    '体能不对称，尚无可靠修正|同档防守样本不足（主 [0-9]+ / 客 [0-9]+，每队至少 4 场）',
    '共识变动，需复核最新消息|双方各至少 8 场赛前完赛比分|完赛样本不足，无法独立估计',
    '有效的联盟与两队回合、攻防效率|[主客]队有效命中率对位|赛程未匹配|已过开赛时间，仅作档案|估计与盘口相同|缺有效赔率',
)))


def blockers(choice):
    if choice is None:
        return {'NO_QUOTE':dict(category='资料缺失',need='补赛前双边同线报价',triggers=['玩法没有有效双边盘口'])}
    if choice['status'] == 'lean':
        return {}
    gates = {}
    for text in choice['confidence_reason'].split('；'):
        code, category, need = next(((c,k,n) for prefixes,c,k,n in RULES if text.startswith(prefixes) and MESSAGES.fullmatch(text)),
                                     ('UNMAPPED','待复核','人工核对原卡规则，不自动解除'))
        gate = gates.setdefault(code, dict(category=category, need=need, triggers=[]))
        gate['triggers'].append(text)
    return gates


def counts(rows):
    occurrences, unique, combos = Counter(), Counter(), Counter()
    for r in rows:
        codes = sorted(r['gates'])
        occurrences.update(codes)
        if len(codes) == 1:
            unique.update(codes)
        if codes:
            combos['+'.join(codes)] += 1
    return dict(n=len(rows), occurrences=dict(occurrences), unique=dict(unique), combinations=dict(combos))


# The original batch reader deliberately pins even *writers*. Keep that
# command strict. Only this report can certify a collector-only revision, and
# only after recomputing every prediction and the complete scoring summary.
CONTROL_ID = '479849cd0fc0accdebbf02d47212f0cc0b465af7f407c7553c1cda7fc2da0faa'
_VERIFIED_WRITERS = {
    'backend/app/services/odds/injuries.py': 'fe34daac60c09b3f2632aafa320742931dece33bddb60ab5c985fac4ffd085a7',
    'backend/app/services/odds/schedule.py': '399c1fd2074b91820ef67402a4dcbeffc803a1a8972d608509a28ab3627e790b',
    'backend/app/services/odds/team_stats.py': '823f4a7ee0a7e53a698b01f175e9215c8bf0cc956eec92c485c73bca543655d4',
}


def verified_control(path):
    envelope = json.loads(path.read_bytes())
    pack = envelope['batch']
    if envelope.get('batch_id') != CONTROL_ID or pack['engine'] == batch.engine():
        return batch.replay(path)
    if (pack['format'] != batch.FORMAT or batch.digest(pack) != CONTROL_ID or
            batch.engine() != (pack['engine'] | _VERIFIED_WRITERS)):
        raise ValueError('unverified strategy or control revision')
    rows = batch.predictions(pack['inputs'])
    if batch.digest(rows) != pack['prediction_hash']:
        raise ValueError('control predictions differ after collector update')
    for row in rows:
        row['label'] = pack['labels'][row['event_id']]
    summary = batch.summarize(rows)
    if batch.digest(summary) != pack['summary_hash']:
        raise ValueError('control scores differ after collector update')
    return dict(batch_id=CONTROL_ID, labels_version=pack['labels_version'], rows=rows,
                summary=summary, audit=pack['inputs']['audit'])


def inspect(path):
    verified = verified_control(path)
    envelope = json.loads(path.read_bytes())
    if batch.digest(envelope['batch']) != verified['batch_id']:
        raise ValueError('读取期间批次变化')
    inputs = envelope['batch']['inputs']
    games = {g['event_id']:g for g in inputs['games']}
    rows = []
    for row in verified['rows']:
        card = row['after']; g = games[row['event_id']]; meta = g['sources']['odds']
        odds = inputs['blobs'][meta['blob']]['raw_events'][0]
        for market in ('total','spread'):
            choice = card[market]; book = choice['book'] if choice else card['book']
            # Pass stores the home handicap. A lean stores the selected side's line.
            quote = None
            if choice:
                side = choice['side'] if choice['status'] == 'lean' else (card['home'] if market == 'spread' else 'Over')
                matches = [m for b in odds['bookmakers'] if b['key'] == book
                           for m in b['markets'] if m['key'] == market + 's'
                           and any(o.get('name') == side and o.get('point') == choice['point']
                                   for o in m['outcomes'])]
                if len(matches) == 1:
                    quote = matches[0]
            # Both human triggers and exact inputs are retained; never read a live snapshot for details.
            rows.append(dict(event_id=row['event_id'], market=market, as_of=row['as_of'], home=card['home'], away=card['away'],
                tip=card['commence_time'], book=book, quote=quote, before=row['before'][market], choice=choice,
                consensus=card['consensus_total' if market=='total' else 'consensus_home_point'],
                gates=blockers(choice), sources=g['sources'], history=g['history'], evidence=card['evidence'],
                factors=card['factors'], checks=card['checks'], label=row['label']))
    summary = {}
    for m in ('total','spread'):
        subset = [r for r in rows if r['market']==m]
        summary[m] = {'all':counts(subset),'scored':counts([r for r in subset if r['label']['score'] is not None])}
    return dict(batch_id=verified['batch_id'],rows=rows,summary=summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('batch',type=Path); parser.add_argument('--event')
    args = parser.parse_args(); report = inspect(args.batch)
    print(json.dumps([r for r in report['rows'] if r['event_id']==args.event] if args.event else report['summary'], ensure_ascii=False,indent=2))
