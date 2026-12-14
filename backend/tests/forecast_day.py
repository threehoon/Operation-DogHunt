"""One synthetic board per window, no I/O. All timestamps are UTC."""
from copy import deepcopy
from datetime import timedelta

from app.services.forecast import protocol
from app.services.strategy_lab.sampling import stamp
from app.services.wager_games import TEAM_CODE
from test_forecast_protocol import daily_inputs
from test_lab_capture import AT, DAY, TIP

VERSIONS = {'algorithm': 'match_analysis_v2', 'model': 'offline', 'prompt': 'daily-v1'}
REGISTER = AT - timedelta(hours=25)


def schedule(count=11):
    teams = sorted(TEAM_CODE)
    games = [dict(id=9700+i, date=DAY, status=TIP, home=teams[i*2], away=teams[i*2+1]) for i in range(count)]
    return dict(provider='BALLDONTLIE', dates=[DAY], games=games, fetched_at=stamp(REGISTER-timedelta(seconds=1)),
                capture_completed_at=stamp(REGISTER))


def observe(offset, count=11):
    records, target = daily_inputs(offset)
    slate = schedule(count)
    records['schedule'] = slate
    odds = records['odds']
    example, = odds['raw_events']
    events = []
    for row in slate['games']:
        event = deepcopy(example)
        event.update(id=f"day-{row['id']}", home_team=row['home'], away_team=row['away'])
        spread = event['bookmakers'][0]['markets'][0]
        for side, outcome in zip(('home', 'away'), spread['outcomes'], strict=True):
            outcome['name'] = row[side]
        events.append(event)
    odds['raw_events'] = events
    return {'odds': odds, 'schedule': slate}, target - timedelta(seconds=40)


def manifest(count=11):
    return protocol.plan(DAY, schedule(count))


def finals(count=11):
    data = schedule(count)
    data.update(fetched_at=stamp(AT+timedelta(hours=5)), capture_completed_at=stamp(AT+timedelta(hours=5, seconds=1)))
    for i, row in enumerate(data['games']):
        row.update(status='Final/OT', starts_at=TIP, home_score=110+i, away_score=106)
    return data
