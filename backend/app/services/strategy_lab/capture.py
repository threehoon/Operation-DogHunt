"""P0-06 pure sandbox adapter. No loaders, refreshes, ledger, or wall clock.

`at` is the actual decision instant (not a later replay time). Supply one JSON
object per source, in its saved provider shape, not a directory or a list of
versions. Odds: The Odds API US NBA raw_events with decimal spreads/totals;
BDL schedule: dates/games; BDL season: season/games; DunkAPI injuries: teams;
DunkAPI team_stats: ending-year season/teams. All need provider/fetched_at and
capture_completed_at. Only the known post-fetch BDL schedule writer can use a
legacy truncated second as an upper bound. Optional sources are never replaced.
A lock requires schedule identity, both fresh two-sided FanDuel markets, and an
in-window completed board. Other validated books only contribute to consensus.
Version 1 remains frozen for the pilot. Version 2 checks earlier boards and
withholds only the affected market when its movement cannot be verified.
"""
import hashlib
import json
import math
import re
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from app.schemas.odds import OddsBoard, OddsBookmaker, OddsEvent, OddsMarket, OddsOutcome
from app.services.match_analysis import analyze_event
from app.services.odds.board import STALE_SECONDS
from app.services.odds.injuries import injury_context
from app.services.odds.schedule import rest_context, us_date
from app.services.odds.signals import board_lines, market_signals
from app.services.odds.team_form import form_context
from app.services.odds.team_stats import NUMBERS, RATIOS, efficiency_context, season_end_year
from app.services.strategy_lab.sampling import BOOK, ET, MARKETS, OFFSETS, checked_day, instant, stamp

PROVIDERS = dict(odds='The Odds API', schedule='BALLDONTLIE', season='BALLDONTLIE',
                 injuries='DunkAPI', team_stats='DunkAPI')
WINDOW = timedelta(minutes=5)
ISO = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)')


class Invalid(ValueError):
    """A stable rejection code, safe to retain even for rejected input."""


def require(condition, reason):
    if not condition:
        raise Invalid(reason)


def moment(value):
    # fromisoformat silently truncates sub-microsecond fractions at a cutoff.
    require(isinstance(value, str) and ISO.fullmatch(value), 'invalid_timestamp')
    parsed = instant(value)
    require(parsed is not None, 'invalid_timestamp')
    return parsed


def text(value):
    return isinstance(value, str) and bool(value.strip())


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


def source_time(name, rec, at, meta):
    require(isinstance(rec, dict), 'missing_source' if rec is None else 'invalid_source')
    encoded = json.dumps(rec, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    meta.update(sha256=hashlib.sha256(encoded).hexdigest(), **{k: rec.get(k) for k in
                ('provider', 'fetched_at', 'capture_completed_at') if isinstance(rec.get(k), (str, type(None)))})
    require(rec.get('provider') == PROVIDERS[name], 'wrong_provider')
    fetched = moment(rec.get('fetched_at'))
    if 'requested_at' in rec:
        require(moment(rec['requested_at']) <= fetched, 'invalid_request_time')
    if 'capture_completed_at' in rec:
        end = moment(rec['capture_completed_at'])
        require(fetched <= end, 'invalid_completion')
        basis = 'explicit_completion'
    else:
        require(name == 'schedule' and not fetched.microsecond, 'unproven_completion')
        end, basis = fetched + timedelta(seconds=1), 'post_fetch_second_upper_bound'
    meta.update(available_by=stamp(end), basis=basis, age_seconds=(at-end).total_seconds(),
                fetched_age_seconds=(at-fetched).total_seconds())
    require(end <= at, 'late_source')
    return end


def team_sources(name, rec, game, end, tip, meta):
    """Keep only replay inputs. No result from the game/date being predicted."""
    data = {k: rec[k] for k in ('provider', 'fetched_at', 'capture_completed_at') if k in rec}
    day = game['date_et']
    if name in ('season', 'team_stats'):
        require(type(rec.get('season')) is int and rec['season'] == season_end_year(tip) - (name == 'season') and
                rec.get('season_type', 'regular') == 'regular', 'wrong_season')
        data.update(season=rec['season'], season_type='regular')
    if name == 'season' and 'through' in rec:
        data['through'] = checked_day(rec['through'])
        require(data['through'] <= end.astimezone(ET).date().isoformat(), 'future_season_through')
    if name in ('schedule', 'season'):
        rows = rec['games']
        require(isinstance(rows, list), 'invalid_games')
        if name == 'schedule':
            require(isinstance(rec['dates'], list), 'invalid_dates')
            data['dates'] = [checked_day(d) for d in rec['dates']]
            require(day in data['dates'], 'schedule_day_not_covered')
            matches = [r for r in rows if r['id'] == game['game_id'] or
                       (r['date'], r['home'], r['away']) == (day, game['home'], game['away'])]
            require(len(matches) == 1, 'schedule_identity')
            target = matches[0]
            require(type(target['id']) is int and target['id'] == game['game_id'] and
                    (target['date'], target['home'], target['away']) == (day, game['home'], game['away']) and
                    moment(target.get('status')) == tip, 'schedule_identity')
        clean = []
        meta['excluded_score_rows'] = 0
        for r in rows:
            d = checked_day(r['date'])
            if r['id'] == game['game_id'] or d >= day:
                if 'home_score' in r or 'away_score' in r:
                    meta['excluded_score_rows'] += 1
                if name == 'schedule' and r is target:
                    clean.append({k: r[k] for k in ('id', 'date', 'home', 'away', 'status')})
                continue
            require(text(r['home']) and text(r['away']) and r['home'] != r['away'], 'invalid_matchup')
            row = {k: r[k] for k in ('id', 'date', 'home', 'away', 'status') if k in r}
            if 'home_score' in r or 'away_score' in r:
                # A known future result cannot count, even from a nominally early snapshot.
                require(d <= end.astimezone(ET).date().isoformat() and
                        str(r.get('status', '')).lower().startswith('final'), 'unproven_final')
                require(all(type(r.get(k)) is int and 0 < r[k] < 1000 for k in ('home_score', 'away_score'))
                        and r['home_score'] != r['away_score'], 'invalid_final')
                row.update(home_score=r['home_score'], away_score=r['away_score'])
            clean.append(row)
        data['games'] = sorted(clean, key=lambda r: (r['date'], r['home'], r['away']))
    elif name == 'injuries':
        require(isinstance(rec['teams'], dict), 'invalid_teams')
        teams = {k: v for k, v in rec['teams'].items() if k in (game['home'], game['away'])}
        for players in teams.values():
            require(isinstance(players, list), 'invalid_players')
            for p in players:
                require(text(p['player']) and all(v is None or isinstance(v, str) for v in p.values()), 'invalid_player')
                for k in ('listed_since', 'listed_after'):
                    if p.get(k) is not None:
                        require(moment(p[k]) <= end, 'future_injury_listing')
                if p.get('listed_since') and p.get('listed_after'):
                    require(moment(p['listed_after']) <= moment(p['listed_since']), 'invalid_injury_listing')
        if rec.get('report_date'):
            require(checked_day(rec['report_date']) <= end.date().isoformat(), 'future_injury_report')
        data.update(teams=teams, report_date=rec.get('report_date'))
    else:
        teams = rec['teams']  # league-wide rows are used in V2's league efficiency
        require(isinstance(teams, dict), 'invalid_teams')
        for team in teams.values():
            require(isinstance(team, dict) and all(team.get(k) is None or number(team[k]) and abs(team[k]) < 10000
                    for k in (*NUMBERS, *RATIOS)), 'invalid_team_statistics')
            require(all(team.get(k) is None or 1 <= team[k] for k in ('pts', 'pace', 'off_rating', 'def_rating')) and
                    (team.get('games') is None or type(team['games']) is int and team['games'] >= 0), 'invalid_team_statistics')
        data['teams'] = teams
    return deepcopy(data)


def market_quote(m, key, game, end, at, out):
    out.update(updated_at=m.get('last_update'), outcomes=deepcopy(m.get('outcomes')), age_seconds=None)
    updated = moment(m.get('last_update'))
    out['age_seconds'] = (at - updated).total_seconds()
    require(updated <= end, 'future_quote')
    require(out['age_seconds'] <= STALE_SECONDS, 'stale_quote')
    rows = m.get('outcomes')
    require(isinstance(rows, list) and len(rows) == 2, 'not_two_sided')
    names = {game['home'], game['away']} if key == 'spreads' else {'Over', 'Under'}
    require({r['name'] for r in rows} == names and all(number(r['point']) and abs(r['point']) < 1000 and number(r.get('price')) and
            r['price'] > 1 for r in rows), 'invalid_outcomes')
    a, b = (r['point'] for r in rows)
    require(a == (-b if key == 'spreads' else b) and (key == 'spreads' or a > 0), 'inconsistent_line')
    return OddsMarket(key=key, updated_at=m['last_update'], outcomes=[
        OddsOutcome(selection=r['name'], point=r['point'], price=r['price']) for r in rows])


def odds_input(rec, game, at, end, window_start, evidence, *, require_fanduel=True):
    require(rec.get('sport') == 'basketball_nba' and rec.get('region') == 'us' and
            set(rec['markets']) == set(MARKETS) and rec.get('odds_format', 'decimal') == 'decimal', 'wrong_board')
    events = rec['raw_events']
    require(isinstance(events, list), 'invalid_events')
    matches = [e for e in events if e['sport_key'] == 'basketball_nba' and
               (e['home_team'], e['away_team']) == (game['home'], game['away']) and
               moment(e['commence_time']).astimezone(ET).date().isoformat() == game['date_et']]
    require(len(matches) == 1, 'ambiguous_event' if matches else 'event_not_found')
    e = matches[0]
    require(text(e['id']) and sum(r['id'] == e['id'] for r in events) == 1, 'ambiguous_event_id')
    tip = moment(e['commence_time'])
    evidence.update(event_id=e['id'], odds_start_utc=stamp(tip))
    require(at < tip, 'odds_tip_reached')
    require(us_date(e['commence_time']).isoformat() == game['date_et'], 'v2_calendar_mismatch')
    books = []
    for b in e['bookmakers']:
        book = b['key']
        require(text(book) and book not in evidence['quotes'], 'duplicate_or_invalid_book')
        audit = evidence['quotes'][book] = {}
        valid = []
        for m in b['markets']:
            key = m['key']
            if key not in MARKETS:
                continue
            require(key not in audit, 'duplicate_market')
            item = audit[key] = {'book_updated_at': b.get('last_update')}
            try:
                market = market_quote(m, key, game, end, at, item)
                if 'last_update' in b:
                    require(moment(b['last_update']) <= end, 'invalid_book_update')
                valid.append(market)
                item['reason'] = None
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                item['reason'] = str(exc) if isinstance(exc, Invalid) else 'invalid_market'
        if valid:
            books.append(OddsBookmaker(key=book, title=b.get('title', book), markets=valid))
    fixed = evidence['quotes'].get(BOOK, {})
    if BOOK in evidence['quotes']:
        for k in MARKETS:
            fixed.setdefault(k, {'reason': 'absent_market', 'outcomes': [], 'updated_at': None, 'age_seconds': None})
    require(window_start <= end, 'board_outside_window')
    if require_fanduel:
        require(all(k in fixed and not fixed[k]['reason'] for k in MARKETS), 'missing_or_unusable_fanduel')
    event = OddsEvent(id=e['id'], commence_time=e['commence_time'], home_team=game['home'],
                      away_team=game['away'], bookmakers=books)
    return OddsBoard(status='available', fetched_at=stamp(end), stale=False, message='', events=[event])


def _predict(board, inputs, at, history=None, *, stale=False):
    event, = board.events
    schedule, injuries, season, stats = (inputs.get(k) for k in ('schedule', 'injuries', 'season', 'team_stats'))
    # V2 sorts these sources by fetch time. A tie cannot order a score correction.
    if season and moment(schedule['fetched_at']) == moment(season['fetched_at']):
        seen = {}
        for source in (schedule, season):
            for row in source['games']:
                if 'home_score' in row:
                    key = row['date'], row['home'], row['away']
                    score = row['home_score'], row['away_score']
                    require(seen.setdefault(key, score) == score, 'conflicting_score_versions')
    form = form_context(schedule, [event])
    sections = {'schedule_rest': rest_context(schedule, [event], season),
                'injuries': injury_context(injuries, [event], at, form),
                'season_strength': {'status': 'available', 'fetched_at': season['fetched_at']} if season else None,
                'team_efficiency': efficiency_context(stats, [event], at), '_clock': {'now': at, 'stale': stale},
                '_raw': {'schedule': schedule, 'season': season, 'team_stats': stats}}
    signal = market_signals(board, [event], BOOK, history or [])[event.id]
    return analyze_event(event, BOOK, signal, sections).to_dict()


def market_prediction(board, game, evidence, at, previous):
    # Only independently complete, timestamped earlier snapshots for this
    # event and tip can establish movement. Keep their original digests.
    entries = {}
    for record in previous or ():
        meta, quote = {}, {'quotes': {}}
        try:
            end = source_time('odds', record, moment(board.fetched_at), meta)
            require(end < moment(board.fetched_at), 'not_earlier')
            older = odds_input(record, game, end, end, end - WINDOW, quote)
            if (quote['event_id'] != evidence['event_id'] or quote['odds_start_utc'] != evidence['odds_start_utc']):
                continue
            value = meta['sha256'], board_lines(older)
            if entries.setdefault(end, value) != value:
                entries[end] = None
        except (KeyError, AttributeError, ValueError, TypeError, OverflowError):
            continue
    ordered = [(stamp(k), v) for k, v in sorted(entries.items()) if v]
    history = [(time, lines) for time, (_, lines) in ordered]
    card = _predict(board, evidence['inputs'], at, history)
    blocked = {}
    if not history:
        for market in ('spread', 'total'):
            choice = card.get(market)
            if choice and choice.get('status') == 'lean':
                blocked[market] = choice
                card[market] = dict(status='insufficient', side=None, point=None,
                                    confidence_reason='缺可复核的历史盘口', reason='missing_history')
    evidence['history'] = dict(status='verified' if history else 'unavailable',
                               boards=[digest for _, (digest, _) in ordered], withheld=blocked)
    return card


def build_capture(game: dict, at: datetime, snapshots: dict, *, per_market=False) -> dict:
    """Return a JSON-safe lock/miss; never fetch, infer a completion or backfill."""
    evidence = {'format': 'sandbox-capture/1', 'book': BOOK, 'sources': {}, 'inputs': {}, 'quotes': {}, 'history': {
        'status': 'unavailable', 'reason': 'historical_boards_not_supported'}}
    def missing(reason):
        return dict(state='missing', reason=reason, evidence=evidence, prediction=None)

    try:
        require(isinstance(at, datetime) and at.utcoffset() is not None, 'invalid_clock')
        at = at.astimezone(timezone.utc)
        tip = moment(game['start_utc'])
        require(type(game['game_id']) is int and game['game_id'] > 0 and text(game['home']) and text(game['away'])
                and game['home'] != game['away'] and tip.astimezone(ET).date().isoformat() == game['date_et'], 'invalid_game')
        evidence.update(as_of=stamp(at), schedule_start_utc=stamp(tip), game_id=game['game_id'],
                        home=game['home'], away=game['away'], date_et=game['date_et'])
        require(at < tip, 'schedule_tip_reached')
        target = next((tip-timedelta(minutes=m) for m in OFFSETS if
                       tip-timedelta(minutes=m)-WINDOW <= at <= tip-timedelta(minutes=m)), None)
        if target is None:
            return missing('outside_sampling_window')
        evidence['target_utc'] = stamp(target)
        require(isinstance(snapshots, dict), 'invalid_snapshots')
        board = None
        for name in PROVIDERS:
            meta = evidence['sources'][name] = {}
            rec = snapshots.get(name)
            try:
                end = source_time(name, rec, at, meta)
                if name == 'odds':
                    board = odds_input(rec, game, at, end, target-WINDOW, evidence)
                else:
                    evidence['inputs'][name] = team_sources(name, rec, game, end, tip, meta)
                meta['reason'] = None
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
                meta['reason'] = str(exc) if isinstance(exc, Invalid) else 'invalid_source'
        for required in ('odds', 'schedule'):
            if reason := evidence['sources'][required]['reason']:
                return missing(f'{required}:{reason}')
        if per_market:
            from app.services.forecast.identity import compatible
            require(compatible(tip, moment(evidence['odds_start_utc'])), 'odds:odds_start_mismatch')
            evidence['format'] = 'sandbox-capture/2'
            card = market_prediction(board, game, evidence, at, snapshots.get('odds_history'))
        else:
            card = _predict(board, evidence['inputs'], at)
        if not per_market and any((card[k] or {}).get('status') == 'lean' for k in ('spread', 'total')):
            return missing('history_required_to_verify_lean')
        return dict(state='locked', reason=None, evidence=evidence, prediction=card)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        return missing(str(exc) if isinstance(exc, Invalid) else 'invalid_capture_input')
