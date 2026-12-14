"""P0-06 isolated clock-driven sampler. No network adapter, daemon, or production ledger."""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from tempfile import gettempdir

from .sampling import OFFSETS, instant, ET


def iso(t):
    if not isinstance(t,datetime) or t.tzinfo is None:
        raise ValueError('aware clock required')
    return t.astimezone(timezone.utc).isoformat(timespec='microseconds')


def dump(value):
    return json.dumps(value,sort_keys=True,allow_nan=False,ensure_ascii=False,separators=(',',':'))


class Sandbox:
    """Only a disposable lab directory below the system-configured scratch root is accepted."""
    def __init__(self, directory: Path, clock):
        directory=directory.resolve()
        if not directory.is_relative_to(Path(gettempdir()).resolve()) or directory==Path(gettempdir()).resolve():
            raise ValueError('isolated temporary directory required')
        directory.mkdir(parents=True,exist_ok=True)
        self.db=directory/'strategy-lab-simulation.sqlite3'; self.clock=clock
        if self.db.is_symlink(): raise ValueError('unexpected sandbox symlink')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript('''CREATE TABLE IF NOT EXISTS lab_clock(id INTEGER PRIMARY KEY CHECK(id=1), high TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS versions(rev INTEGER PRIMARY KEY, game_id INTEGER NOT NULL,
                    source TEXT NOT NULL, known TEXT NOT NULL, seen TEXT NOT NULL, game TEXT NOT NULL,
                    active INTEGER NOT NULL, UNIQUE(game_id,source));
                CREATE TABLE IF NOT EXISTS slots(rev INTEGER NOT NULL, offset INTEGER NOT NULL, target TEXT NOT NULL,
                    state TEXT NOT NULL, recorded TEXT, reason TEXT, data TEXT, PRIMARY KEY(rev,offset));
                CREATE TABLE IF NOT EXISTS observations(game_id INTEGER,source TEXT,known TEXT,game TEXT,
                    PRIMARY KEY(game_id,source));''')

    def _time(self,db):
        now=self.clock();text=iso(now); last=db.execute('SELECT high FROM lab_clock').fetchone()
        if last and text<last[0]: raise ValueError('clock went backwards')
        db.execute('INSERT OR REPLACE INTO lab_clock VALUES(1,?)',(text,))
        return now.astimezone(timezone.utc)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.row_factory=sqlite3.Row
            db.execute('BEGIN IMMEDIATE')
            yield db,self._time(db)

    def register(self, game, version, known_at):
        """Append schedule revisions; a date-only/withdrawn game remains listed without invented times."""
        game={k:game.get(k) for k in ('game_id','home','away','date_et','start_utc','schedule_status')}
        gid=game['game_id'];start=instant(game['start_utc']); known=iso(known_at)
        if type(gid) is not int or gid<=0 or not version or not game['home'] or not game['away'] or game['home']==game['away']:
            raise ValueError('invalid schedule identity')
        if game['start_utc'] and (not start or start.astimezone(ET).date().isoformat()!=game['date_et']):
            raise ValueError('invalid game time')
        if start:
            if game['schedule_status'] and instant(game['schedule_status']) != start:
                raise ValueError('conflicting schedule status')
            game['start_utc'] = game['schedule_status'] = iso(start)
        with self.transaction() as (db,now):
            if known>iso(now): raise ValueError('future schedule')
            old=db.execute('SELECT * FROM versions WHERE game_id=? AND active=1',(gid,)).fetchone()
            last=db.execute('SELECT MAX(known) FROM observations WHERE game_id=?',(gid,)).fetchone()[0]
            if last and known<last: raise ValueError('obsolete schedule')
            observed=db.execute('SELECT known,game FROM observations WHERE game_id=? AND source=?',(gid,version)).fetchone()
            if observed and tuple(observed)!=(known,dump(game)): raise ValueError('conflicting schedule version')
            db.execute('INSERT OR IGNORE INTO observations VALUES(?,?,?,?)',(gid,version,known,dump(game)))
            if old and old['source']==version:
                if old['game']!=dump(game) or old['known']!=known: raise ValueError('conflicting schedule version')
                return old['rev']
            if old and old['game']==dump(game):
                # Same tip and identity, not a reschedule: do not allocate duplicate slots.
                return old['rev']
            if old:
                if known==last: raise ValueError('conflicting schedule time')
                db.execute('UPDATE versions SET active=0 WHERE rev=?',(old['rev'],))
                db.execute("UPDATE slots SET state='missed',reason='window_elapsed',recorded=? WHERE rev=? AND state='pending' AND target<?",
                           (iso(now), old['rev'], iso(now)))
                db.execute("UPDATE slots SET state='superseded',reason='schedule_changed',recorded=? WHERE rev=? AND state='pending'",(iso(now),old['rev']))
            rev=db.execute('INSERT INTO versions(game_id,source,known,seen,game,active) VALUES(?,?,?,?,?,1)',
                (gid,version,known,iso(now),dump(game))).lastrowid
            for offset in OFFSETS if start else ():
                target=start-timedelta(minutes=offset); late=now>target
                if old and late:
                    continue
                db.execute('INSERT INTO slots VALUES(?,?,?,?,?,?,NULL)',(rev,offset,iso(target),'missed' if late else 'pending',
                    iso(now) if late else None,'schedule_registered_late' if late else None))
            return rev

    def tick(self, snapshot_reader, *, per_market=False):
        """Visit due game/offsets once. Sample at READ completion; recheck clock before recording."""
        with self.transaction() as (db,now):
            todo=db.execute("SELECT rev,offset FROM slots WHERE state='pending' AND target<=? ORDER BY target,rev",(iso(now+timedelta(minutes=5)),)).fetchall()
        for rev,offset in todo:
            with self.transaction() as (db,now):
                slot=db.execute("SELECT s.target,v.game FROM slots s JOIN versions v USING(rev) WHERE rev=? AND offset=? AND state='pending' AND active=1",(rev,offset)).fetchone()
                if not slot: continue
                target=instant(slot['target']);game=json.loads(slot['game']); data=None
                state,reason='missed','window_elapsed'
                if target-timedelta(minutes=5)<=now<=target:
                    try:
                        snapshots=snapshot_reader(dict(game),now)
                    except TimeoutError:
                        state,reason='missing','source_timeout'
                    except Exception as exc:
                        # Isolate the injected source only. Clock, storage and model errors must surface.
                        state,reason,data='missing','source_error',dump({'error_type':type(exc).__name__})
                    else:
                        observed=self._time(db)
                        if observed<=target:
                            from .capture import build_capture
                            result=build_capture(game,observed,snapshots,per_market=per_market)
                            if result['state']=='locked':
                                evidence=result['evidence']
                                odds_tip=instant(evidence['odds_start_utc'])
                                previous=db.execute('SELECT game FROM versions WHERE game_id=? AND rev<?',
                                                    (game['game_id'],rev)).fetchall()
                                if previous:
                                    change=instant(db.execute('SELECT known FROM versions WHERE rev=?',(rev,)).fetchone()[0])
                                    old_tips={instant(json.loads(v['game'])['start_utc']) for v in previous}
                                    sources=evidence['sources']
                                    updates = [instant(m['updated_at']) for book in evidence['quotes'].values()
                                               for m in book.values() if not m['reason']]
                                    # A board already locked by an older version describes that fixture,
                                    # even when its commence time is offset from the old schedule start.
                                    locked=db.execute('SELECT data FROM slots s JOIN versions v USING(rev) WHERE v.game_id=? AND s.rev<? AND s.state=\'locked\'',
                                                      (game['game_id'],rev)).fetchall()
                                    digest=evidence['sources']['odds']['sha256']
                                    reused=any(((json.loads(row['data']) or {}).get('evidence') or {}).get('sources',{}).get('odds',{}).get('sha256')==digest
                                               for row in locked if row['data'])
                                    if reused:
                                        result.update(state='missing', reason='board_reused_after_reschedule', prediction=None)
                                    elif (any(instant(sources[name]['available_by']) < change for name in ('odds','schedule'))
                                            or any(updated < change for updated in updates)
                                            or (odds_tip in old_tips and odds_tip != instant(game['start_utc']))):
                                        result.update(state='missing', reason='board_before_reschedule', prediction=None)
                            state,reason,data=result['state'],result['reason'],dump(result)
                end=self._time(db)
                if end>target: state,reason,data='missed','window_elapsed',None
                elif state=='locked' and end>=odds_tip:
                    state,reason,data='missed','odds_tip_reached',None
                db.execute('UPDATE slots SET state=?,reason=?,data=?,recorded=? WHERE rev=? AND offset=?',
                           (state,reason,data,iso(end),rev,offset))

    def history(self):
        return read_history(self.db.parent)


def read_history(directory: Path):
    path = (directory / 'strategy-lab-simulation.sqlite3').resolve()
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        versions = [dict(row, game=json.loads(row['game'])) for row in db.execute('SELECT * FROM versions ORDER BY rev')]
        slots = [dict(row, data=json.loads(row['data']) if row['data'] else None)
                 for row in db.execute('SELECT * FROM slots ORDER BY rev,offset DESC')]
    return dict(kind='isolated_simulation_not_prospective_results', versions=versions, slots=slots)
