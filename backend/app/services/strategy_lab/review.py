"""P2 research notes and the sole approval journal. Approval does not publish a note."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

from app.services.odds.schedule import TEAM_BY_ABBR
from . import ablation, batch, diagnostics, research
from .sampling import ET, checked_day, instant

MIN_REVIEW_GAMES = 120
MIN_REVIEW_DAYS = 12
MIN_VETO_DIRECTIONS = 40


def _reference(row):
    return dict(game_id=row['game_id'], day=row['day'], home=row['home'], away=row['away'],
                as_of=row['as_of'], batch_id=row['batch_id'])


def _hypothesis(market, key, statement, support, counter, unavailable, refutation):
    material = dict(market=market, key=key, statement=statement, support=support, counterexamples=counter,
                    sample_n=len(support)+len(counter), unavailable=unavailable, refutation=refutation,
                    status='insufficient_evidence', protocol=research.PROTOCOL)
    return dict(material, id=batch.digest(material))


def draft(report, gated=None):
    market = report['market']
    positive, negative, gaps, covered, no_score = [], [], [], [], 0
    unobserved = 0
    for row in report['rows']:
        if not instant(row['as_of']) or row['missing'].get('A') == 'no_valid_primary_lock':
            # No frozen prediction: neither evidence of rotation coverage nor a counterexample.
            unobserved += 1
            no_score += 1
            continue
        m = row['markets'].get(market, {})
        ref = _reference(row)
        result = row['score']
        if result is None or m.get('V2') is None:
            no_score += 1
        else:
            h, a = result
            actual = h + a if market == 'total' else h - a
            signed_error = m['V2'] - actual
            facts = dict(ref, v2=m['V2'], actual=actual, signed_error=signed_error)
            (positive if signed_error > 0 else negative).append(facts)
        (gaps if row['missing'].get('rotation') else covered).append(dict(ref,
            reason=row['missing'].get('rotation')))
    result = [
        _hypothesis(market, 'estimate_bias', 'V2 的点估计可能偏高。', positive, negative, no_score,
                    '连续未见日期按日重采样，平均有符号误差的区间若包含零或落到零下，放弃偏高假设。'),
        _hypothesis(market, 'rotation_inputs', '缺可核对的预计轮换可能是覆盖率瓶颈。', gaps, covered, unobserved,
                    '在完整赛程逐场审计冻结的伤病版本及两队各 240 预计分钟，缺失率低于预注册的 20% 则推翻。'),
    ]
    if gated is not None:
        refs = {r['game_id']: _reference(r) for r in report['rows']}
        selected = [ablation.simulate(r, 'ROTATION') for r in gated if r['market'] == market]
        forfeit, preserved, unavailable = [], [], 0
        for raw, simulated in zip((r for r in gated if r['market'] == market), selected):
            if raw['event_id'] not in refs:
                raise ValueError('gate evidence does not belong to research input')
            # A single replay win can motivate a hypothesis. It cannot establish an erroneous pass.
            outcomes = simulated['result']
            if simulated['group'] == 'only_removed' and outcomes in ('win', 'loss', 'push'):
                evidence = dict(refs[raw['event_id']], simulation=simulated)
                (forfeit if outcomes == 'win' else preserved).append(evidence)
            else:
                unavailable += 1
        result.append(_hypothesis(market, 'rotation_veto', '仅被轮换挡住的个别观望，可能值得复查。',
                                  forfeit, preserved, unavailable,
                                  '固定时点和平台，至少收集 40 个有效反事实方向；扣除走盘后，赔率门槛未过则放弃。'))
    return dict(kind='ai_review_draft', market=market, protocol=research.PROTOCOL, hypotheses=result)


_TEAM_CODES = {n.casefold(): key for key, name in TEAM_BY_ABBR.items() for n in (name, key)}


def _team(raw):
    name = ' '.join(raw.split()).casefold()
    return _TEAM_CODES.get(name, name)


def _fixtures(cases):
    identities, games = set(), set()
    for item in cases:
        checked_day(item['day'])
        if (not _text(item.get('home')) or not _text(item.get('away'))
                or _team(item['home']) == _team(item['away'])):
            raise ValueError('invalid fixture teams')
        fixture = (item['day'], _team(item['home']), _team(item['away']))
        game = item.get('game_id')
        digest = item.get('batch_id')
        if (not instant(item['as_of']) or type(game) not in (str, int) or not str(game).strip()
                or not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest)):
            raise ValueError('invalid reference to frozen case')
        if fixture in identities or str(game) in games:
            raise ValueError('duplicate fixture in validation evidence')
        identities.add(fixture)
        games.add(str(game))
    return identities


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _check_validation(candidate, evidence, recorded):
    if (evidence['hypothesis_id'] != candidate['id'] or evidence['market'] != candidate['market']
            or evidence['protocol'] != candidate['protocol'] or evidence['result'] != 'supported'
            or not _text(evidence.get('method')) or not _text(evidence.get('result_ref'))):
        raise ValueError('new evidence must document support for this hypothesis and protocol')
    if not isinstance(evidence.get('counterexamples'), list):
        raise ValueError('validation must disclose counterexamples')
    observed = _fixtures(evidence['cases'])
    origin = _fixtures(candidate['support'] + candidate['counterexamples'])
    counters = _fixtures(evidence['counterexamples'])
    original_ids = {str(c['game_id']) for c in candidate['support'] + candidate['counterexamples']}
    registered = {_identity(c) for c in evidence['cases']}
    if (origin.intersection(observed) or not counters.issubset(observed)
            or original_ids.intersection(str(c['game_id']) for c in evidence['cases'])
            or any(_identity(c) not in registered for c in evidence['counterexamples'])):
        raise ValueError('validation repeats the original fixtures or contains unrelated counterexamples')
    if len(observed) < MIN_REVIEW_GAMES or len({row[0] for row in observed}) < MIN_REVIEW_DAYS:
        raise ValueError('insufficient independent games or game dates')
    if any(not recorded < instant(row['as_of']) for row in evidence['cases']):
        raise ValueError('validation game predates the registered hypothesis')
    if evidence.get('mode') != 'prospective':
        raise ValueError('validation must use prospective evidence')
    # Free-form reviews do not carry an experiment type. Require the independent
    # verifier to classify them instead of guessing from the author's wording.
    manual = candidate['key'].startswith('forecast_')
    if manual and type(evidence.get('rotation_veto')) is not bool:
        raise ValueError('manual review must classify rotation_veto')
    if candidate['key'] == 'rotation_veto' or (manual and evidence['rotation_veto']):
        settled = evidence.get('settled_directions')
        if type(settled) is not int or not MIN_VETO_DIRECTIONS <= settled <= len(observed):
            raise ValueError('invalid number of settled directional trials')


def require_evidence(candidate, evidence, at):
    if candidate.get('key') == 'daily_calibration_v1':
        from app.services.forecast.learning.approval import verify_archive
        return verify_archive(candidate, evidence, at)
    from .review_evidence import proof
    try:
        digest = proof(evidence, at, kind=candidate['key'], rotation=candidate['key'] == 'rotation_veto' or bool(evidence.get('rotation_veto')))
    except (ValueError, TypeError, OSError, KeyError, AttributeError, ArithmeticError, sqlite3.Error,
            RecursionError, IndexError, StopIteration) as exc:
        raise ValueError('validation report cannot be independently verified') from exc
    if evidence['result_ref'] != digest:
        raise ValueError('validation report has changed')


def _identity(case):
    return tuple(case[k] for k in ('game_id', 'day', 'home', 'away', 'as_of', 'batch_id'))


def _check_game_days(cases, recorded):
    # The 24h lock may be on an earlier ET date. A game cannot be in the
    # future at review or precede its own independent pregame observation.
    last_day = recorded.astimezone(ET).date().isoformat()
    for case in cases:
        observed = instant(case['as_of'])
        if observed > recorded or not observed.astimezone(ET).date().isoformat() <= case['day'] <= last_day:
            raise ValueError('invalid game day or future observation')


def _check_transition(previous, action, hypothesis, actor, payload, time):
    if not isinstance(actor, str) or not actor.strip() or not time or time.utcoffset() is None:
        raise ValueError('review must identify an actor and an aware time')
    last = previous[-1] if previous else None
    expected = {'propose': None, 'verify': 'propose', 'approve': 'verify'}
    if last and time < instant(last['recorded_at']):
        raise ValueError('review time moved backwards')
    if action == 'withdraw':
        if not last or last['action'] == 'withdraw' or not _text(payload.get('reason')):
            raise ValueError('withdrawal requires an existing entry and a human reason')
    elif action not in expected or (last['action'] if last else None) != expected[action]:
        raise ValueError('invalid review transition')
    if action == 'propose':
        material = {k: v for k, v in payload.items() if k != 'id'}
        if payload.get('id') != hypothesis or batch.digest(material) != hypothesis:
            raise ValueError('hypothesis ID does not match frozen proposal')
        if payload['protocol'] != research.PROTOCOL or payload['market'] not in ('total', 'spread'):
            raise ValueError('unknown research protocol or market')
        if (not all(_text(payload.get(k)) for k in ('key', 'statement', 'refutation'))
                or payload.get('status') != 'insufficient_evidence'
                or not all(isinstance(payload.get(k), list) for k in ('support', 'counterexamples'))
                or any(type(payload.get(k)) is not int or payload[k] < 0 for k in ('sample_n', 'unavailable'))):
            raise ValueError('incomplete hypothesis material')
        cases = payload['support'] + payload['counterexamples']
        if not cases or len(_fixtures(cases)) != payload['sample_n']:
            raise ValueError('invalid proposal sample')
        _check_game_days(cases, time)
    elif action == 'verify':
        if actor.strip().casefold() == previous[0]['actor'].strip().casefold():
            raise ValueError('a separate reviewer must record verification')
        _check_validation(previous[0]['payload'], payload, instant(previous[0]['recorded_at']))
        _check_game_days(payload['cases'], time)
    elif action == 'approve':
        if (actor.strip().casefold() in {r['actor'].strip().casefold() for r in previous}
                or not _text(payload.get('reason'))):
            raise ValueError('a separate approving human and reason are required')
        if payload.get('verification_hash') != batch.digest(last['payload']):
            raise ValueError('approval must name the exact verified evidence')


def _events(db, hypothesis=None):
    query = 'SELECT * FROM review_events'
    if hypothesis is not None:
        query += ' WHERE hypothesis=?'
    rows = db.execute(query + ' ORDER BY sequence', (hypothesis,) if hypothesis is not None else ())
    return [dict(row, payload=json.loads(row['payload'])) for row in rows]


def read_status(path, hypothesis=None):
    """Replay one consistent read-only snapshot. Never cache approval or create a missing journal."""
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError('review journal unavailable')
    with closing(sqlite3.connect(path.absolute().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        events = _events(db, hypothesis)
    return _replay(events)


def _replay(events):
    history = {}
    for row in events:
        key = row['hypothesis']
        previous = history.setdefault(key, [])
        _check_transition(previous, row['action'], key, row['actor'], row['payload'], instant(row['recorded_at']))
        previous.append(row)
    return dict(active=[r[-1] for r in history.values() if r[-1]['action'] == 'approve'], events=events)


class Journal:
    """Append-only research decisions. Approval requires a separate named human operator."""

    def __init__(self, path):
        self.path = Path(path)
        if self.path.is_symlink():
            raise ValueError('review journal cannot be a symlink')
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS review_events (
                sequence INTEGER PRIMARY KEY, hypothesis TEXT NOT NULL, action TEXT NOT NULL,
                actor TEXT NOT NULL, recorded_at TEXT NOT NULL, payload TEXT NOT NULL)''')

    def events(self, hypothesis=None):
        return read_status(self.path, hypothesis)['events']

    def append(self, action, hypothesis, actor, payload, *, human=False, now=None):
        return self._append(self.path, action, hypothesis, actor, payload, human=human, now=now)

    @staticmethod
    def propose_existing(path, hypothesis, actor, payload):
        """Product bridge: no bootstrap, privileged transitions or caller-supplied clock."""
        path = Path(path)
        if not path.is_absolute():
            raise ValueError('absolute review journal path required')
        return Journal._append(path, 'propose', hypothesis, actor, payload, human=False, now=None, deduplicate=True)

    @staticmethod
    def _append(path, action, hypothesis, actor, payload, *, human, now, deduplicate=False):
        if path.is_symlink() or not path.is_file():
            raise ValueError('review journal unavailable')
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError('actor required')
        actor = actor.strip()
        time = now or datetime.now(timezone.utc)
        if time.utcoffset() is None:
            raise ValueError('timezone required for review record')
        with closing(sqlite3.connect(path.absolute().as_uri() + '?mode=rw', uri=True)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('BEGIN IMMEDIATE')
            events = _events(db, None if deduplicate else hypothesis)
            # Product proposals must not be accepted into a damaged journal.
            _replay(events)
            previous = [row for row in events if row['hypothesis'] == hypothesis]
            if deduplicate and previous:
                if batch.digest(previous[0]['payload']) != batch.digest(payload):
                    raise ValueError('hypothesis ID does not match frozen proposal')
                return False
            daily_verification = (action == 'verify' and actor == 'daily-archive-verifier' and previous
                                  and previous[0]['payload'].get('key') == 'daily_calibration_v1')
            if action != 'propose' and human is not True and not daily_verification:
                raise ValueError('a named human operator is required')
            _check_transition(previous, action, hypothesis, actor, payload, time)
            if action == 'verify':
                require_evidence(previous[0]['payload'], payload, time)
            elif action == 'approve':
                require_evidence(previous[0]['payload'], previous[-1]['payload'], instant(previous[-1]['recorded_at']))
            db.execute('INSERT INTO review_events VALUES(NULL,?,?,?,?,?)',
                       (hypothesis, action, actor, time.isoformat(), json.dumps(payload, ensure_ascii=False, allow_nan=False)))
            return True

    def active(self):
        return read_status(self.path)['active']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    drafts = commands.add_parser('draft')
    drafts.add_argument('batch', type=Path)
    drafts.add_argument('--market', choices=('total', 'spread'), required=True)
    for action in ('propose', 'verify', 'approve', 'withdraw'):
        command = commands.add_parser(action)
        command.add_argument('journal', type=Path)
        command.add_argument('hypothesis')
        command.add_argument('--actor', required=True)
        command.add_argument('--payload', type=Path, required=True)
        command.add_argument('--human', action='store_true')
    status = commands.add_parser('status')
    status.add_argument('journal', type=Path)
    args = parser.parse_args()
    if args.command == 'draft':
        report = research.run(list(research.archive_rows(args.batch, {})), args.market)
        output = draft(report, diagnostics.inspect(args.batch)['rows'])
    else:
        if args.command != 'status':
            Journal(args.journal).append(args.command, args.hypothesis, args.actor,
                                         json.loads(args.payload.read_text()), human=args.human)
        output = read_status(args.journal)
    print(json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
