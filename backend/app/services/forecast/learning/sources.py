"""Postgame-only sources. Never merge box scores into the prediction input."""
from datetime import UTC, date, datetime, timedelta
import json
import logging
from uuid import uuid4

from app.integrations import balldontlie, league_logs, previous_box
from app.services.odds import schedule
from app.services.forecast import scoring

log = logging.getLogger(__name__)


def fetch(days, today):
    key = balldontlie.load_key()
    if not key:
        raise ValueError('missing schedule configuration')
    # Keep the rolling form window and upcoming games available to the existing day pointer.
    dates = sorted({d.isoformat() for d in days} | set(schedule.needed_dates([], today)) |
                   {(today+timedelta(days=i)).isoformat() for i in (1, 2)})
    raw = balldontlie.fetch_games(key, dates)
    now = datetime.now(UTC)
    games = schedule.normalize_games(raw)
    postponed = schedule.normalize_games([dict(r, postponed=False) for r in raw if r.get('postponed')])
    record = dict(provider='BALLDONTLIE', dates=dates, fetched_at=now.isoformat(),
                  capture_completed_at=now.isoformat(), games=games,
                  form_from=(today-timedelta(days=schedule.FORM_DAYS)).isoformat(),
                  postponements=[dict(g, postponed=True) for g in postponed])
    # A partial response must not replace the regular schedule.
    if len(games)+len(postponed) != len(raw) or not games:
        raise ValueError('incomplete schedule')
    path = schedule.SCHEDULE_ROOT / (now.strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:8])
    path.mkdir(parents=True)
    pending = path / 'writing.json'
    pending.write_text(json.dumps(record, ensure_ascii=False), encoding='utf-8')
    pending.rename(path / 'schedule.json')
    return record


def import_snapshot(snapshot):
    if not snapshot:
        return {}
    scoring.import_results(snapshot)
    canceled = {}
    at = scoring._snapshot_time(snapshot).isoformat()
    for g in snapshot['games'] + snapshot.get('postponements', []):
        if g['date'] not in snapshot['dates']:
            continue
        pair = tuple(scoring.TEAM_CODE[g[k]] for k in ('home','away'))
        skip = bool(g.get('postponed')) or str(g.get('status')).lower() in ('canceled','cancelled','ppd','postponed')
        canceled.setdefault(date.fromisoformat(g['date']), {})[(str(g['id']),*pair)] = (at,skip)
    return canceled


def box_metrics(tables, facts):
    day = date.fromisoformat(facts['day'])
    year = day.year + (day.month >= 8)
    teams = [x for x in tables['team_seasons'] if x['is_nba'] and x['season'] == year
             and x['nba_abbrev'] in (facts['home'], facts['away'])]
    if len(teams) != 2 or len({x['team_id'] for x in teams}) != 2 or len({x['nba_abbrev'] for x in teams}) != 2:
        return None
    home, away = [x['team_id'] for x in sorted(teams, key=lambda x: x['nba_abbrev'] != facts['home'])]
    rows = [r for r in tables['team_game_logs'] if r['game_date'] == day and r['season'] == year
            and r['game_id'].startswith('002') and {r['team_id'], r['opp_team_id']} == {home, away}]
    if len(rows) != 2 or len({r['game_id'] for r in rows}) != 1 or {r['team_id'] for r in rows} != {home, away}:
        return None
    rows.sort(key=lambda r: r['team_id'] != home)
    if [r['pts'] for r in rows] != facts['score'] or not all(
        league_logs._valid_counts(r) and r['fga'] and r['plus_minus'] == r['pts']-other['pts']
        and r['win'] == (r['pts'] > other['pts']) for r, other in zip(rows, reversed(rows))):
        return None
    possessions = [league_logs._possessions(r) for r in rows]
    if min(possessions) <= 0:
        return None
    average = sum(possessions) / 2
    # Postgame observations only. The full-game box includes any overtime.
    offense = [round(100 * r['pts'] / average, 1) for r in rows]
    return dict(possessions=round(average, 1), offense=offense, defense=offense[::-1],
                efg=[round(100*(r['fgm']+.5*r['fg3m'])/r['fga'], 1) for r in rows],
                turnover_pct=[round(100*r['tov']/average, 1) for r in rows],
                offensive_rebound_pct=[round(100*r['oreb']/(r['oreb']+opp['dreb']), 1)
                                       if r['oreb']+opp['dreb'] else None for r,opp in zip(rows, reversed(rows))],
                opponent_three_pct=[round(100*r['fg3m']/r['fg3a'], 1) if r['fg3a'] else None
                                    for r in reversed(rows)])


def extra(facts, cache):
    day = date.fromisoformat(facts['day'])
    year = day.year + (day.month >= 8)
    game = dict(day=day, home=schedule.TEAM_BY_ABBR[facts['home']], away=schedule.TEAM_BY_ABBR[facts['away']])
    info = {}
    for side in ('home', 'away'):
        try:
            box = previous_box.fetch(dict(game, venue=side))
            if box.get('status') == 'matched':
                info[side] = box['players']
        except Exception as exc:
            log.warning('learning.minutes %s', type(exc).__name__)
    try:
        if year not in cache:
            cache[year] = None
            cache[year] = league_logs.download(year)
        if cache[year]:
            tables, refs = cache[year]
            stats = box_metrics(tables, facts)
            if stats:
                info.update(stats=stats, sources=refs)
    except Exception as exc:
        log.warning('learning.stats %s', type(exc).__name__)
    return info
