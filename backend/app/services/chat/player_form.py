"""从赛前已保存的终场数据提取个人样本。只按球队和同一来源的球员编号汇总。"""
from collections import defaultdict
from datetime import date, datetime

from app.integrations import previous_box
from app.integrations.nba_report import CODES

MIN_COMPARABLE_GAMES = 3


def coverage(comparison):
    """只记录当时选中的球员覆盖量。缺数据与前后五场可比要分开。"""
    if not comparison or not all(comparison.get(s, {}).get('games_log') for s in ('home', 'away')):
        return None
    result = {}
    for side in ('home', 'away'):
        team = (comparison or {}).get(side) or {}
        form = team.get('player_form') or {}
        players = form.get('players') or []
        result[side] = dict(covered=form.get('covered', 0), selected=len(players),
                            comparable=sum(bool(p.get('previous5')) for p in players))
    return result


def coverage_band(counts):
    if counts is None:
        return 'unavailable'
    sides = [counts[side] for side in ('home', 'away')]
    if not any(t['covered'] for t in sides):
        return 'none'
    if not all(t['covered'] == 5 and t['selected'] > 0 for t in sides):
        return 'partial'
    return 'both_comparable' if all(t['comparable'] for t in sides) else 'both_recent'


def _possessions(stats):
    return stats['fga'] + 0.44 * stats['fta'] + stats['tov']


def _read(team, game, now):
    opponent = game['opponent']
    if opponent not in CODES or team == opponent:
        return None
    home, away = (team, opponent) if game['home'] else (opponent, team)
    fixture = dict(day=date.fromisoformat(game['date']), home=home, away=away,
                   venue='home' if game['home'] else 'away')
    return previous_box.historical(fixture, now)


def load_window(team, games, now):
    result = {}
    for game in games[:10]:
        if game['date'] not in result:
            result[game['date']] = _read(team, game, now)
    return result


def overtime_confirmed(game, box):
    scores = [game['scored'], game.get('allowed')]
    return bool(box and box.get('overtime_score') == (scores if game['home'] else scores[::-1]))


def _sample(game, box):
    if not box:
        return []
    if box.get('overtime_score') and not overtime_confirmed(game, box):
        return []
    players = [p for p in box['players'] if p.get('player_id') and p.get('stats')]
    points = sum(p['stats']['pts'] for p in players)
    minutes = sum(p['minutes'] for p in players)
    overtime = game['overtime'] or overtime_confirmed(game, box)
    if points > game['scored'] or (not overtime and any(p['minutes'] > 48 for p in players)):
        return []
    # 整分钟有取整误差，保守地只在常规时间合计对齐时估算使用率。
    per_minute = None
    if not overtime and minutes == 240 and len(players) == len(box['players']):
        if points != game['scored']:
            return []
        per_minute = sum(_possessions(p['stats']) for p in players) / 48
    return [dict(p, day=game['date'], team_rate=per_minute) for p in players]


def _aggregate(records):
    games = len(records)
    minutes = sum(p['minutes'] for p in records)
    totals = {key: sum(p['stats'][key] for p in records)
              for key in ('pts', 'fga', 'fta', 'fg3m', 'fg3a', 'ast', 'tov')}
    result = dict(player=records[0]['player'], dates_et=[p['day'] for p in records], games=games,
                  mpg=round(minutes / games, 1), ppg=round(totals['pts'] / games, 1),
                  fga_pg=round(totals['fga'] / games, 1), **totals)
    if attempts := totals['fga'] + 0.44 * totals['fta']:
        result['ts_pct'] = round(50 * totals['pts'] / attempts, 1)
    if totals['tov']:
        result['ast_to'] = round(totals['ast'] / totals['tov'], 2)
    if all(p['team_rate'] for p in records):
        exposure = sum(p['team_rate'] * p['minutes'] for p in records)
        usage = 100 * _possessions(totals) / exposure
        if usage <= 100:
            result['estimated_usg_pct'] = round(usage, 1)
    return result


def _group(window, boxes):
    """同一窗口内，姓名与来源编号都要唯一。独立分组让旧记录冲突不影响近期样本。"""
    by_id, ids_by_name = defaultdict(list), defaultdict(set)
    for game in window:
        for player in _sample(game, boxes.get(game['date'])):
            by_id[player['player_id']].append(player)
            ids_by_name[player['player'].lower().replace(' ', '')].add(player['player_id'])
    return {pid: rows for pid, rows in by_id.items()
            if len({p['player'] for p in rows}) == 1
            and len(ids_by_name[rows[0]['player'].lower().replace(' ', '')]) == 1}


def summarize(team: str, games: list[dict], now: datetime, *, boxes=None) -> dict | None:
    """按最近五场选人。此前五场只作同一球员的对照，不能填补近期缺口。"""
    window = games[:5]
    if team not in CODES or len({g['date'] for g in window}) != len(window):
        return None
    if boxes is None:
        boxes = load_window(team, games, now)
    unique = list(_group(window, boxes).values())
    if not unique:
        return None
    unique.sort(key=lambda rows: (-sum(p['minutes'] for p in rows), rows[0]['player_id']))
    selected = unique[:3]
    for field in ('fga', 'ast'):
        leader = max(unique, key=lambda rows: sum(p['stats'][field] for p in rows))
        if leader not in selected:
            selected.append(leader)
    covered = len({p['day'] for rows in selected for p in rows})
    players = [_aggregate(rows) for rows in selected]
    dates = [g['date'] for g in games[:10]]
    if (len(dates) == 10 and dates == sorted(set(dates), reverse=True)
            and any(len(rows) >= MIN_COMPARABLE_GAMES for rows in selected)):
        previous = _group(games[5:10], boxes)
        for rows, player in zip(selected, players, strict=True):
            earlier = previous.get(rows[0]['player_id'], [])
            if (min(len(rows), len(earlier)) >= MIN_COMPARABLE_GAMES
                    and earlier[0]['player'] == player['player']):
                player['previous5'] = _aggregate(earlier)
    return dict(window=len(window), covered=covered, single_source=True, players=players)
