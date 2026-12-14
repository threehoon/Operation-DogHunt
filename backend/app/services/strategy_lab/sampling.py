"""P0-05: describe a day's hypothetical sampling demand. Read explicit files; print JSON only."""
import argparse
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
OFFSETS = (1440, 360, 60, 15)
BOOK = 'fanduel'
MARKETS = ('spreads', 'totals')


def instant(value):
    """Never let datetime assume the host timezone for an incomplete timestamp."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None
    except ValueError:
        return None


def stamp(t):
    return t.isoformat().replace('+00:00', 'Z')


def checked_day(text):
    if not isinstance(text, str) or date.fromisoformat(text).isoformat() != text:
        raise ValueError('expected an ET date YYYY-MM-DD')
    return text


def load(path):
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError(f'expected a snapshot object: {path.name}')
    return data


def market_names(event):
    """Quote inventory only, not a lock or a claim about market freshness at any target."""
    present = set()
    for book in event['bookmakers']:
        if book['key'] != BOOK:
            continue
        for market in book['markets']:
            key = market['key']
            if key not in MARKETS:
                continue
            expected = {event['away_team'], event['home_team']} if key == 'spreads' else {'Under', 'Over'}
            names = {o['name'] for o in market['outcomes'] if all(type(o.get(k)) in (int, float) and
                     math.isfinite(o[k]) for k in ('point', 'price')) and o['price'] > 1}
            outcomes = market['outcomes']
            if (len(outcomes) == 2 and names == expected and outcomes[0]['point'] ==
                    (-outcomes[1]['point'] if key == 'spreads' else outcomes[1]['point'])):
                present.add(key)
    return sorted(present)


def board_index(board, day):
    by_pair = defaultdict(list)
    if board is None:
        return by_pair
    if (board.get('provider') != 'The Odds API' or board.get('sport') != 'basketball_nba'
            or board.get('region') != 'us' or set(board.get('markets', ())) != set(MARKETS)
            or not isinstance(board.get('raw_events'), list)):
        raise ValueError('expected The Odds API NBA full board (us, spreads+totals)')
    ids = set()
    for event in board['raw_events']:
        if not isinstance(event['id'], str) or not event['id'] or event['id'] in ids:
            raise ValueError('missing or duplicate odds event ID')
        ids.add(event['id'])
        tip = instant(event['commence_time'])
        if tip is None:
            raise ValueError('ambiguous board timestamp')
        if event['sport_key'] == 'basketball_nba' and tip.astimezone(ET).date().isoformat() == day:
            by_pair[event['away_team'], event['home_team']].append(event)
    return by_pair


def completion_bound(snapshot):
    """Explicit completion, or a conservative upper bound for legacy truncated seconds."""
    exact = 'capture_completed_at' in snapshot
    parsed = instant(snapshot.get('capture_completed_at') if exact else snapshot.get('fetched_at'))
    if parsed is None:
        raise ValueError('snapshot must have an offset-aware capture time')
    if exact and (instant(snapshot.get('fetched_at')) is None or parsed < instant(snapshot['fetched_at'])):
        raise ValueError('capture completion precedes fetch time')
    return parsed if exact else parsed + timedelta(seconds=1)


def board_info(matches, captured_by, start):
    if not matches:
        return {'state': 'not_on_snapshot' if captured_by else 'unknown_no_board', 'markets_present': []}
    if len(matches) != 1:
        return {'state': 'ambiguous_match', 'markets_present': []}
    event = matches[0]
    board_start = instant(event['commence_time'])
    info = {'event_id': event['id'], 'board_start_utc': stamp(board_start),
            'start_difference_minutes': (board_start - start).total_seconds() / 60 if start else None}
    if captured_by >= min(start or board_start, board_start):
        return {**info, 'state': 'not_pregame_snapshot', 'markets_present': []}
    markets = market_names(event)
    return {**info, 'state': 'quoted' if len(markets) == len(MARKETS) else 'partial_or_no_fanduel',
            'markets_present': markets}


PROTOCOL = {
    'status': 'proposal_only_requires_user_approval', 'enabled': False, 'fixed_bookmaker': BOOK,
    'markets': MARKETS, 'offset_minutes': OFFSETS, 'primary_minutes_proposed': 60,
    'clock': 'Use the scheduled instant (BDL); odds time is diagnostic only. ET for the slate, UTC for elapsed time.',
    'tolerance': 'Complete within [target-5min, target], strictly before tip; record the actual completion instant.',
    'late': 'Late, missing, failed or outside-window samples stay missing. No retries, hindsight, alternate books or backfill.',
    'reschedule': 'Retain original game ID, schedule version and missed/void slots. For a verified change, append a new schedule version; only plan future targets. No transfer of old locks to the new tip. Cancellation/postponement without a new tip has no new targets.',
    'coverage': 'All games in the saved normalized date-query schedule. Provider normalization excludes postponed or unrecognized teams; this is not independently verified league coverage.',
    'inventory': 'Board state describes only the specified snapshot, never the state at each hypothetical target. No board entry does not prove the game never opened.',
    'unknown_start': 'Retain the game and demand; do not invent a tip, use an odds tip, or compute target instants.',
}


def units(rows, offsets):
    targets = [r['targets_utc'][str(m)] for r in rows for m in offsets if str(m) in r['targets_utc']]
    batched = len(set(targets))  # shared even across offset labels when their instants coincide
    separate = len(rows) * len(offsets)
    return {'board_calls_known_targets': batched, 'board_credits_known_targets': 2 * batched,
            'separate_calls_known_targets': len(targets), 'untimed_game_targets': separate - len(targets),
            'separate_calls_if_times_known': separate, 'separate_credits_if_times_known': 2 * separate,
            'illustrative_board_usd_known_targets': round(2 * batched * 30 / 20_000, 6),
            'illustrative_separate_usd_if_times_known': round(2 * separate * 30 / 20_000, 6)}


def budget(rows, complete):
    return {'basis': 'Counterfactual demand for listed games, not actual captures. Batch only equal UTC deadlines; separate = a full board fetch for each game/offset, no retries. 1 US region x 2 markets: budget 2 Odds API credits/call; actual response may cost less.',
            'whole_day_budget_known': complete and all(r['start_utc'] is not None for r in rows),
            'by_offset_minutes': {str(m): units(rows, [m]) for m in OFFSETS},
            'all_offsets': units(rows, OFFSETS), 'account_cost_usd': None, 'account_quota_remaining': None,
            'currency_assumption': 'Illustration only: public $30/month for 20,000 credits, fully utilized; allocated cost is not marginal billing. Public free 500/month is not this account’s allowance. https://the-odds-api.com/#get-access',
            'billing_source': 'https://the-odds-api.com/liveapi/guides/v4/#get-odds',
            'other_providers': {
                'strategy': 'Budget assumes existing BDL/DunkAPI snapshots are reused (0 extra requests/credits). Missing/stale inputs remain missing; do not call the web refresh chain. No LLM.',
                'if_separately_authorized': 'BDL schedule 1–4 requests per refresh, season 1–15 (100 results/page, 5 requests/min shared); DunkAPI league-wide injuries 1 call/2 credits (4h cache), team stats 1 call/5 credits (20h cache). A cold pair is 2 calls/7 DunkAPI credits. Local 450 credit monthly cap is not account balance. Provider units must not be added together.'},
            'offline_run': {'external_requests': 0, 'credits': 0, 'charge_usd': 0}}


def plan(day, schedule, board):
    checked_day(day)
    if schedule.get('provider') != 'BALLDONTLIE' or not isinstance(schedule.get('games'), list):
        raise ValueError('expected a local BALLDONTLIE schedule snapshot, not an odds board')
    # Recognize the date-query writer contract. Legacy range and other source shapes
    # can supply candidate rows, but do not establish a complete, unfiltered date query.
    known_keys = {'provider', 'games', 'dates', 'fetched_at', 'form_from', 'capture_completed_at', 'postponements'}
    dates = schedule.get('dates', [])
    if not isinstance(dates, list):
        raise ValueError('invalid dates manifest')
    manifest = {checked_day(d) for d in dates}
    postponed = schedule.get('postponements', [])
    if (not isinstance(postponed, list)
            or any(not isinstance(g, dict) or g.get('postponed') is not True or g.get('date') not in manifest
                   or type(g.get('id')) is not int or g['id'] <= 0
                   or not all(isinstance(g.get(k), str) and g[k] for k in ('home', 'away'))
                   or g['home'] == g['away'] for g in postponed)
            or len({g['id'] for g in postponed}) != len(postponed)
            or {g['id'] for g in postponed}.intersection(g['id'] for g in schedule['games'])):
        raise ValueError('invalid postponement manifest')
    reasons = []
    if day not in manifest:
        reasons.append('date_not_in_explicit_query_manifest')
    if manifest and any(g['date'] not in manifest for g in schedule['games']):
        reasons.append('schedule_rows_outside_manifest')
    if set(schedule) - known_keys:
        reasons.append('unverified_query_scope')
    schedule_by = completion_bound(schedule)
    board_by = completion_bound(board) if board is not None else None
    slate = [g for g in schedule['games'] if checked_day(g['date']) == day]
    slate += [dict(g, status='Postponed') for g in postponed if g['date'] == day]
    pairs = Counter((g['away'], g['home']) for g in slate)
    ids = [g['id'] for g in slate]
    if len(set(ids)) != len(ids) or any(type(i) is not int or i <= 0 for i in ids):
        raise ValueError('missing or duplicate schedule identity')
    board_by_pair = board_index(board, day)
    extras = sorted(set(board_by_pair) - set(pairs))
    rows = []
    for game in sorted(slate, key=lambda g: g['id']):
        pair = game['away'], game['home']
        if pair[0] == pair[1] or not all(isinstance(t, str) and t.strip() for t in pair):
            raise ValueError('invalid scheduled matchup')
        start = instant(game.get('status'))
        precision = 'exact_schedule' if start else 'date_only'
        if start and start.astimezone(ET).date().isoformat() != day:
            start, precision = None, 'schedule_date_conflict'
        targets = {str(m): stamp(start - timedelta(minutes=m)) for m in OFFSETS} if start else {}
        info = board_info(board_by_pair[pair], board_by, start) if pairs[pair] == 1 else {
            'state': 'ambiguous_match', 'markets_present': []}
        rows.append({'game_id': game['id'], 'date_et': day, 'away': pair[0], 'home': pair[1],
                     'schedule_status': game.get('status'), 'start_precision': precision,
                     'start_utc': stamp(start) if start else None,
                     'start_et': start.astimezone(ET).isoformat() if start else None,
                     'targets_utc': targets, 'schedule_not_proven_by_offsets_minutes': [m for m in OFFSETS if
                         start and start - timedelta(minutes=m) < schedule_by], 'board': info})
    if extras:
        reasons.append('board_contains_unlisted_matchups')
    if any(r['start_precision'] == 'schedule_date_conflict' for r in rows):
        reasons.append('date_inconsistent_with_scheduled_instant')
    complete = not reasons
    return {'date_et': day, 'protocol': PROTOCOL, 'coverage': {
            'status': 'covered_local_schedule' if complete else 'unknown', 'reasons': reasons,
            'schedule_games': len(rows) if complete else None, 'listed_games': len(rows),
            'board_only_matchups_not_added': extras}, 'games': rows, 'odds_budget': budget(rows, complete)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--date', required=True, help='NBA calendar date in America/New_York (YYYY-MM-DD)')
    cli.add_argument('--schedule', required=True, type=Path, help='explicit local BALLDONTLIE schedule.json')
    cli.add_argument('--odds', type=Path, help='optional explicit saved NBA snapshot.json for board inventory')
    args = cli.parse_args()
    try:
        schedule = load(args.schedule)
        board = load(args.odds) if args.odds else None
        result = plan(args.date, schedule, board)
        result['sources'] = {'schedule': str(args.schedule), 'schedule_fetched_at': schedule['fetched_at'],
                             'odds': str(args.odds) if args.odds else None,
                             'odds_fetched_at': board['fetched_at'] if board else None}
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        cli.error(str(exc))
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()
