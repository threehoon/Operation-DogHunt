"""Local release rehearsals only. Nothing here changes the production engine or review journal."""
from contextlib import closing
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import sqlite3

from .batch import canonical, digest

_FIELDS = {'algorithm', 'market', 'confidence', 'model', 'prompt'}
_EVENT = {'sequence', 'action', 'actor', 'reason', 'bundle', 'recorded_at', 'evidence_hash'}


def _check_path(path: Path):
    if not path.is_absolute() or '..' in path.parts or any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError('expected absolute local rehearsal path')


def _validate(event):
    if not isinstance(event, dict) or event.keys() != _EVENT or type(event['sequence']) is not int:
        raise ValueError('invalid release record')
    bundle = event['bundle']
    if not isinstance(bundle, dict) or bundle.keys() != _FIELDS or bundle['market'] not in ('total', 'spread'):
        raise ValueError('incomplete version bundle')
    for value in (event['actor'], event['reason'], *bundle.values()):
        if not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 500:
            raise ValueError('invalid version, actor or reason')
    evidence = event['evidence_hash']
    if event['action'] in ('approve', 'activate'):
        if not isinstance(evidence, str) or not re.fullmatch('[0-9a-f]{64}', evidence):
            raise ValueError('release evidence digest required')
    elif evidence is not None:
        raise ValueError('unexpected release evidence')


def _replay(events):
    """Each ledger tracks one market. A rollback consumes the previous activation."""
    stack = []
    approved = None
    last = None
    for i, event in enumerate(events, 1):
        _validate(event)
        when = datetime.fromisoformat(event['recorded_at'])
        if when.tzinfo is None or (last and when < last) or event['sequence'] != i:
            raise ValueError('invalid sequence or time')
        last = when
        action, bundle = event['action'], event['bundle']
        if i == 1:
            if action != 'baseline' or bundle['algorithm'] != 'V2':
                raise ValueError('register V2 before rehearsing')
            stack.append(bundle)
            continue
        if bundle['market'] != stack[-1]['market']:
            raise ValueError('market mismatch')
        binding = (bundle, event['evidence_hash'])
        if action == 'approve' and bundle != stack[-1]:
            approved = binding
        elif action == 'activate' and approved == binding:
            stack.append(bundle)
            approved = None
        elif action == 'rollback' and len(stack) > 1 and bundle == stack[-2]:
            stack.pop()
            approved = None
        else:
            raise ValueError('missing matching approval or invalid rollback target')
    if not stack:
        raise ValueError('empty release ledger')
    return dict(configured=True, mode='rehearsal', current=stack[-1], events=events)


def _history(db):
    events, previous = [], None
    for seq, raw, checksum in db.execute('SELECT seq, body, checksum FROM rehearsal_events ORDER BY seq'):
        event = json.loads(raw)
        if seq != len(events) + 1 or digest([previous, event]) != checksum:
            raise ValueError('damaged release history')
        events.append(event)
        previous = checksum
    return events, previous


def read(path: Path | None) -> dict:
    if path is None:
        return dict(configured=False, mode='rehearsal', current=None, events=[])
    _check_path(path)
    if not path.is_file():
        raise ValueError('missing release history')
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        return _replay(_history(db)[0])


def record(path: Path, action: str, bundle: dict, *, actor: str, reason: str, expected_sequence: int,
           human: bool = False, evidence_hash: str | None = None) -> dict:
    """Explicit offline operation, no HTTP write surface. Never accept stale approvals."""
    _check_path(path)
    if human is not True or type(expected_sequence) is not int or expected_sequence < 0:
        raise ValueError('explicit operator and expected history position required')
    initial = action == 'baseline'
    # Validate a new ledger before creating a private, exclusive file.
    if initial:
        _replay([dict(sequence=expected_sequence + 1, action=action, bundle=bundle, actor=actor, reason=reason,
                      recorded_at=datetime.now(UTC).isoformat(), evidence_hash=evidence_hash)])
        path.touch(mode=0o600, exist_ok=False)
    elif not path.is_file():
        raise ValueError('missing release history')
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if initial:
            db.execute('CREATE TABLE rehearsal_events(seq INTEGER PRIMARY KEY, body TEXT NOT NULL, checksum TEXT NOT NULL)')
        events, previous = _history(db)
        if len(events) != expected_sequence:
            raise ValueError('release history changed')
        event = dict(sequence=expected_sequence + 1, action=action, actor=actor, reason=reason, bundle=bundle,
                     recorded_at=datetime.now(UTC).isoformat(), evidence_hash=evidence_hash)
        result = _replay([*events, event])
        db.execute('INSERT INTO rehearsal_events VALUES (?,?,?)',
                   (event['sequence'], canonical(event).decode(), digest([previous, event])))
        return result
