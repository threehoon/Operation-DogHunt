"""P0-08 offline day report: expected vs captured slots, settlement state, and offset comparison.

Reads a saved sampling plan and an isolated sandbox history. Never fetches, never scores,
never invents a missing sample. Every number traces back to a revision and an offset, and
per-game counts must add up to the plan: expected = locked + missed + missing + pending +
superseded + unregistered.
"""
from datetime import datetime, timezone

from .sampling import OFFSETS

STATES = ('locked', 'missed', 'missing', 'pending', 'superseded')


def _instant(raw):
    return datetime.fromisoformat(raw.replace('Z', '+00:00')).astimezone(timezone.utc)


def _by_game(history):
    versions = {v['rev']: v for v in history.get('versions', ())}
    slots = {}
    for slot in history.get('slots', ()):
        version = versions.get(slot['rev'])
        if version is None:
            raise ValueError(f"slot revision {slot['rev']} has no version")
        slots.setdefault(version['game']['game_id'], {}).setdefault(slot['offset'], []).append(
            dict(slot, active=bool(version.get('active')), source=version.get('source')))
    return versions, slots


def _latest(entries):
    """Most recent revision wins for a slot label; older ones stay as extra recorded attempts."""
    return max(entries, key=lambda s: s['rev'])


def _counts(entries, expected):
    counts = dict.fromkeys(STATES + ('elapsed', 'extra', 'unregistered', 'unplanned'), 0)
    for offset_entries in entries.values():
        active = [s for s in offset_entries if s['active']]
        counts['extra'] += len(offset_entries) - bool(active)
    for offset in expected:
        active = [s for s in entries.get(offset, ()) if s['active']]
        if not active:
            counts['unregistered'] += 1
            continue
        current = _latest(active)
        counts[current['state']] += 1
        if current['state'] == 'missed' and current['reason'] in ('window_elapsed', 'odds_tip_reached'):
            counts['elapsed'] += 1
    counts['unplanned'] = len(set(entries) - set(expected))
    return counts


def report(day, plan, history, settlement=None):
    if not isinstance(plan, dict) or not isinstance(plan.get('games'), list):
        raise ValueError('expected a saved sampling plan')
    if plan.get('date_et') != day:
        raise ValueError('plan outside the reported day')
    known_revs = {v['rev'] for v in history.get('versions', ())}
    if any(s['rev'] not in known_revs for s in history.get('slots', ())):
        raise ValueError('settlement history contains a slot without a schedule version')
    history = dict(history, versions=[v for v in history.get('versions', ()) if v['game']['date_et'] == day])
    eligible_revs = {v['rev'] for v in history['versions']}
    history['slots'] = [s for s in history.get('slots', ()) if s['rev'] in eligible_revs]
    _, slots = _by_game(history)
    planned = {row['game_id'] for row in plan['games']}
    if len(planned) != len(plan['games']):
        raise ValueError('duplicate game in sampling plan')
    coverage = dict.fromkeys(STATES + ('elapsed', 'extra', 'unregistered', 'unplanned', 'untimed_games',
                                       'games', 'expected', 'settled', 'scored', 'void', 'awaiting_settlement'), 0)
    games, settlement_by_game = [], {}
    for row in plan['games']:
        if row.get('date_et') != day:
            raise ValueError('plan game outside the reported day')
        game_id = row['game_id']
        expected = sorted(int(minutes) for minutes in row.get('targets_utc', {}))
        entries = {offset: value for offset, value in slots.get(game_id, {}).items()}
        counts = _counts(entries, expected)
        counts['expected'] = len(expected)
        if not expected:
            coverage['untimed_games'] += 1
        for key in counts:
            coverage[key] += counts[key]
        games.append(dict(game_id=game_id, home=row['home'], away=row['away'],
                          start_utc=row.get('start_utc'), start_precision=row.get('start_precision'),
                          expected_offsets=expected, counts=counts,
                          slots=[dict(rev=s['rev'], offset=s['offset'], target=s['target'], state=s['state'],
                                      reason=s['reason'], recorded=s['recorded'], active=s['active'],
                                      source=s['source'])
                                 for offset in sorted(entries, reverse=True)
                                 for s in sorted(entries[offset], key=lambda x: x['rev'], reverse=True)]))
        settlement_by_game[game_id] = dict(settled=0, void=0, awaiting=0)
    coverage['games'] = len(games)
    coverage['expected'] = sum(g['counts']['expected'] for g in games)
    coverage['unplanned'] += sum(len(offsets) for game_id, offsets in slots.items() if game_id not in planned)
    comparison = compare(history, settlement)
    planned_offsets = {g['game_id']: set(g['expected_offsets']) for g in games}
    for item in comparison:
        if item['game_id'] not in planned:
            continue
        for entry in item['entries']:
            if not entry['active'] or entry['status'] is None or entry['offset'] not in planned_offsets[item['game_id']]:
                # An empty market card is not a forecast waiting for a result.
                continue
            bucket = settlement_by_game[item['game_id']]
            if entry['settle_state'] in ('settled', 'no_decision'):
                coverage['settled'] += 1
                coverage['scored'] += entry['estimate_error'] is not None
                bucket['settled'] += 1
            elif entry['settle_state'] == 'void':
                coverage['void'] += 1
                bucket['void'] += 1
            else:
                coverage['awaiting_settlement'] += 1
                bucket['awaiting'] += 1
    for game in games:
        game['settlement'] = settlement_by_game[game['game_id']]
    view = dict(kind='isolated_day_report_not_prospective_results', date_et=day,
                generated_from=dict(plan_date=plan.get('date_et')), coverage=coverage, games=games,
                comparison=comparison)
    return view


def _settlement_index(settlement):
    """A settlement row belongs to one locked slot; fall back to the game only when it names no slot."""
    index = {}
    for row in (settlement or {}).get('rows', ()):
        # A slot-level row must not double as the game-level fallback, or it would leak to every offset.
        if row.get('rev') is None or row.get('offset') is None:
            index[(row['game_id'], row['market'])] = row
        else:
            index[(row['game_id'], row['market'], row['rev'], row['offset'])] = row
    return index


def compare(history, settlement=None):
    """Same game and market across sampling times: estimates, deltas, and each slot's settlement state."""
    versions = {v['rev']: v for v in history.get('versions', ())}
    index = _settlement_index(settlement)
    rows = {}
    for slot in history.get('slots', ()):
        if slot.get('state') != 'locked' or not slot.get('data'):
            continue
        version = versions[slot['rev']]
        prediction = (slot['data'] or {}).get('prediction') or {}
        for market in ('spread', 'total'):
            card = prediction.get(market) or {}
            key = (version['game']['game_id'], market)
            settled = index.get(key + (slot['rev'], slot['offset'])) or index.get(key) or {}
            state = settled.get('status_effective', 'unsettled')
            rows.setdefault(key, []).append(dict(
                rev=slot['rev'], offset=slot['offset'], active=bool(version.get('active')),
                locked_at=slot.get('recorded'), status=card.get('status'), side=card.get('side'),
                point=card.get('point'), estimate=card.get('estimate'), settle_state=state,
                estimate_error=settled.get('estimate_error'),
                settle_reason=settled.get('reason'),
                settled=(dict(result=settled['result'], score=settled.get('score'), source='settlement')
                         if state == 'settled' else None)))
    out = []
    for (game_id, market), entries in sorted(rows.items()):
        entries.sort(key=lambda e: (-e['offset'], e['rev']))
        base = next((e['estimate'] for e in entries if e['active'] and e['estimate'] is not None), None)
        for entry in entries:
            entry['delta_vs_first'] = (round(entry['estimate'] - base, 4)
                                       if entry['active'] and entry['estimate'] is not None and base is not None else None)
        settled = next((e['settled'] for e in entries if e['settled']), None)
        out.append(dict(game_id=game_id, market=market, entries=entries, settled=settled))
    return out


def offsets_summary(view):
    """Expected vs captured per offset. Older or unplanned slots stay in the detail only."""
    keys = ('expected', 'locked', 'missed', 'missing', 'pending', 'superseded', 'unregistered')
    table = {str(m): dict.fromkeys(keys, 0) for m in OFFSETS}
    for game in view['games']:
        for offset in game['expected_offsets']:
            row = table.setdefault(str(offset), dict.fromkeys(keys, 0))
            row['expected'] += 1
        registered = {s['offset']: s for s in reversed(game['slots']) if s['active']}
        for offset in game['expected_offsets']:
            slot = registered.get(offset)
            table[str(offset)][slot['state'] if slot else 'unregistered'] += 1
    return table
