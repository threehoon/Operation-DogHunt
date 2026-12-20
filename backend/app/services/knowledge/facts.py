"""Build a blind pregame view and a separate V2 comparator from one snapshot set."""
from datetime import datetime, timedelta
import json

from app.schemas.chat import OddsSelection
from app.schemas.odds import OddsBoard, OddsBookmaker, OddsEvent
from app.services.chat.context.payload import build_payload
from app.services.forecast.identity import compatible
from app.services.odds.board import SNAPSHOT_ROOT, STALE_SECONDS
from app.services.odds.injuries import load_injuries
from app.services.odds.schedule import load_schedule
from app.services.odds.season import load_season
from app.services.odds.team_stats import NUMBERS, RATIOS, TEAMS, load_team_stats
from app.services.strategy_lab.capture import market_quote, moment, require, source_time, team_sources
from app.services.strategy_lab.sampling import ET


def snapshots():
    paths = sorted(SNAPSHOT_ROOT.glob('*/snapshot.json'))
    require(paths, '没有本地盘口快照')
    return dict(odds=json.loads(paths[-1].read_bytes()), schedule=load_schedule(),
                season=load_season(), injuries=load_injuries(), team_stats=load_team_stats())


def _one(rows, reason):
    rows = list(rows)
    require(len(rows) == 1, reason)
    return rows[0]


def _fixture(raw, schedule, event_id, at):
    require(raw['sport'] == 'basketball_nba' and raw['odds_format'] == 'decimal', 'wrong_board')
    events = raw['raw_events']
    event = _one((e for e in events if e['id'] == event_id), 'event_identity')
    home, away = event['home_team'], event['away_team']
    require(event['sport_key'] == 'basketball_nba' and home in TEAMS and away in TEAMS and home != away,
            'invalid_teams')
    start = moment(event['commence_time'])
    day = start.astimezone(ET).date().isoformat()
    require(not any(e is not event and {home, away} & {e['home_team'], e['away_team']}
                    and moment(e['commence_time']).astimezone(ET).date().isoformat() == day for e in events),
            'conflicting_event')
    def overlaps(row):
        return row['date'] == day and bool({home, away} & {row['home'], row['away']})
    row = _one(filter(overlaps, schedule['games']), 'schedule_identity')
    require((row['home'], row['away']) == (home, away) and row['id'] > 0 and
            not any(r['id'] == row['id'] or overlaps(r) for r in schedule.get('postponements', [])) and
            not any(k in row for k in ('home_score', 'away_score')) and not row.get('postponed') and
            row.get('season_type', 'regular') == 'regular' and not row.get('postseason'), 'fixture_conflict')
    tip = moment(row['status'])
    require(compatible(tip, start) and at < tip, '开赛时间不一致或已开赛')
    return event, dict(game_id=row['id'], date_et=day, home=home, away=away), tip


def _board(event, game, market, book, end, at):
    require(at - end <= timedelta(seconds=STALE_SECONDS), '盘口快照已过期；仅可用 --replay 离线检查')
    books, seen = [], set()
    for platform in event['bookmakers']:
        key = platform['key']
        require(key and key not in seen, 'duplicate_book')
        seen.add(key)
        matches = [m for m in platform['markets'] if m['key'] == market + 's']
        if not matches:
            continue
        line = _one(matches, 'duplicate_market')
        try:
            if 'last_update' in platform:
                require(moment(platform['last_update']) <= end, 'future_book')
            quote = market_quote(line, market + 's', game, end, at, {})
        except (KeyError, ValueError, TypeError):
            if key == book:
                raise ValueError('所选平台报价过期、缺边或无效') from None
            continue
        books.append(OddsBookmaker(key=key, title=key, markets=[quote]))
    require(any(b.key == book for b in books), '所选平台无该玩法')
    selected = OddsEvent(id=event['id'], commence_time=event['commence_time'], home_team=game['home'],
                         away_team=game['away'], bookmakers=books)
    return OddsBoard(status='available', fetched_at=end.isoformat(), stale=False, message='', events=[selected])


FIELDS = {
    'schedule_rest': ('rest_days', 'back_to_back', 'games_in_4_days'),
    'team_form': ('games', 'wins', 'losses', 'avg_margin', 'avg_points_for', 'avg_points_against', 'last_game'),
    'season_strength': ('games', 'avg_margin', 'rating', 'schedule_strength'),
    'team_efficiency': (*NUMBERS, *RATIOS),
    'injuries': ('listed', 'last_game'),
}


def _pick(row, keys):
    return {k: row[k] for k in keys if k in row}


def _section(section, name, event_id):
    result = _pick(section, ('provider', 'fetched_at', 'stale', 'report_date'))
    rows = section.get('events', {}).get(event_id, {})
    for team in ('home', 'away'):
        row = rows.get(team) or {}
        result[team] = _pick(row, FIELDS[name])
        if name == 'injuries' and row:
            result[team]['players'] = [_pick(player, ('player', 'position', 'status', 'listed_since',
                                                       'new_since_last_game')) for player in row['players']]
    return result


def prepare(sources, event_id: str, book: str, market: str, at: datetime):
    require(market in ('spread', 'total') and sources['schedule'], '需要有效玩法和赛程')
    metadata, ends = {}, {}
    for name, record in sources.items():
        if record is not None:
            metadata[name] = {}
            ends[name] = source_time(name, record, at, metadata[name])
    event, game, tip = _fixture(sources['odds'], sources['schedule'], event_id, at)
    board = _board(event, game, market, book, ends['odds'], at)
    inputs = {k: team_sources(k, sources[k], game, end, tip, metadata[k])
              for k, end in ends.items() if k != 'odds'}
    payload = build_payload(board, OddsSelection(event_id=event_id, bookmaker_key=book),
                            history=[], as_of=at, **inputs)
    card = payload['analysis'][event_id]
    decision = card[market]
    require(decision and decision['book'] == book, '缺少同平台对照')
    quote = payload['events'][0]['bookmakers'][0]['markets'][0]
    # Never copy a Decision wholesale: even its signed point can disclose the selected team.
    facts = dict(**game, event_id=event_id, as_of=at.isoformat(), tip=tip.isoformat(),
                 odds_start=event['commence_time'], book=book, market=market, snapshot=board.fetched_at,
                 quote=quote, history_available=False,
                 consensus=card['consensus_home_point' if market == 'spread' else 'consensus_total'],
                 statistics=_pick(decision, ('estimate', 'expected', 'sample')),
                 scenarios=[_pick(row, ('label', 'value')) for row in decision['scenarios']])
    for name in FIELDS:
        facts[name] = _section(payload[name], name, event_id)
    baseline = _pick(decision, ('status', 'side', 'confidence_reason'))
    return facts, dict(version=card['version'], **baseline), metadata
