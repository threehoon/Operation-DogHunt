"""把独立比分、反证与报价分开。中心情景跨线决定能否保留方向，压力测试只披露，不按理由投票。"""
from math import floor, sqrt
from statistics import quantiles

from app.schemas.odds import OddsEvent
from app.services.match_analysis.card import OVER, SPREAD, TOTAL, UNDER, Decision
from app.services.match_analysis.forecast import Fit

MIN_ERRORS = 80  # 最低经验分布样本，非准确率承诺


def matchup(model: Fit, home: str, away: str, efficiency: dict, league: float | None,
            evidence: list[str], missing: list[str]) -> dict[str, list[dict]]:
    cases: dict[str, list[dict]] = {TOTAL: [], SPREAD: []}

    def scenario(label: str, h: float, a: float, stress: bool = False) -> None:
        # stress 是标准化压力测试，只披露、不参与情景跨线否决。
        for key, value in ((TOTAL, h+a), (SPREAD, h-a)):
            cases[key].append({'label': label, 'value': round(value, 1), 'stress': stress})

    base = model.predict(home, away)
    if not base:
        missing.append('双方各至少 8 场赛前完赛比分')
        return cases
    h, a = base
    evidence.append(f'主 / 客各 {len(model.rows[home])} / {len(model.rows[away])} 场，联盟 {model.games} 场。'
                    f'按对手和主客场修正：主 {h:.1f}，客 {a:.1f}。')
    evidence.append(f'主队得分：联盟主场 {model.home_avg:.1f} ＋ 本队进攻 {model.attack[home]:+.1f} ＋ 对手失分 {model.allowed[away]:+.1f}；'
                    f'客队：{model.away_avg:.1f}、{model.attack[away]:+.1f}、{model.allowed[home]:+.1f}（展示值取整到一位）。')
    hf, ha = model.recent(home)
    af, aa = model.recent(away)
    evidence.append(f'最近至多 10 场得 / 失分：主 {hf:.1f} / {ha:.1f}，客 {af:.1f} / {aa:.1f}。')
    scenario('近况攻守交叉', (hf+aa)/2, (af+ha)/2)
    scenario('中立场假设', h-(model.home_avg-model.away_avg)/2, a+(model.home_avg-model.away_avg)/2)
    nh, ph = model.peers(home, away)
    na, pa = model.peers(away, home)
    if ph is not None and pa is not None:
        evidence.append(f'面对失分水平接近本场对手的球队：主 {nh} 场得 {ph:.1f}，客 {na} 场得 {pa:.1f}。')
        scenario('同档防守对手', ph, pa)
    else:
        missing.append(f'同档防守样本不足（主 {nh} / 客 {na}，每队至少 4 场）')
    left, right = efficiency.get('home') or {}, efficiency.get('away') or {}
    if not league or not efficiency.get('projection'):
        missing.append('有效的联盟与两队回合、攻防效率')
        return cases
    # 效率以每百回合计；以联盟为基准交叉，区别于旧版简单算术平均。
    hr = left['off_rating'] * right['def_rating'] / league
    ar = right['off_rating'] * left['def_rating'] / league
    pace = (left['pace']+right['pace'])/2
    evidence.append(f'每百回合：主攻 {left["off_rating"]} × 客防 {right["def_rating"]} ÷ 联盟 {league:.1f} ≈ {hr:.1f}；'
                    f'客攻 {right["off_rating"]} × 主防 {left["def_rating"]} ÷ 联盟 ≈ {ar:.1f}。')
    scenario(f'攻防交叉 · {pace:.1f} 回合', hr*pace/100, ar*pace/100)
    for label, speed in [('慢队节奏', min(left['pace'],right['pace'])), ('快队节奏', max(left['pace'],right['pace']))]:
        if speed != pace:
            scenario(f'{label} · {speed:g} 回合', hr*speed/100, ar*speed/100)
    for name, offense, defense, own_home in [('主', left, right, True), ('客', right, left, False)]:
        shooting, allowed = offense.get('efg_pct'), defense.get('opp_efg_pct')
        if shooting is None or allowed is None:
            missing.append(f'{name}队有效命中率对位')
            continue
        evidence.append(f'{name}队有效命中率 {shooting:g}%，对手允许 {allowed:g}%。')
        # 标准化压力测试：假设每百回合出手 100 次、罚球不变，只改变一侧的 eFG%。
        # 不用缺失的真实 FGA 伪造得分，也不将该修正叠加进中心估计。
        delta = 2 * pace * (allowed-shooting) / 100
        scenario(f'{name}队按对手限制命中率（每回合一投）', h+delta if own_home else h, a if own_home else a+delta, stress=True)
    return cases


def _lower_bound(wins: int, n: int) -> float:
    # Wilson 下界作为保守筛选，不声称历史误差独立同分布或实盘已校准。
    z = 1.96
    p = wins/n
    return (p+z*z/(2*n)-z*sqrt((p*(1-p)+z*z/(4*n))/n))/(1+z*z/n)


def decide(event: OddsEvent, book: str | None, market: str, consensus: float | None,
           model: Fit, scenarios: list[dict], blockers: list[str]) -> Decision | None:
    spread = market == SPREAD
    positive = event.home_team if spread else OVER
    negative = event.away_team if spread else UNDER
    quotes = []
    for platform in event.bookmakers:
        if book and platform.key != book:
            continue
        for line in platform.markets:
            if line.key != ('spreads' if spread else 'totals'):
                continue
            pair = {o.selection: o for o in line.outcomes}
            if positive not in pair or negative not in pair:
                continue
            point = pair[positive].point
            if pair[negative].point != (-point if spread else point):
                continue
            quotes.append((abs(point-(consensus if consensus is not None else point)), platform.key, point, pair))
    if not quotes:
        return None
    # 未选平台取最接近中位数的一家，不能先知道方向再挑线。
    _, platform_key, point, outcomes = min(quotes, key=lambda q: q[:2])
    threshold = -point if spread else point
    reasons = list(blockers)
    stress_note = ''
    errors = model.errors[market]
    result = Decision(market, 'Pass', point, platform_key, '未评级', '', scenarios=scenarios, sample=len(errors))
    if not (scores := model.predict(event.home_team, event.away_team)):
        reasons.append('完赛样本不足，无法独立估计')
    else:
        estimate = round(scores[0]-scores[1] if spread else sum(scores), 1)
        result.estimate = estimate
        direction = 1 if estimate > threshold else -1
        side = positive if direction == 1 else negative
        # 只有中心情景能否决方向；标准化压力测试跨线只披露，不参与否决。
        contrary = [s for s in scenarios if not s.get('stress') and (s['value']-threshold)*direction <= 0]
        stress = [s for s in scenarios if s.get('stress') and (s['value']-threshold)*direction <= 0]
        if stress:
            listed = '、'.join(f'{s["label"]} {s["value"]:g}' for s in stress)
            stress_note = f'压力测试跨线（仅披露，不参与否决）：{listed}，对照 {threshold:g}'
        if estimate == threshold:
            reasons.append('估计与盘口相同')
        elif contrary:
            first = max(contrary, key=lambda s: abs(s['value']-threshold))
            reasons.append(f'情景跨线：{first["label"]} {first["value"]:g}，对照 {threshold:g}')
        if len(errors) < MIN_ERRORS:
            reasons.append(f'滚动误差仅 {len(errors)} 场，需至少 {MIN_ERRORS} 场')
        else:
            cuts = quantiles(errors, n=10, method='inclusive')
            result.expected = [round(estimate+cuts[i], 1) for i in (0, -1)]
            label = '主队净胜' if spread else '总分'
            result.expected_text = f'{label} {result.expected[0]:g} 至 {result.expected[1]:g}（历史误差 P10–P90）'
            margins = [(floor(estimate+e+0.5)-threshold)*direction for e in errors]
            wins, losses = sum(x > 0 for x in margins), sum(x < 0 for x in margins)
            n = wins+losses
            price = outcomes[side].price
            result.distribution = dict(above=sum(m*direction > 0 for m in margins), below=sum(m*direction < 0 for m in margins),
                                       push=len(errors)-n, threshold=threshold)
            if not price or price <= 1:
                reasons.append('缺有效赔率')
            elif n < MIN_ERRORS or _lower_bound(wins, n) <= 1/price:
                reasons.append('扣除走盘后，经验频率的保守下界未超过赔率门槛')
            if not reasons:
                result.status, result.side, result.point = 'lean', side, outcomes[side].point
                result.confidence = '低'
                result.probability = round(wins/n, 4)
                result.basis = ['opponent_adjusted', 'rolling_errors']
                result.confidence_reason = f'情景同向，历史误差重放 {wins}/{n}，未校准，非实盘胜率'
                if stress_note:
                    result.confidence_reason += f'；{stress_note}'
    if reasons:
        result.confidence_reason = '；'.join(dict.fromkeys(reasons + ([stress_note] if stress_note else [])))
    return result
