"""按美东日期复核本地快照。只读，不产生正式预测，不使用回放结果调整策略。"""
import argparse
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import json
from statistics import fmean, median
from typing import NamedTuple

from app.integrations.odds import PROJECT_ROOT
from app.schemas.chat import OddsSelection
from app.schemas.odds import OddsBoard, OddsEvent
from app.services.chat import pace, player_form, prediction
from app.services.forecast import archive, conversation, identity, protocol
from app.services.odds import injuries
from app.services.odds.board import build_board, finite_number, parse_time
from app.services.odds.schedule import us_date
from app.services.odds.signals import board_lines, HISTORY_LIMIT
from app.tasks.player_daily import _finals
from . import batch, capture, labels, research


class Observation(NamedTuple):
    ready: datetime
    board: OddsBoard
    event: OddsEvent
    cutoff: datetime
    primary: bool
    scheduled: datetime | None


def _versions(root, now, legacy, audit):
    sources = {}
    for name, stem in batch.FILES.items():
        versions = []
        for path, record in batch.records(root, f'{name}/*/{stem}.json', audit):
            try:
                timed = record
                if legacy and 'capture_completed_at' not in record and name != 'schedule':
                    ready = capture.moment(record['fetched_at']) + timedelta(seconds=1)
                    timed = dict(record, capture_completed_at=ready.isoformat())
                ready = capture.source_time(name, timed, now, {})
                versions.append((ready, record))
            except capture.Invalid as exc:
                audit.append(dict(file=path.name, reason=str(exc)))
            except (KeyError, ValueError, AttributeError, TypeError):
                audit.append(dict(file=path.name, reason='invalid_time'))
        sources[name] = sorted(versions, key=lambda pair: pair[0])
    return sources


def _official(root, audit):
    versions = defaultdict(list)
    for _, saved in batch.records(root, 'injuries/official/*.json', audit):
        for event_id, report in saved.items():
            versions[event_id].append(report)
    return versions


def _latest(versions, at):
    return next((record for ready, record in reversed(versions) if ready <= at), None)


def _scheduled_tip(schedule, game, *, require_day=True):
    if not schedule or schedule.get('provider') != 'BALLDONTLIE':
        return None
    if require_day and str(game.day) not in schedule.get('dates', []):
        return None
    target = str(game.day), game.home, game.away
    rows = [r for r in schedule.get('games', []) if r.get('id') == game.game_id or
            (r.get('date'), r.get('home'), r.get('away')) == target]
    if len(rows) != 1:
        return None
    row = rows[0]
    if row.get('id') != game.game_id or (row.get('date'), row.get('home'), row.get('away')) != target:
        return None
    return protocol.sampling.instant(row.get('status'))


def _observation(ready, board, event, schedules, game, legacy, exact):
    tip = parse_time(event.commence_time)
    cutoff = min(ready + capture.WINDOW, tip - timedelta(microseconds=1))
    scheduled = _scheduled_tip(_latest(schedules, cutoff), game)
    if scheduled is None:
        # 旧版整季赛程只能帮助排除可能已开赛的记录，不能据此认定正式窗口。
        if not legacy:
            return None
        for done, rec in reversed(schedules):
            if done > cutoff:
                continue
            if str(game.day) in rec.get('dates', []):
                return None
            if any(r.get('id') == game.game_id for r in rec.get('games', [])):
                prior = _scheduled_tip(rec, game, require_day=False)
                if not prior:
                    return None
                cutoff = min(cutoff, prior - timedelta(microseconds=1))
                break
        cutoff = min(cutoff, tip - timedelta(minutes=10, microseconds=1))
        return Observation(ready, board, event, cutoff, False, None) if ready <= cutoff else None
    if not identity.compatible(scheduled, tip) or ready >= scheduled:
        return None
    deadline = scheduled - timedelta(minutes=protocol.PRIMARY)
    primary = exact and deadline - capture.WINDOW <= ready <= deadline
    cutoff = min(cutoff, deadline if primary else scheduled - timedelta(microseconds=1))
    if ready < deadline - capture.WINDOW:
        cutoff = min(cutoff, deadline - capture.WINDOW - timedelta(microseconds=1))
    if _scheduled_tip(_latest(schedules, cutoff), game) != scheduled:
        return None
    return Observation(ready, board, event, cutoff, primary, scheduled)


def _collect(sources, finals, legacy, audit):
    """先按时间选版本，保留同场多编号或改期的歧义，不根据赛果挑报价。"""
    candidates = defaultdict(list)
    history = []
    identities = defaultdict(set)
    for ready, record in sources['odds']:
        try:
            board = build_board(record, ready)
        except (ValueError, KeyError, TypeError, AttributeError):
            audit.append(dict(reason='invalid_board'))
            continue
        counts = Counter(e.id for e in board.events)
        for event in board.events:
            key = us_date(event.commence_time), event.home_team, event.away_team
            tip = parse_time(event.commence_time)
            if key not in finals or ready >= tip or not any(b.key == protocol.BOOK for b in event.bookmakers):
                continue
            identities[key].add((event.id, tip))
            if counts[event.id] != 1 or sum(b.key == protocol.BOOK for b in event.bookmakers) != 1:
                audit.append(dict(reason='duplicate_event_or_book'))
                continue
            item = _observation(ready, board, event, sources['schedule'], finals[key], legacy,
                                'capture_completed_at' in record)
            if item:
                candidates[key].append(item)
            else:
                audit.append(dict(reason='unverified_schedule'))
        history.append((ready, board.fetched_at, board_lines(board)))
    ambiguous = {key for key, ids in identities.items() if len(ids) > 1}
    return {k: rows for k, rows in candidates.items() if k not in ambiguous}, history, len(ambiguous)


def _current_line(event, market, item, at, ready):
    if item.get('book') != protocol.BOOK or item['comparison'] != 'current':
        return None
    spread = market == 'spread'
    line = item['threshold']
    if archive._quote_exclusion(event, market, 'home' if spread else 'over', protocol.BOOK,
                                Decimal(str(-line if spread else line)), at, ready):
        return None
    return line


def _actual(game, market):
    return game.home_score + game.away_score if market == 'total' else game.home_score - game.away_score


def _replay(observation, sources, history, official):
    ready, board, event, at, primary, scheduled = observation
    inputs = {name: _latest(rows, at) for name, rows in sources.items() if name != 'odds'}
    report = max((r for r in official.get(event.id, ()) if protocol.usable_report(r, event, at)),
                 key=lambda r: (parse_time(r['published_at']), parse_time(r['fetched_at'])), default=None)
    reports = {event.id: report} if report else {}
    inputs['injuries'] = injuries.primary_record(reports, inputs['injuries'])
    if not pace.valid_snapshot(inputs['team_stats'], [event], at):
        inputs['team_stats'] = None
    cut = parse_time(board.fetched_at)
    previous = [(stamp, lines) for done, stamp, lines in history if done <= cut and parse_time(stamp) < cut]
    selection = OddsSelection(event_id=event.id, bookmaker_key=protocol.BOOK)
    payload = batch.build_payload(board, selection, history=previous[-(HISTORY_LIMIT-1):], as_of=at, **inputs)
    versions = [rec for done, rec in reversed(sources['team_stats']) if done <= at]
    comparison = prediction.recent_comparison(payload, inputs['season'], at, inputs['team_stats'],
                                              pace_versions=versions, schedule=inputs['schedule']) or {}
    payload['recent_comparison'] = comparison
    card = payload['analysis'][event.id]
    checks = prediction.review(payload, at)[event.id]
    tip = parse_time(event.commence_time)
    reasons = [(card.get(m) or {}).get('confidence_reason', '') for m in ('spread', 'total')]
    row = dict(event_id=event.id, day=str(us_date(event.commence_time)), home=event.home_team, away=event.away_team,
               captured_at=ready.isoformat(), as_of=at.isoformat(), primary=primary,
               lead_minutes=round((tip-ready).total_seconds()/60, 2),
               schedule_lead_minutes=round((scheduled-ready).total_seconds()/60, 2) if scheduled else None,
               official_teams=sum(team['submitted'] for team in report['teams'].values()) if report else 0,
               rotation_pending=any('出场或轮换影响待核' in reason for reason in reasons),
               fallback_only=any('只有备用伤病名单' in reason for reason in reasons),
               player_sides=0, player_coverage=player_form.coverage(comparison), markets={})
    for side in ('home', 'away'):
        team = comparison.get(side, {})
        row['player_sides'] += int(bool(team.get('player_form')))
        row[side+'_form'] = {k: team.get(k) for k in ('last10', 'no_ot', 'pace_window')}
    for market in ('spread', 'total'):
        item = checks[market]
        choice = card.get(market)
        # 报价可用性独立于是否建议选边，估计压线仍保留在绝对误差分母。
        line = _current_line(payload['events'][0], market, item, at, ready)
        if not choice or line is None:
            continue
        refs = item['references']
        estimates = {name: refs[name] for name in ('赛季', '近况', '攻防效率', '近期节奏', '同档防守对手') if name in refs}
        if market == 'spread':
            for case in choice.get('scenarios', []):
                if case['label'] == '中立场假设':
                    estimates['中立场'] = case['value']
        else:
            estimates.update(_recent_totals(comparison))
        gates = [text.split('：')[0] for text in choice['confidence_reason'].split('；')] if choice['status'] == 'pass' else []
        sides = {event.home_team: 'home', event.away_team: 'away'} if market == 'spread' else {'Over': 'over', 'Under': 'under'}
        side = sides.get(choice['side']) if choice['status'] == 'lean' else None
        row['markets'][market] = dict(line=line, estimates=estimates, status=choice['status'], side=side, gates=gates)
    return row, card


def _recent_totals(comparison):
    logs = [comparison.get(side, {}).get('games_log', []) for side in ('home', 'away')]
    if any(len(log) != 10 for log in logs):
        return {}
    trimmed, regulation = [], []
    for log in logs:
        trimmed.append(fmean(sorted(g['scored'] + g['allowed'] for g in log)[1:-1]))
        values = [g['scored'] + g['allowed'] for g in log if not g['overtime']]
        if values:
            regulation.append(fmean(values))
    result = {'去两端': round(fmean(trimmed), 1)}
    if len(regulation) == 2:
        result['去加时场'] = round(fmean(regulation), 1)
    return result


def metrics(rows, name):
    matched = [r for r in rows if name in r['estimates']]
    if not matched:
        return dict(games=0, decisions=0, hits=0, bias=None, mae=None, market_mae=None)
    errors, baseline, deltas = [], [], []
    hits = decisions = 0
    for row in matched:
        estimate, actual, line = row['estimates'][name], row['actual'], row['line']
        errors.append(estimate-actual)
        baseline.append(abs(line-actual))
        deltas.append((row['day'], baseline[-1]-abs(errors[-1])))
        sign = (estimate-line)*(actual-line)
        decisions += sign != 0
        hits += sign > 0
    interval = research._interval(deltas)
    return dict(games=len(matched), decisions=decisions, hits=hits, bias=round(fmean(errors), 3),
                mae=round(fmean(map(abs, errors)), 3), market_mae=round(fmean(baseline), 3),
                gain_interval_by_day=[round(x, 3) for x in interval] if interval else None)


def _paired(rows, *methods):
    common = [r for r in rows if all(k in r['estimates'] for k in methods)]
    return {k: metrics(common, k) for k in methods}


def _chat_rows(trace, sources, finals):
    """只接受能找回同一份原始双边报价的已完成赛前主判。正式结论从原答复单独核对。"""
    outlook = trace.get('outlook') or {}
    if not (outlook and trace.get('outcome') == 'done' and trace.get('reply_complete') and trace.get('prompt_locked')):
        return
    key = outlook['event_id']
    card = trace['analysis_cards'][key]
    game = finals.get((us_date(card['commence_time']), card['home'], card['away']))
    if not game or trace.get('selection') != dict(event_id=key, bookmaker_key=protocol.BOOK):
        return
    end = parse_time(trace['ended_at'])
    scheduled = _scheduled_tip(_latest(sources['schedule'], end), game)
    tip = parse_time(card['commence_time'])
    if not identity.compatible(scheduled, tip) or not parse_time(trace['started_at']) <= end < scheduled:
        return
    fetched = parse_time(card['sources']['odds'])
    matches = [(ready, rec) for ready, rec in sources['odds'] if ready <= end and
               'capture_completed_at' in rec and parse_time(rec['fetched_at']) == fetched]
    if len(matches) != 1:
        return
    ready, rec = matches[0]
    events = [e for e in build_board(rec, end).events if e.id == key]
    if len(events) != 1 or (events[0].home_team, events[0].away_team) != (game.home, game.away):
        return
    event = events[0].model_dump(mode='json')
    if parse_time(event['commence_time']) != tip:
        return
    payload = dict(events=[event], selection=trace['selection'])
    decisions = {d['market']: d for d in conversation.public_decisions(payload, trace['reply'])}
    version, = [v for v in trace['prompt_versions'] if v.startswith('chat_output_v')]
    rows = (outlook.get('evidence') or {}).get('rows', [])
    if 'player_coverage' in trace:
        band = player_form.coverage_band(trace['player_coverage'])
    else:
        present = any(row and row[0] == '近五场球员样本（美东）' for row in rows)
        band = 'legacy_present' if present else 'none'
    deadline = scheduled - timedelta(minutes=protocol.PRIMARY)
    if end < deadline - capture.WINDOW:
        window = 'early'
    elif end > deadline:
        window = 'late'
    else:
        window = 'primary' if ready >= deadline - capture.WINDOW else 'prior_quote'
    checks = prediction.review(dict(analysis={key: card}), end)[key]
    for market in ('spread', 'total'):
        item = outlook.get(market) or {}
        estimate = finite_number(item.get('estimate'))
        if item.get('comparison') != 'current' or item.get('book') != protocol.BOOK or estimate is None:
            continue
        line = _current_line(event, market, checks[market], end, ready)
        if line is None:
            continue
        formal = decisions.get(market, {})
        estimates = {'聊天': estimate}
        base = finite_number(card[market].get('estimate'))
        if base is not None:
            estimates['赛季'] = base
        yield (version, band, window, key, market), end, dict(
            estimates=estimates, line=line, actual=_actual(game, market), day=str(game.day),
            status=formal.get('decision', 'unverified'), side=formal.get('side'))


def _formal(rows):
    picks = [r for r in rows if r.get('side') and r['actual'] != r['line']]
    return dict(formal=dict(Counter(r['status'] for r in rows)), formal_decisions=len(picks),
                formal_hits=sum((r['side'] in ('home', 'over')) == (r['actual'] > r['line']) for r in picks))


def _chat_summary(root, sources, finals, audit):
    latest = {}
    for path, trace in batch.records(root, 'traces/*.json', audit):
        try:
            for key, end, row in _chat_rows(trace, sources, finals):
                if key not in latest or end > latest[key][0]:
                    latest[key] = end, row
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            audit.append(dict(file=path.name, reason='invalid_chat'))
    groups = defaultdict(list)
    for (version, band, window, _, market), (_, row) in latest.items():
        groups[version, band, window, market].append(row)
    result = []
    for (version, band, window, market), rows in sorted(groups.items()):
        result.append(dict(version=version, player_sample=band not in ('none', 'unavailable'), player_band=band,
                           window=window, market=market, estimates=metrics(rows, '聊天'),
                           paired=_paired(rows, '聊天', '赛季'), **_formal(rows)))
    return result


def summarize(games, market):
    rows = [dict(game['markets'][market], day=game['day']) for game in games if market in game['markets']]
    methods = ('赛季', '近况', '攻防效率')
    result = dict(quoted=len(rows), **_formal(rows),
                  blockers=dict(Counter(g for r in rows for g in set(r['gates']))),
                  above_line=sum(r['actual'] > r['line'] for r in rows),
                  all_available={k: metrics(rows, k) for k in methods},
                  paired=_paired(rows, *methods),
                  opponent_check=_paired(rows, '近况', '同档防守对手'))
    if market == 'total':
        for group, direction in [('under', -1), ('over', 1)]:
            subset = [r for r in rows if (r['estimates'].get('近况', r['line'])-r['line'])*direction > 0]
            result[group] = metrics(subset, '近况')
            if group == 'under':
                result['under_check'] = _paired(subset, '近况', '去两端', '去加时场')
                result['under_pace'] = _paired(subset, '近况', '攻防效率', '近期节奏')
                result['under_opponent'] = _paired(subset, '近况', '同档防守对手')
        result['pace_check'] = _paired(rows, '攻防效率', '近期节奏')
        result['outlier_check'] = _paired(rows, '近况', '去两端', '去加时场')
    else:
        result['venue_check'] = _paired(rows, '赛季', '中立场')
    return result


def report(start, end, *, legacy=False, details=False):
    now = datetime.now(UTC)
    if start > end or end >= now.astimezone(protocol.ET).date():
        raise ValueError('请选择已结束的美东比赛日，起始日期不得晚于结束日期')
    root = PROJECT_ROOT / 'data'
    audit = []
    sources = _versions(root, now, legacy, audit)
    season = _latest(sources['season'], now)
    games = _finals(season, now) if season else None
    if games is None:
        raise ValueError('缺少当前常规赛终场快照')
    finals = {(g.day, g.home, g.away): g for g in games if start <= g.day <= end}
    candidates, history, ambiguous = _collect(sources, finals, legacy, audit)
    official = _official(root, audit)
    replays = []
    for key, versions in candidates.items():
        chosen = {'latest': versions[-1]}
        for item in versions:
            if item.primary:
                chosen['primary'] = item
            elif item.scheduled and item.scheduled-item.ready > timedelta(minutes=protocol.PRIMARY)+capture.WINDOW:
                chosen['early'] = item
        replayed = {}
        for window, item in chosen.items():
            if item.ready not in replayed:
                replayed[item.ready] = _replay(item, sources, history, official)
            row, card = replayed[item.ready]
            replays.append((key, window, row, card))
    scores = labels.freeze_labels(root, [card for _, _, _, card in replays])
    windows = {name: [] for name in ('latest', 'early', 'primary')}
    for key, window, row, card in replays:
        game = finals[key]
        if scores[card['event_id']]['score'] != [game.home_score, game.away_score]:
            audit.append(dict(reason='score_mismatch'))
            continue
        for market, values in row['markets'].items():
            values['actual'] = _actual(game, market)
        windows[window].append(row)
    chat = _chat_summary(root, sources, finals, audit)
    result = dict(start=str(start), end=str(end), legacy=legacy, finals=len(finals), ambiguous=ambiguous, chat=chat,
                  audit=dict(Counter(item['reason'] for item in audit)), windows={})
    pairs = {name: {g['event_id'] for g in rows if len(g['markets']) == 2} for name, rows in windows.items()}
    shared = pairs['early'] & pairs['primary']
    result['paired_early_primary'] = len(shared)
    result['same_games'] = {}
    for name in ('early', 'primary'):
        common = [g for g in windows[name] if g['event_id'] in shared]
        result['same_games'][name] = {m: summarize(common, m) for m in ('spread', 'total')} if common else {}
    for name, rows in windows.items():
        times = [g['lead_minutes'] for g in rows]
        known = [g['schedule_lead_minutes'] for g in rows if g['schedule_lead_minutes'] is not None]
        result['windows'][name] = dict(
            games=len(rows), both_markets=len(pairs[name]), closest_minutes=min(times, default=None),
            schedule_unknown=len(rows)-len(known), schedule_closest_minutes=min(known, default=None),
            schedule_median_minutes=median(known) if known else None,
            median_minutes=median(times) if times else None, official_both=sum(g['official_teams'] == 2 for g in rows),
            fallback_only=sum(g['fallback_only'] for g in rows),
            player_bands=dict(Counter(player_form.coverage_band(g['player_coverage']) for g in rows)),
            rotation_pending=sum(g['rotation_pending'] for g in rows), player_sides=sum(g['player_sides'] for g in rows),
            spread=summarize(rows, 'spread'), total=summarize(rows, 'total'))
    if details:
        result['details'] = windows
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--start', type=date.fromisoformat, required=True)
    parser.add_argument('--end', type=date.fromisoformat, required=True)
    parser.add_argument('--legacy', action='store_true', help='复核旧样本时允许以抓取后 1 秒近似缺失的完成时刻')
    parser.add_argument('--details', action='store_true', help='列出逐场时间、球队、估分、节奏和观望原因')
    args = parser.parse_args()
    print(json.dumps(report(**vars(args)), ensure_ascii=False, indent=2, allow_nan=False))
