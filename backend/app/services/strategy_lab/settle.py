"""P0-07 isolated post-game settlement. Predictions are read-only; scores are separate inputs.

Never scores an unfinished game, never rewrites a locked prediction, never touches a
manual wager or the legacy pilot ledger. A repeated settlement adds no sample; a score
correction appends a revision and keeps the earlier result.
"""
from contextlib import closing
import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import gettempdir

from .report import verdict

STATUSES = ('final', 'in_progress', 'postponed', 'cancelled', 'unknown')
VOID = {'postponed': 'postponed', 'cancelled': 'cancelled'}
MARKETS = ('spread', 'total')


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(',', ':'))


def digest(value):
    return sha256(canonical(value).encode('utf-8')).hexdigest()


def _instant(raw):
    if not isinstance(raw, str) or not raw:
        raise ValueError('offset-aware timestamp required')
    parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('offset-aware timestamp required')
    return parsed.astimezone(timezone.utc)


def final_scores(scoreboard):
    """Validate a local final-score map before any row is scored."""
    if not isinstance(scoreboard, dict):
        raise ValueError('expected a game_id keyed score map')
    scores = {}
    for game_id, entry in scoreboard.items():
        if type(game_id) is not int or game_id <= 0:
            raise ValueError('invalid game_id in score map')
        if not isinstance(entry, dict):
            raise ValueError(f'invalid score entry for game {game_id}')
        status = entry.get('status')
        if status not in STATUSES:
            raise ValueError(f'invalid score status for game {game_id}')
        revision = entry.get('revision', 1)
        if type(revision) is not int or revision < 1:
            raise ValueError(f'invalid score revision for game {game_id}')
        score = entry.get('score')
        if status == 'final':
            if (not isinstance(score, (list, tuple)) or len(score) != 2
                    or any(type(v) is not int or v <= 0 for v in score) or score[0] == score[1]):
                raise ValueError(f'final game {game_id} requires two distinct positive integer scores')
            score = list(score)
        elif score is not None:
            raise ValueError(f'unfinished game {game_id} must not carry a score')
        scores[game_id] = dict(game_id=game_id, status=status, score=score, revision=revision,
                               observed_at=entry.get('observed_at'), note=entry.get('note'))
    return scores


def _card(row):
    data = row.get('data')
    if not isinstance(data, dict):
        raise ValueError('locked slot without captured data')
    prediction = data.get('prediction')
    if not isinstance(prediction, dict):
        raise ValueError('locked slot without a prediction')
    return prediction


def _estimate(card):
    value = card.get('estimate')
    return value if type(value) in (int, float) else None


def _actual(market, home, away, score):
    return (score[0] - score[1]) if market == 'spread' else (score[0] + score[1])


def _rows(history, scores, at):
    versions = {v['rev']: v for v in history.get('versions', ())}
    rows = []
    for slot in history.get('slots', ()):
        if slot.get('state') != 'locked' or not slot.get('data'):
            continue
        version = versions.get(slot['rev'])
        if version is None:
            raise ValueError(f"slot revision {slot['rev']} has no version")
        if version.get('active') == 0:
            # A superseded schedule revision is kept for audit only; day.report counts its slots
            # as extra, so settlement must not turn them into scored samples.
            continue
        game = version['game']
        game_id, home, away = game['game_id'], game['home'], game['away']
        entry = scores.get(game_id, {'status': 'unknown', 'score': None, 'revision': 0,
                                     'observed_at': None, 'note': None})
        observed = _instant(entry['observed_at']) if entry['observed_at'] else None
        tip = _instant(game['start_utc']) if game.get('start_utc') else None
        locked = _instant(slot['recorded'])
        if locked > at or (tip and locked >= tip):
            raise ValueError('invalid lock time for settlement')
        if observed and observed > at:
            raise ValueError('score observation is after settlement time')
        if entry['status'] == 'final' and (observed is None or tip is None or observed <= tip):
            raise ValueError('final score must be observed after tipoff')
        prediction = _card(slot)
        for market in MARKETS:
            card = prediction.get(market) or {}
            status = card.get('status')
            side, point = card.get('side'), card.get('point')
            row = dict(game_id=game_id, rev=slot['rev'], offset=slot['offset'], market=market,
                       locked_at=slot.get('recorded'), tip=game.get('start_utc'),
                       status=status, side=side, point=point, estimate=_estimate(card),
                       line=_line(prediction, market),
                       prediction_sha256=digest(card), score=entry['score'],
                       score_status=entry['status'], score_revision=entry['revision'],
                       score_observed_at=entry['observed_at'], score_note=entry['note'],
                       result=None, reason=None, estimate_error=None, line_error=None)
            if entry['status'] in VOID:
                row.update(status_effective='void', reason=VOID[entry['status']])
            elif entry['status'] != 'final':
                row.update(status_effective='pending',
                           reason='not_finished' if entry['status'] == 'in_progress' else 'no_final')
            else:
                actual = _actual(market, home, away, entry['score'])
                if row['estimate'] is not None:
                    row['estimate_error'] = abs(row['estimate'] - actual)
                if row['line'] is not None:
                    row['line_error'] = abs(row['line'] - actual)
                if status == 'lean':
                    row.update(status_effective='settled', result=verdict(market, home, away, side, point, entry['score']))
                else:
                    row.update(status_effective='no_decision', reason='prediction_not_directional')
            rows.append(row)
    return rows


def _line(prediction, market):
    """Consensus line the card was locked against; the card's own point is the fallback."""
    value = prediction.get('consensus_home_point' if market == 'spread' else 'consensus_total')
    if type(value) in (int, float):
        return -value if market == 'spread' else value
    return None


def summary(rows):
    counts = {name: sum(r['status_effective'] == name for r in rows)
              for name in ('settled', 'pending', 'void', 'no_decision')}
    decided = [r for r in rows if r['status_effective'] == 'settled']
    wins = sum(r['result'] == 'win' for r in decided)
    losses = sum(r['result'] == 'loss' for r in decided)
    pushes = sum(r['result'] == 'push' for r in decided)
    errors = [r['estimate_error'] for r in rows if r.get('estimate_error') is not None]
    lines = [r['line_error'] for r in rows if r.get('line_error') is not None]
    return dict(rows=len(rows), **counts, wins=wins, losses=losses, pushes=pushes,
                samples=len(decided) - pushes if decided else 0,
                hit_rate=round(wins / (wins + losses), 4) if wins + losses else None,
                estimate_n=len(errors), mae_estimate=round(sum(errors) / len(errors), 4) if errors else None,
                line_n=len(lines), mae_line=round(sum(lines) / len(lines), 4) if lines else None)


def evaluate(history, scoreboard, at):
    """Pure settlement view: one row per locked slot and market, in read order."""
    at_utc = _instant(at)
    scores = final_scores(scoreboard)
    rows = _rows(history, scores, at_utc)
    rows.sort(key=lambda r: (r['game_id'], r['rev'], -r['offset'], r['market']))
    return dict(kind='isolated_settlement_not_live_results', generated_at=at,
                scoreboard={k: v for k, v in sorted(scores.items())}, rows=rows, summary=summary(rows))


class Settler:
    """Persist settlements beside a lab database. Only a scratch path below the temp root is accepted."""

    def __init__(self, directory: Path, clock):
        directory = directory.resolve()
        root = Path(gettempdir()).resolve()
        if not directory.is_relative_to(root) or directory == root:
            raise ValueError('isolated temporary directory required')
        directory.mkdir(parents=True, exist_ok=True)
        self.db = directory / 'strategy-lab-settlement.sqlite3'
        if self.db.is_symlink():
            raise ValueError('unexpected settlement symlink')
        self.clock = clock
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript('''CREATE TABLE IF NOT EXISTS settlements(
                    game_id INTEGER NOT NULL, market TEXT NOT NULL, rev INTEGER NOT NULL, offset INTEGER NOT NULL,
                    revision INTEGER NOT NULL, active INTEGER NOT NULL, status TEXT NOT NULL, result TEXT,
                    reason TEXT, score TEXT, score_revision INTEGER NOT NULL, prediction_sha256 TEXT NOT NULL,
                    observed_at TEXT, recorded TEXT NOT NULL,
                    PRIMARY KEY(game_id,market,rev,offset,revision));''')

    def _now(self, db):
        now = self.clock()
        if not isinstance(now, datetime) or now.utcoffset() is None:
            raise ValueError('aware clock required')
        return now.astimezone(timezone.utc).isoformat(timespec='microseconds')

    def apply(self, history, scoreboard):
        """Idempotent: identical inputs write nothing; a changed score appends a revision."""
        at = self.clock()
        view = evaluate(history, scoreboard, at.isoformat())
        written = 0
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            recorded = self._now(db)
            for row in view['rows']:
                key = (row['game_id'], row['market'], row['rev'], row['offset'])
                current = db.execute('SELECT revision,status,result,reason,score,score_revision,prediction_sha256 '
                                     'FROM settlements WHERE game_id=? AND market=? AND rev=? AND offset=? AND active=1',
                                     key).fetchone()
                fresh = (row['status_effective'], row['result'], row['reason'],
                         canonical(row['score']), row['score_revision'], row['prediction_sha256'])
                if current:
                    if current[6] != row['prediction_sha256']:
                        raise ValueError('locked prediction changed after capture')
                    if (current[1], current[2], current[3], current[4], current[5], current[6]) == fresh:
                        continue
                    if row['score_revision'] <= current[5]:
                        raise ValueError('settlement update must advance the score revision')
                    db.execute('UPDATE settlements SET active=0 WHERE game_id=? AND market=? AND rev=? AND offset=?',
                               key)
                    revision = current[0] + 1
                else:
                    revision = 1
                db.execute('INSERT INTO settlements VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           key + (revision, 1, row['status_effective'], row['result'], row['reason'],
                                  canonical(row['score']), row['score_revision'], row['prediction_sha256'],
                                  row['score_observed_at'], recorded))
                written += 1
        return dict(view, written=written, samples=view['summary']['samples'])

    def read(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.row_factory = sqlite3.Row
            rows = [dict(r) for r in db.execute('SELECT * FROM settlements ORDER BY game_id,rev,offset DESC,market,revision')]
        for row in rows:
            row['score'] = json.loads(row['score'])
        active = [r for r in rows if r['active']]
        return dict(kind='isolated_settlement_not_live_results', rows=rows, active=active,
                    corrections=sum(len([r for r in rows if (r['game_id'], r['market'], r['rev'], r['offset']) ==
                                          (a['game_id'], a['market'], a['rev'], a['offset'])]) > 1 for a in active),
                    summary=summary([dict(r, status_effective=r['status']) for r in active]))
