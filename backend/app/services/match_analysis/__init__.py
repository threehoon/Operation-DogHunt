"""赛前 V2：先估计比分、核验对位和数据时效，最后比较所选平台的实际报价。"""
import hashlib
import json
from datetime import datetime, timezone, timedelta

from app.schemas.odds import OddsBoard, OddsEvent
from app.services.match_analysis import cache, factors, forecast
from app.services.match_analysis.card import SPREAD, TOTAL, Card
from app.services.match_analysis.decision import decide, matchup
from app.services.odds.board import parse_time, STALE_SECONDS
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
        games.extend(g for g in raw[key]['games'] if f'{year-1}-08-01' <= g['date'] < day)
    if 'season' not in valid:
        card.evidence.append('整季快照不可用，仅从赛程补齐有比分的比赛。')
    model = forecast.fit(games, day)
    efficiency = _section(sections.get('team_efficiency'), event.id) if 'team_stats' in valid else None
    cases = matchup(model, home, away, efficiency or {}, _league(stats) if efficiency else None, card.evidence, card.missing)
    blockers.extend(card.missing)
    rest = _section(sections.get('schedule_rest'), event.id) if 'schedule' in valid else None
    injuries = sections.get('injuries') if 'injuries' in valid else None
    injury = _section(injuries, event.id)
    notes = [factors.rest(rest, stamps, card.missing), factors.injury(home, away, injuries, injury, stamps, card.missing)]
    if not rest or not rest.get('listed_in_schedule'):
        blockers.append('赛程未匹配')
    elif notes[0] and notes[0].points_to:
        blockers.append('体能不对称，尚无可靠修正')
    if not injuries or injuries.get('stale') or not injury:
        blockers.append('需更新伤病')
    else:
        if any(not injury[k].get('listed') for k in ('home','away')):
            blockers.append('一方未列伤病，需核实名单')
        pending = [p['player'] for k in ('home','away') for p in injury[k]['players']
                   if p.get('status') != 'Out' or p.get('new_since_last_game') is not False]
        if pending:
            blockers.append('出场或轮换影响待核：'+'、'.join(pending))
    if now < tip:
        if not rest or not rest.get('listed_in_schedule'):
            card.checks.append('schedule')
        if not injury or not injuries or injuries.get('stale') or any(not injury[k].get('listed') for k in ('home','away')):
            card.checks.append('injuries')
        if injury and any(p.get('new_since_last_game') is not False or p.get('status') != 'Out'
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
