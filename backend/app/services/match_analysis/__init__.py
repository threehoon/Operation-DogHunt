"""赛前 V2：先估计比分、核验对位和数据时效，最后比较所选平台的实际报价。"""
import hashlib
import json
from datetime import datetime, timezone, timedelta

from app.schemas.odds import OddsBoard, OddsEvent
from app.services.match_analysis import cache, factors, forecast, rotation
from app.services.match_analysis.card import SPREAD, TOTAL, Card
from app.services.match_analysis.decision import decide, matchup
from app.services.odds.board import EXTRAS_STEPS, parse_time, STALE_SECONDS
from app.services.odds.schedule import us_date
from app.services.odds.signals import market_signals
from app.services.odds.team_stats import season_end_year


def _section(context: dict | None, event_id: str) -> dict | None:
    if not isinstance(context, dict) or context.get("status") != "available":
        return None
    return (context.get("events") or {}).get(event_id)


def _fetched(context: dict | None) -> str | None:
    return context.get("fetched_at") if isinstance(context, dict) and context.get("status") == "available" else None


def _available(stamp, now: datetime, tip: datetime) -> bool:
    try:
        captured = parse_time(stamp)
        return captured <= now and captured < tip
    except (ValueError, AttributeError, TypeError):
        return False


def _fresh_quote(stamp, snapshot, now: datetime, tip: datetime) -> bool:
    if not _available(stamp, now, tip) or not _available(snapshot, now, tip):
        return False
    updated = parse_time(stamp)
    return updated <= parse_time(snapshot) and (now-updated).total_seconds() <= STALE_SECONDS


def _league(stats: dict) -> float | None:
    teams = list((stats.get('teams') or {}).values())
    if not teams or any(not all((team.get(f) or 0) > 0 for f in ('pace','pts','games')) for team in teams):
        return None
    return 100 * sum(t['pts'] * t['games'] for t in teams) / sum(t['pace'] * t['games'] for t in teams)


def _disclosures(event: OddsEvent, card: Card, blockers: list[str], rest: dict | None,
                  injuries: dict | None, injury: dict | None, now: datetime, tip: datetime,
                  extras: dict | None = None) -> list[str]:
    """正文必须明说的数据缺口和拦截事实；只写事实，措辞由提示词规定。"""
    items: list[str] = []
    if now >= tip:
        items.append("已过开赛时间，以下内容只是赛前档案，不能当作赛前建议")
    expired_reason = any(choice and "该玩法报价过期或时间无法核实" in (choice.confidence_reason or "")
                         for choice in (card.spread, card.total))
    if "盘口时间失效，请更新" in blockers or expired_reason:
        items.append("盘口可能已经过期或无法确认时间，必须提醒先去比赛与盘口更新，不能把旧报价当成有效依据")
    if rest and rest.get("status") == "available" and rest.get("source") == "season":
        items.append("赛程快照没有覆盖本场，休息差改由整季比分里的上一场日期补齐，缺少本场赛程对位核对，属于有条件的数据")
    elif not rest or rest.get("status") != "available":
        items.append("赛程数据缺失、过期或未覆盖本场日期，休息差没有计入")
    elif rest.get("listed_in_schedule") is False:
        items.append("赛程里没有对上本场对阵，休息差没有计入")
    if not injuries or injuries.get("status") != "available" or injuries.get("stale") or not injury:
        items.append("伤病名单缺失或已过期，出场情况没有计入，需要先核实")
    else:
        if injury.get("provider") == "DunkAPI" or injuries.get("fallback_only"):
            items.append("没有匹配到本场官方伤病表，备用名单只作线索，需核实本场状态")
        for side, team in (("home", event.home_team), ("away", event.away_team)):
            info = injury.get(side) or {}
            if info.get("submitted") is False:
                items.append(f"{team} 尚未提交本场官方伤病表，不能沿用旧名单")
                continue
            if not info.get("listed"):
                items.append(f"{team} 没有出现在伤病名单，不等于确认全员健康")
            players = info.get("players") or []
            fresh = [p for p in players if p.get("status") == "Out" and p.get("new_since_last_game") is True]
            unknown = [p for p in players if p.get("status") == "Out" and p.get("new_since_last_game") is None]
            doubtful = [p for p in players if p.get("status") not in ("Out", "Available")]
            if fresh:
                items.append(f"{team} 新增缺阵：{'、'.join(p.get('player') or '?' for p in fresh)}")
            if unknown:
                items.append(f"{team} 缺阵但无法确认是否新近：{'、'.join(p.get('player') or '?' for p in unknown)}")
            if doubtful:
                items.append(f"{team} 出场待定：{'、'.join(p.get('player') or '?' for p in doubtful)}")
    steps = (extras or {}).get("steps") if isinstance(extras, dict) else None
    if isinstance(steps, dict):
        failed = [f"{label}（{key}）未更新" for key, label in EXTRAS_STEPS
                  if (steps.get(key) or {}).get("status") == "failed"]
        if failed:
            items.append("后台资料刷新失败：" + "、".join(failed) + "；相关数据可能仍是旧快照，必须提醒用户稍后重新更新或先手动核实")
    return items


def analyze_event(event: OddsEvent, book: str | None, signal: dict, sections: dict) -> Card:
    home, away = event.home_team, event.away_team
    clock, raw = sections.get('_clock') or {}, sections.get('_raw') or {}
    now = clock.get('now') or datetime.now(timezone.utc)
    tip = parse_time(event.commence_time)
    day = us_date(event.commence_time).isoformat()
    year = season_end_year(tip)
    point = (signal.get(SPREAD) or {}).get('consensus_home_point')
    total = (signal.get(TOTAL) or {}).get('consensus')
    stamps = {name: _fetched(sections.get(key)) for name, key in
              (('schedule','schedule_rest'), ('injuries','injuries'), ('season','season_strength'), ('team_stats','team_efficiency'))}
    selected_injury = _section(sections.get("injuries"), event.id)
    if selected_injury and selected_injury.get("fetched_at"):
        stamps["injuries"] = selected_injury["fetched_at"]
    stamps['odds'] = (signal.get('movement') or {}).get('latest_fetched_at')
    card = Card(event.id, home, away, event.commence_time, book, point, total, sources=stamps)
    valid = {key for key, stamp in stamps.items() if _available(stamp, now, tip)}
    blockers = []
    if now >= tip:
        blockers.append('已过开赛时间，仅作档案')
    if clock.get('stale') or 'odds' not in valid or (now-parse_time(stamps['odds'])).total_seconds() > STALE_SECONDS:
        blockers.append('盘口时间失效，请更新')
    season, schedule, stats = (raw.get(k) or {} for k in ('season','schedule','team_stats'))
    if season.get('season') != year-1 or not _available(season.get('capture_completed_at', stamps['season']), now, tip):
        valid.discard('season')
    if stats.get('season') != year or (sections.get('team_efficiency') or {}).get('stale'):
        valid.discard('team_stats')
    # 赛程补整季漏掉的终场；只允许赛前已保存且同赛季的行，较新快照优先。
    games = []
    for key in sorted(valid & {'season','schedule'}, key=lambda k: parse_time(stamps[k])):
        source = raw.get(key)
        if not source or not isinstance(source.get('games'), list):
            continue
        games.extend(g for g in source['games'] if f'{year-1}-08-01' <= g['date'] < day)
    if 'season' not in valid:
        card.evidence.append('整季快照不可用，仅从赛程补齐有比分的比赛。')
    model = forecast.fit(games, day)
    efficiency = _section(sections.get('team_efficiency'), event.id) if 'team_stats' in valid else None
    cases = matchup(model, home, away, efficiency or {}, _league(stats) if efficiency else None, card.evidence, card.missing)
    blockers.extend(card.missing)
    rest = _section(sections.get('schedule_rest'), event.id) if 'schedule' in valid else None
    if rest and rest.get('source') == 'season':
        if _available(rest.get('fetched_at'), now, tip):
            stamps['schedule'] = rest.get('fetched_at')
        else:
            rest = None
    injuries = sections.get('injuries') if 'injuries' in valid else None
    injury = _section(injuries, event.id)
    notes = [factors.rest(rest, stamps, card.missing), factors.injury(home, away, injuries, injury, stamps, card.missing)]
    if not rest or rest.get('status') != 'available' or rest.get('listed_in_schedule') is False:
        blockers.append('赛程未匹配')
    elif notes[0] and notes[0].points_to:
        blockers.append('体能不对称，尚无可靠修正')
    minor: list[str] = []
    if not injuries or injuries.get('stale') or not injury:
        blockers.append('需更新伤病')
    else:
        if injury.get("provider") == "DunkAPI" or injuries.get("fallback_only"):
            blockers.append("只有备用伤病名单，需核实本场报告")
        if any(not injury[k].get('listed') for k in ('home','away')):
            blockers.append('一方未列伤病，需核实名单')
        pending = []
        for k in ('home','away'):
            for p in injury[k]['players']:
                if p.get('status') == 'Available':
                    continue
                if p.get('status') == 'Out' and p.get('new_since_last_game') is False:
                    continue
                # 只有能唯一对上球员历史库、且赛季场均不足阈值的待核角色球员才不阻断。
                minutes = rotation.is_minor(p, sections.get('rotation'))
                if minutes is not None:
                    minor.append(f'{p["player"]}（场均 {minutes:.1f} 分钟）')
                    continue
                pending.append(p['player'])
        if pending:
            blockers.append('出场或轮换影响待核：'+'、'.join(pending))
    if now < tip:
        if not rest or rest.get('status') != 'available' or rest.get('listed_in_schedule') is not True:
            card.checks.append('schedule')
        if (not injury or not injuries or injuries.get('stale') or injuries.get("fallback_only")
                or injury.get("provider") == "DunkAPI" or any(not injury[k].get('listed') for k in ('home','away'))):
            card.checks.append('injuries')
        if injury and any(p.get('status') != 'Available' and
                          (p.get('new_since_last_game') is not False or p.get('status') != 'Out')
                          for k in ('home','away') for p in injury[k]['players']):
            card.checks.append('lineups')
    for row in notes:
        if row:
            row.is_reason, row.rank, row.points_to = False, None, None
            card.factors.append(row)
            card.evidence.append(row.note.replace("DunkAPI ", ""))
    for market, line, label in ((SPREAD, point, '让分'), (TOTAL, total, '总分')):
        risks = blockers.copy()
        move = factors.movement(market, signal, home, away)
        if move:
            if move.is_reason and move.diff is not None:
                risks.append('共识变动，需复核最新消息')
            move.is_reason, move.rank, move.points_to = False, None, None
            card.factors.append(move)
            card.evidence.append(label+'：'+move.note)
        choice = decide(event, book, market, line, model, cases[market], risks)
        if not choice:
            card.missing.append(f'{book+" " if book else ""}{label}报价')
        else:
            updated = next((m.updated_at for b in event.bookmakers if b.key == choice.book
                            for m in b.markets if m.key == market+'s'), None)
            card.sources[market+'_quote'] = updated
            if not _fresh_quote(updated, stamps['odds'], now, tip):
                if choice.status == 'lean':
                    choice.point = -choice.point if market == SPREAD and choice.side == away and choice.point is not None else choice.point
                    choice.status, choice.side, choice.confidence = 'pass', 'Pass', '未评级'
                    choice.probability, choice.basis, choice.confidence_reason = None, [], ''
                choice.confidence_reason = '；'.join(filter(None, (choice.confidence_reason, '该玩法报价过期或时间无法核实')))
        setattr(card, market, choice)
    card.disclosures = _disclosures(event, card, blockers, rest, injuries, injury, now, tip, raw.get('extras'))
    if minor:
        card.disclosures.append(f'出场待核但赛季场均不足 {rotation.ROTATION_MINUTES:g} 分钟，按角色球员处理（不阻断）：'
                                + '、'.join(minor))
    return card


def analyze(board: OddsBoard, events: list[OddsEvent], book: str | None, signals: dict | None,
            sections: dict[str, dict | None], history: list | None = None, stats: dict | None = None) -> dict[str, dict]:
    """events 用带全部平台的比赛；signals 为 None 时（没有历史快照）在这里按当前快照算一次。
    stats 非空时写入 cache_hits、cache_misses，供 chat.context 日志使用。"""
    fetched = {key: _fetched(sections.get(key)) for key in ("schedule_rest", "injuries", "season_strength", "team_efficiency")}
    stale = bool((sections.get("injuries") or {}).get("stale"))
    clock = sections.get('_clock') or {}
    now = clock.get('now') or datetime.now(timezone.utc)
    # 同一时间戳被修订的资料、过期边界和开赛边界都必须使缓存失效。
    content = {k: v for k, v in sections.items() if k != '_clock'}
    fingerprint = hashlib.sha256(json.dumps([content, history, signals], ensure_ascii=False, sort_keys=True).encode()).digest()
    history_at = (fingerprint, clock.get('stale'))
    cards, hits, todo = {}, 0, []
    for event in events:
        tip = parse_time(event.commence_time)
        cutoff = tuple(_available(v, now, tip) for v in (*fetched.values(), board.fetched_at,
                       (((sections.get('_raw') or {}).get('season') or {}).get('capture_completed_at'))))
        expired = not board.fetched_at or now > parse_time(board.fetched_at) + timedelta(seconds=STALE_SECONDS)
        quotes_valid = tuple(_fresh_quote(m.updated_at, board.fetched_at, now, tip)
                             for b in event.bookmakers for m in b.markets)
        key = cache.card_key(event, book, board.fetched_at, history_at + (now >= tip, cutoff, expired, quotes_valid), fetched, stale)
        if (card := cache.get(key)) is not None:
            cards[event.id], hits = card, hits + 1
        else:
            todo.append((event, key))
    if todo:
        if signals is None:
            signals = market_signals(board, [event for event, _ in todo], book, history or [])
        for event, key in todo:
            cards[event.id] = analyze_event(event, book, signals.get(event.id) or {}, sections).to_dict()
            cache.put(key, cards[event.id])
    if stats is not None:
        stats.update(cache_hits=hits, cache_misses=len(todo))
    return {event.id: cards[event.id] for event in events}
