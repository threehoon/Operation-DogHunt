"""Post-prediction scoring from local season archives, never prediction inputs.

Match exactly on Eastern game date and ordered team names (B-01). Use the
latest *matching observation*, ordered by capture completion in UTC (legacy
archives without that field use fetched_at). Do not revive an earlier score
when the newer observation is unconfirmed. Persist the returned JSON values,
not the paths: a fresh call sees revisions, an already frozen batch does not.
"""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo


_EASTERN = ZoneInfo('America/New_York')
_FINAL = re.compile(r'final(?:[ /]+(?:[1-9]\d*)?ot)?', re.I | re.ASCII)


def _instant(raw):
    if not isinstance(raw, str):
        return None
    try:
        stamp = datetime.fromisoformat(raw)
        return stamp.astimezone(timezone.utc) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _label(reason, source=None, score=None):
    return {'score': score, 'source': source, 'reason': reason}


def _cards(cards):
    identities = defaultdict(set)
    claimants = defaultdict(set)
    for card in cards:
        event = card.get('event_id')
        if not isinstance(event, str) or not event.strip():
            raise ValueError('card lacks a nonempty string event_id')
        start = _instant(card.get('commence_time'))
        home, away = card.get('home'), card.get('away')
        if start is None or not all(isinstance(t, str) and t.strip() for t in (home, away)) or home == away:
            identities[event].add(None)
            continue
        key = (start.astimezone(_EASTERN).date().isoformat(), home, away)
        identities[event].add((key, start))
        claimants[key].add(event)

    wanted, labels = {}, {}
    for event in sorted(identities):
        variants = identities[event]
        if len(variants) != 1:
            labels[event] = _label('ambiguous_card')
        elif None in variants:
            labels[event] = _label('invalid_card')
        else:
            key, start = next(iter(variants))
            if len(claimants[key]) == 1:
                wanted[key] = (event, start)
                labels[event] = _label('no_matching_game')
            else:
                labels[event] = _label('ambiguous_card')
    return wanted, labels


def _observation(game, start, completed, source):
    if completed <= start:
        return _label('not_after_tipoff', source)
    status = game.get('status')
    if not isinstance(status, str) or not _FINAL.fullmatch(status.strip()):
        return _label('not_final', source)
    scores = [game.get('home_score'), game.get('away_score')]
    if not all(type(s) is int and s > 0 for s in scores) or scores[0] == scores[1]:
        return _label('invalid_final_score', source)
    return _label('final', source, scores)


def _resolve(versions, keys_by_id):
    # All snapshots are from the normalized season feed. Distinct game IDs for
    # one key are not revisions of the same game, even if the scores agree.
    ids = {v['source']['game_id'] for rows in versions.values() for v in rows if v['source']['game_id'] is not None}
    if len(ids) > 1 or any(len(keys_by_id[i]) > 1 for i in ids):
        return {**_label('ambiguous_game'), 'game_ids': sorted(ids)}
    history = []
    for completed in sorted(versions):
        rows = versions[completed]  # collected in deterministic relative path order
        value = rows[0]
        if any((v['score'], v['reason']) != (value['score'], value['reason']) for v in rows):
            value = {**_label('ambiguous_observation'), 'paths': sorted({v['source']['path'] for v in rows})}
        if not history or (value['score'], value['reason']) != (history[-1]['score'], history[-1]['reason']):
            history.append(value)
    return {**value, 'history': history}


def freeze_labels(root: Path, cards: list[dict]) -> dict:
    """Return detached, JSON-serializable labels keyed by event ID; root is data/."""
    wanted, labels = _cards(cards)
    if not wanted:
        return labels
    versions = defaultdict(lambda: defaultdict(list))
    keys_by_id = defaultdict(set)
    invalid = {}
    for path in sorted((root / 'season').glob('*/season.json')):
        source = {'path': path.relative_to(root).as_posix()}
        try:
            if any(p.is_symlink() for p in (path, path.parent, root / 'season')):
                raise ValueError('not a local season snapshot')
            raw = path.read_bytes()
            source['sha256'] = sha256(raw).hexdigest()
            snapshot = json.loads(raw)
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get('games'), list):
                raise ValueError('missing games array')
        except (OSError, ValueError):
            # Cannot determine which cards this uninspectable version touches.
            for event, _ in wanted.values():
                invalid.setdefault(event, _label('invalid_snapshot', source))
            continue
        fetched = _instant(snapshot.get('fetched_at'))
        completed = _instant(snapshot.get('capture_completed_at', snapshot.get('fetched_at')))
        source.update(fetched_at=snapshot.get('fetched_at'), capture_completed_at=snapshot.get('capture_completed_at'))
        for game in snapshot['games']:
            if not isinstance(game, dict):
                continue
            key = tuple(game.get(k) for k in ('date', 'home', 'away'))
            if not all(isinstance(k, str) for k in key):
                continue
            game_id = game.get('id')
            if type(game_id) is int:
                keys_by_id[game_id].add(key)
            if key not in wanted:
                continue
            event, start = wanted[key]
            if fetched is None or completed is None or completed < fetched:
                invalid.setdefault(event, _label('invalid_snapshot_time', source))
                continue
            if game_id is not None and type(game_id) is not int:
                invalid.setdefault(event, _label('invalid_game_id', source))
                continue
            row = _observation(game, start, completed, {**source, 'game_id': game_id})
            versions[event][completed].append(row)
    labels.update({event: _resolve(rows, keys_by_id) for event, rows in versions.items()})
    labels.update(invalid)
    return labels
