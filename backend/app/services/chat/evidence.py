"""单场聊天的赛前证据。分档描述估算一致性，独立于价格、程序评级和正式记录。"""
from statistics import fmean, median, quantiles

from app.services.match_analysis.decision import MIN_ERRORS
from app.services.odds.board import finite_number, parse_time


def model_card(card):
    """聊天只参考原程序的风险原因，不从固定研究版本继承信心标签和休息差简写。"""
    if card.get("version") != "match_analysis_v2":
        return card
    view = dict(card)
    for market in ("spread", "total"):
        if row := card.get(market):
            view[market] = {k: v for k, v in row.items() if k != "confidence"}
    view["factors"] = [r for r in card.get("factors", []) if r.get("key") != "rest"]
    view["evidence"] = [s for s in card.get("evidence", []) if not s.startswith("没有休息差")]
    return view


def cross(home, away):
    """双方近期得分与对手失分交叉，输出主减客和双方合计。"""
    hf, ha = home
    af, aa = away
    h, a = (hf+aa)/2, (af+ha)/2
    return dict(spread=round(h-a, 1), total=round(h+a, 1))


def measure(model, home, away, x, y, errors):
    """同一批比赛、同一时点比较两个基准。先算当日全部误差，再由调用方更新模型。"""
    if min(len(model.rows.get(t, ())) for t in (home, away)) < 10:
        return
    h, a = model.predict(home, away)
    recent = cross(model.recent(home), model.recent(away))
    for key, prediction, final in (("spread", h-a, x-y), ("total", h+a, x+y)):
        errors[key].append((abs(round(prediction, 1)-final), abs(recent[key]-final)))


def errors_summary(rows):
    if not rows:
        return dict(games=0)
    season, recent = zip(*rows)
    result = dict(games=len(rows), season_mae=round(fmean(season), 1), recent_mae=round(fmean(recent), 1),
                  season_median=round(median(season), 1))
    if len(rows) >= MIN_ERRORS:
        result["season_q25"] = round(quantiles(season, n=4, method="inclusive")[0], 1)
    return result


def support(payload, key, market, refs, estimate=None):
    """用本季滚动误差给估分分歧一个量级。非命中率，不能据此选边或解除观望。"""
    comparison = payload.get("recent_comparison") or {}
    sample = (comparison.get("errors") or {}).get(market, {})
    if not refs:
        return None
    if not {"赛季", "近况"} <= refs.keys():
        return dict(level="低", reason="缺少赛季和近期两套可比较的估分")
    if "season_q25" not in sample or sample["games"] < MIN_ERRORS:
        return dict(level="低", reason=f"同场可复算的历史样本不足 {MIN_ERRORS} 场")
    teams = [comparison[side] for side in ("home", "away")]
    if any(t["last10"]["games"] < 10 for t in teams):
        return dict(level="低", reason="两队还没有凑齐各自的近十场")
    # 不将快慢节奏、同档对手等压力测试当独立预测。节奏试算只检验总分。
    names = [k for k in ("赛季", "近况", "攻防效率", "近期节奏") if k in refs]
    values = [refs[k] for k in names]
    if estimate is not None and not min(values) <= estimate <= max(values):
        names.append("主判")
        values.append(estimate)
    gap = round(max(values)-min(values), 1)
    typical = sample["season_median"]
    reason = f'{"、".join(names)}相差最多 {gap:g} 分，赛季基准历史误差中位数 {typical:g} 分'
    result = dict(level="中", reason=reason, range=gap, **sample)
    if gap > typical:
        return dict(result, level="低")
    if market == "spread" and min(values) <= 0 <= max(values):
        return dict(result, level="低", reason=reason+"，胜方不一致或打平")
    split = comparison.get("split_estimates", {})
    # 前后五场是稳定性检查，不能再与近十场相加。分歧大且近期不稳时不以平均数掩盖变化。
    if split:
        delta = round(abs(split["last5"][market]-split["previous5"][market]), 1)
        if delta > typical:
            return dict(result, level="低" if gap > sample["season_q25"] else "中",
                        reason=reason+f"，前后五场相差 {delta:g} 分")
    if gap > sample["season_q25"] or "攻防效率" not in names:
        return result
    # 高档还需两个不重叠窗口稳定、赛程和双方本场报告都能核实。
    if not split or (market == "spread" and any(split[w][market]*values[0] <= 0 for w in ("last5", "previous5"))):
        return dict(result, reason=reason+"，前后五场未能相互印证")
    injuries = payload.get("injuries") or {}
    report = (injuries.get("events") or {}).get(key) or {}
    rest = ((payload.get("schedule_rest") or {}).get("events") or {}).get(key) or {}
    if (injuries.get("stale") or injuries.get("fallback_only") or report.get("provider") != "NBA"
            or not all((report.get(side) or {}).get("submitted") is True for side in ("home", "away"))
            or rest.get("listed_in_schedule") is not True or rest.get("status") != "available"):
        return dict(result, reason=reason+"，赛程或两队名单尚未核齐")
    return dict(result, level="高", reason=reason+"，前后五场也接近")


def _pair(row):
    return f'{row["scored"]:g} / {row["allowed"]:g}' if row.get("games") else None


def _minutes(team, boxes, cutoff):
    """只列同日同对手、同主客关系且确认登场的上一场分钟。"""
    if not team["games_log"]:
        return None
    game = team["games_log"][0]
    home, away = team["team"], game["opponent"]
    if not game["home"]:
        home, away = away, home
    matches = [b for b in boxes if b.get("status") == "matched" and b.get("single_source") is True
               and b.get("team") == team["team"] and b.get("game_date") == game["date"]
               and b.get("home") == home and b.get("away") == away]
    if len(matches) != 1:
        return None
    box = matches[0]
    try:
        stamp = parse_time(box["fetched_at"])
        if stamp > cutoff or stamp.date().isoformat() < game["date"]:
            return None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    players = [(p["minutes"], p["player"]) for p in box.get("players") or []
               if p.get("played") is True and type(p.get("minutes")) is int and 0 < p["minutes"] <= 99
               and isinstance(p.get("player"), str) and p["player"].strip()]
    if not players or len({name for _, name in players}) != len(players):
        return None
    return "、".join(f"{name} {minutes} 分钟" for minutes, name in sorted(players, reverse=True)[:3])


def _player_line(p):
    dates = '、'.join(day[5:] for day in p['dates_et'])
    volume = f"场均出手 {p['fga_pg']:g} 次。" if 'fga_pg' in p else ''
    text = (f"{p['player']} · {p['games']}场（{dates}）场均 {p['mpg']:g} 分钟、{p['ppg']:g} 分。"
            f"{volume}合计 {p['pts']} 分，投篮 {p['fga']} 次（三分 {p['fg3m']}/{p['fg3a']}），"
            f"罚球 {p['fta']} 次，{p['ast']}助攻、{p['tov']}失误")
    if 'ts_pct' in p:
        text += f"，真实命中率 {p['ts_pct']:g}%"
    if 'estimated_usg_pct' in p:
        text += f"，估算使用率 {p['estimated_usg_pct']:g}%"
    return text


def panel(payload, key, now):
    """输出用于网页归档的紧凑对照表。使用原始快照，缺值不补零。"""
    comparison = payload.get("recent_comparison") or {}
    if not comparison.get("league_games"):
        return None
    sides = ("home", "away")
    teams = [comparison[side] for side in sides]
    card = payload["analysis"][key]
    if any(t["team"] != card[side] for t, side in zip(teams, sides)):
        return None
    rows = []

    def add(label, values):
        if any(v is not None for v in values):
            rows.append([label, *["—" if v is None else str(v) for v in values]])

    for field, label in (("season", "赛季"), ("same_venue", "本场主客身份"), ("last10", "最近十场"),
                         ("previous5", "此前五场"), ("last5", "最近五场"), ("no_ot", "近十场剔除加时赛"),
                         ("back_to_back", "赛季背靠背次战"), ("head_to_head", "本季交手")):
        samples = [t[field] for t in teams]
        if field == "no_ot" and all(row["games"] == t["last10"]["games"] for row, t in zip(samples, teams)):
            continue
        add(label, [f'{_pair(row)} · {row["games"]}场' if row["games"] else None for row in samples])
    for field, window in (("last10", "近十场"), ("last5", "近五场")):
        for metric, label in (("scored_vs_expected", "得分"), ("allowed_vs_expected", "失分"),
                              ("margin_vs_expected", "净胜")):
            add(f"{window}校正{label}偏差", [
                f'{r[metric]:+g} · {r["adjusted_games"]}场' if r.get("adjusted_games") and metric in r else None
                for r in (t[field] for t in teams)])
    rest = ((payload.get("schedule_rest") or {}).get("events") or {}).get(key) or {}
    if rest.get("status") == "available" and rest.get("listed_in_schedule") is True:
        add("休息天数", [(rest.get(s) or {}).get("rest_days") for s in sides])
    boxes = (payload.get("injuries") or {}).get("previous_boxes")
    if boxes:
        add("上场已核实分钟（仅单源）", [_minutes(t, boxes, now) or "未核实" for t in teams])
    forms = [t.get('player_form') for t in teams]
    if any(forms):
        add('近五场球员样本（美东）', [f"覆盖 {f['covered']}/{f['window']} 场，缺记录不代表缺阵"
                                    if f else '未核实' for f in forms])
        players = [f['players'] if f else [] for f in forms]
        for i in range(max(map(len, players))):
            pair = [ps[i] if i < len(ps) else {} for ps in players]
            for label, samples in (('最近五场', pair), ('此前五场', [p.get('previous5') for p in pair])):
                add(f'球员 {i+1} · {label}（仅单源）', [_player_line(p) if p else None for p in samples])
    section = payload.get("team_efficiency") or {}
    stats = (section.get("events") or {}).get(key) or {}
    if not section.get("stale") and section.get("status") == "available":
        for field, label in (("pace", "赛季回合"), ("off_rating", "百回合得分"), ("def_rating", "百回合失分"),
                             ("efg_pct", "有效命中率 %"), ("opp_efg_pct", "对手有效命中率 %"),
                             ("tov_pct", "失误率 %"), ("oreb_pct", "进攻篮板率 %"),
                             ("ft_rate", "罚球率 %"), ("three_rate", "三分出手占比 %")):
            add(label, [finite_number((stats.get(s) or {}).get(field)) for s in sides])
        add("近期回合（反推）", [f'{w["pace"]:g} · {w["games"]}场' if w else None
                                for w in (t.get("pace_window") for t in teams)])
    return dict(games=comparison["league_games"], rows=rows,
                home=teams[0]["games_log"], away=teams[1]["games_log"])
