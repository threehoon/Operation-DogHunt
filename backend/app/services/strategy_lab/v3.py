"""Independent NBA score candidates. Only pregame inputs enter this module."""

from datetime import date, timedelta
from math import isfinite, isclose
from statistics import fmean

from app.services.odds.team_stats import MIN_TEAM_GAMES, STALE_HOURS, TEAMS

from .sampling import ET, instant

VERSION = 'v3-research/1'
STYLE = {
    'shooting': ('efg_pct', 'opp_efg_pct'),
    'three': ('three_rate', 'opp_three_rate'),
    'paint': ('paint_rate', 'opp_paint_rate'),
    'free_throws': ('ft_rate', 'opp_ft_rate'),
    'transition': ('transition_rate', 'opp_transition_rate'),
}


def numeric(value, low, high):
    return type(value) in (int, float) and isfinite(value) and low <= value <= high


def _known(record, as_of):
    fetched = instant(record.get('fetched_at'))
    return fetched is not None and timedelta(0) <= as_of - fetched <= timedelta(hours=STALE_HOURS)


def _team_metrics(teams, name):
    team = teams.get(name, {})
    if not (type(team.get('games')) is int and team['games'] >= MIN_TEAM_GAMES
            and numeric(team.get('pace'), 65, 140)
            and all(numeric(team.get(k), 65, 175) for k in ('off_rating', 'def_rating'))):
        return None
    return team


def baseline(teams, home, away):
    """Project common possessions and multiply by each side's opponent-adjusted PPP."""
    left, right = _team_metrics(teams, home), _team_metrics(teams, away)
    league_rows = [team for name in teams if name in TEAMS and (team := _team_metrics(teams, name))]
    if left is None or right is None or len(league_rows) < 24:
        return None
    league_rows = sorted(league_rows, key=lambda row: (row['games'], row['off_rating']))
    league = sum(r['off_rating'] * r['games'] for r in league_rows) / sum(r['games'] for r in league_rows)
    pace = 2 / (1 / left['pace'] + 1 / right['pace'])
    home_ppp = left['off_rating'] * right['def_rating'] / league / 100
    away_ppp = right['off_rating'] * left['def_rating'] / league / 100
    return dict(possessions=pace, home_ppp=home_ppp, away_ppp=away_ppp, league_rating=league,
                league_teams=len(league_rows), home_games=left['games'], away_games=right['games'],
                home_points=pace * home_ppp, away_points=pace * away_ppp)


def _style(profile, label):
    attack, defense = STYLE[label]
    keys = ('home', 'away', 'league')
    if not all(isinstance(profile.get(k), dict) for k in keys):
        return None
    h, a, league = (profile[k] for k in keys)
    values = [r.get(k) for r in (h, a) for k in (attack, defense)] + [league.get(attack), league.get(defense)]
    if not all(numeric(v, 0, 100) for v in values):
        return None
    ha, hd, aa, ad, avg_a, avg_d = values
    # The centered interaction isolates matchup fit from the average offense/defense already in A.
    return ((ha - avg_a) * (ad - avg_d) / 100, (aa - avg_a) * (hd - avg_d) / 100)


def _profile(teams, home, away):
    league = {}
    for key in {field for pair in STYLE.values() for field in pair}:
        values = [team[key] for name, team in sorted(teams.items())
                  if name in TEAMS and _team_metrics(teams, name) and numeric(team.get(key), 0, 100)]
        if len(values) >= 24:
            league[key] = fmean(values)
    return dict(home=teams.get(home), away=teams.get(away), league=league)


def _pregame(record, time, fields):
    if not isinstance(record, dict) or set(record) != {'source', 'version', 'available_at', *fields}:
        return False
    observed = instant(record['available_at'])
    return bool(observed and observed <= time and all(isinstance(record[k], str) and record[k].strip()
                                                     for k in ('source', 'version')))


def _rotation_team(rows, injury_status):
    if not isinstance(rows, list) or not rows:
        return None
    ids, projected_starters = set(), 0
    expected = ('player_id', 'starter', 'expected_min', 'reference_min', 'off_impact', 'def_impact')
    for r in rows:
        if not isinstance(r, dict) or set(r) != set(expected):
            return None
        player = r['player_id']
        if not isinstance(player, str) or not player or player in ids:
            return None
        ids.add(player)
        if type(r['starter']) is not bool or not all(numeric(r[k], 0, 48) for k in ('expected_min', 'reference_min')):
            return None
        projected_starters += r['starter']
        if r['starter'] and not r['expected_min']:
            return None
        if not all(numeric(r[k], -30, 30) for k in ('off_impact', 'def_impact')):
            return None
        if injury_status.get(player) == 'out' and r['expected_min']:
            return None
    if projected_starters != 5 or not all(isclose(sum(r[k] for r in rows), 240, abs_tol=0.05)
                                          for k in ('expected_min', 'reference_min')):
        return None
    if set(player for player, status in injury_status.items() if status == 'out') - ids:
        return None
    return tuple(sum((r['expected_min'] - r['reference_min']) * r[k] / 48 for r in rows)
                 for k in ('off_impact', 'def_impact'))


def _rotation(record, injuries, source, as_of, base, home, away):
    if not (_pregame(record, as_of, {'lineup_status', 'injury_version', 'teams'})
            and record['lineup_status'] in ('projected', 'confirmed')
            and record['injury_version'] and record['injury_version'] == source
            and isinstance(record['teams'], dict) and injuries and _known(injuries, as_of)):
        return None
    injury_teams = injuries.get('teams', {})
    if not all(isinstance(injury_teams.get(team), list) for team in (home, away)):
        return None
    output = []
    for name in (home, away):
        statuses = {r['player_id']: str(r.get('status')).lower() for r in injury_teams[name]
                    if r.get('player_id')}
        result = _rotation_team(record['teams'].get(name), statuses)
        if result is None:
            return None
        output.append(result)
    (ho, hd), (ao, ad) = output
    pace = base['possessions'] / 100
    return ((ho - ad) * pace, (ao - hd) * pace)


def _rest(schedule, team, day):
    if not schedule:
        return None
    values = set(schedule.get('dates', ()))
    for back in range(1, 6):
        prev = (day - timedelta(days=back)).isoformat()
        if prev not in values:
            return None
        if any(row['date'] == prev and team in (row['home'], row['away'])
               and row.get('home_score') is not None and row.get('away_score') is not None
               for row in schedule['games']):
            return back - 1
    return 5  # At least five rest days, coverage explicitly includes all five.


def features(inputs, home, away, as_of, tip, sources, extras=None):
    """Return source-backed candidates and a reason for each absent feature."""
    output = dict(base=None, factors={}, missing={}, groups={}, sources=sources)
    if as_of is None or tip is None or as_of >= tip:
        raise ValueError('research observation must be before tipoff')
    extras = extras or {}
    stats = inputs.get('team_stats') or {}
    teams = stats.get('teams', {})
    expected_season = tip.astimezone(ET).year + (tip.astimezone(ET).month >= 8)
    if _known(stats, as_of) and stats.get('season') == expected_season and stats.get('season_type', 'regular') == 'regular':
        output['base'] = baseline(teams, home, away)
    if not output['base']:
        output['missing']['A'] = 'missing_stale_or_insufficient_team_ratings'
    factors, missing = output['factors'], output['missing']
    style = extras.get('style')
    profile = _profile(teams, home, away) if output['base'] else {}
    if _pregame(style, as_of, {'home', 'away', 'league'}):
        output['sources'] = dict(output['sources'], style=style)
    for name in STYLE:
        local = _style(profile, name)
        potential = _style(style, name) if _pregame(style, as_of, {'home', 'away', 'league'}) else None
        if local is None and potential is None:
            missing[name] = 'paired_attack_defense_profile_unavailable'
        else:
            factors[name] = local if local is not None else potential

    rotation = extras.get('rotation')
    adjustment = (_rotation(rotation, inputs.get('injuries'), sources.get('injuries'), as_of,
                            output['base'], home, away) if output['base'] else None)
    if adjustment is None:
        missing['rotation'] = 'missing_verified_injuries_or_pregame_240_minute_rotation'
    else:
        factors['rotation'] = adjustment
        output['groups']['lineup_status'] = rotation['lineup_status']
        output['sources'] = dict(output['sources'], rotation=rotation)

    day = tip.astimezone(ET).date()
    rest = tuple(_rest(inputs.get('schedule'), team, day) for team in (home, away))
    if None in rest:
        missing['rest'] = 'missing_continuous_recent_schedule'
    else:
        factors['rest'] = tuple(float(n) for n in rest)
        factors['back_to_back'] = tuple(float(n == 0) for n in rest)
        output['groups']['back_to_back'] = '/'.join('yes' if n == 0 else 'no' for n in rest)
    setting = extras.get('setting')
    if (_pregame(setting, as_of, {'neutral', 'competition'}) and type(setting['neutral']) is bool
            and setting['competition'] in ('regular', 'cup', 'playoffs')):
        neutral = setting['neutral']
        factors['neutral'] = (float(neutral), float(neutral))
        factors['neutral_home'] = (float(neutral), 0.0)
        factors['cup'] = (float(setting['competition'] == 'cup'),) * 2
        output['groups'].update(neutral=neutral, competition=setting['competition'])
        output['sources'] = dict(output['sources'], setting=setting)
    else:
        missing['neutral'] = missing['cup'] = 'verified_pregame_event_type_unavailable'
    return output
