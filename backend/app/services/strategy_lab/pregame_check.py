"""按美东比赛日只读检查本机赛前资料。不刷新、不归档、不调用模型。"""
import argparse
from collections import Counter
from datetime import UTC, datetime, timedelta
import json

from app.services.chat import player_form, prediction
from app.services.forecast import local_day, pregame, protocol
from app.services.wagers import WagerError
from . import capture, sampling


def _game(game, records, now):
    row = dict(game_id=game['game_id'], away=game['away'], home=game['home'], tip_et=game['start_et'])
    tip = sampling.instant(game['start_utc'])
    if not tip or now >= tip:
        return dict(row, window='started' if tip else 'no_start')
    deadline = tip - timedelta(minutes=protocol.PRIMARY)
    start = deadline - capture.WINDOW
    window = 'early' if now < start else 'late' if now > deadline else 'primary'
    row.update(window=window, opens_et=start.astimezone(protocol.ET).isoformat(),
               closes_et=deadline.astimezone(protocol.ET).isoformat())
    if window == 'primary':
        trial = protocol.capture(game, protocol.PRIMARY, now, records)
        row['primary_inputs'] = 'verified' if trial['state'] == 'locked' else trial['reason']
    try:
        snapshot, _ = pregame._inputs(game, now, records)
    except WagerError as exc:
        return dict(row, error=exc.code)
    event, = snapshot['events']
    card = snapshot['analysis'][event['id']]
    quotes = [q for book in event['bookmakers'] if book['key'] == protocol.BOOK for q in book['markets']]
    official = snapshot.get('sources', {}).get('injuries', {})
    row.update(verified_markets=sorted(q['key'] for q in quotes),
               official_submitted=official.get('submitted'), official_published_at=official.get('fetched_at'),
               rotation_pending='lineups' in card['checks'])
    try:
        # 与每日预测相同，只有能证明在本轮前完成的赛季快照才可用于统计球员覆盖。
        capture.source_time('season', records.get('season'), now, {})
        comparison = prediction.recent_comparison(snapshot, records['season'], now, pace_versions=[],
                                                  schedule=records['schedule'])
    except capture.Invalid:
        comparison = None
    counts = player_form.coverage(comparison)
    row.update(player_coverage=counts, player_band=player_form.coverage_band(counts))
    return row


def check(day, records, now):
    schedule = records['schedule']
    capture.source_time('schedule', schedule, now, {})
    games = protocol.plan(day, schedule)['games']
    rows = [_game(game, records, now) for game in games]
    return dict(day=day, as_of=now.isoformat(), schedule_at=schedule['fetched_at'],
                odds_at=(records.get('odds') or {}).get('fetched_at'),
                season_at=(records.get('season') or {}).get('fetched_at'),
                injuries_refresh_pending=bool(records.get('injuries_pending_since')),
                windows=dict(Counter(r['window'] for r in rows)),
                player_bands=dict(Counter(r['player_band'] for r in rows if 'player_band' in r)),
                both_markets=sum(set(r.get('verified_markets', [])) == set(sampling.MARKETS) for r in rows),
                both_official=sum(r.get('official_submitted') == {'home': True, 'away': True} for r in rows),
                primary_verified=sum(r.get('primary_inputs') == 'verified' for r in rows),
                games=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', type=sampling.checked_day, required=True)
    args = parser.parse_args()
    print(json.dumps(check(args.day, local_day.inputs(), datetime.now(UTC)), ensure_ascii=False, indent=2))
