"""本季常规赛终场的 CBS 统计。默认仅盘点，--apply 才联网，不启动模型。"""
import argparse
import asyncio
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
import json
import logging
import re
import sqlite3
from threading import Event

from app.integrations import previous_box as box
from app.integrations.nba_report import CODES, ET
from app.services.odds import schedule, season
from app.services.strategy_lab import sampling

log = logging.getLogger(__name__)
SIDES = ('away', 'home')
RETRY = timedelta(hours=6)
SPACING = 2
DAILY_HOUR = 9
DAILY_DAYS = 7


def _now():
    return datetime.now(UTC)


@dataclass(frozen=True, order=True)
class Final:
    day: date
    away: str
    home: str
    game_id: int
    away_score: int
    home_score: int
    overtime: bool

    def fixture(self, side):
        return dict(day=self.day, away=self.away, home=self.home, venue=side)

    @property
    def key(self):
        return f'{self.day}_{CODES[self.away]}_{CODES[self.home]}'


def _final(row, year, through):
    if not isinstance(row, dict) or row.get('postseason') or row.get('postponed'):
        return None
    try:
        day = date.fromisoformat(row['date'])
        game = Final(day, row['away'], row['home'], row['id'], row['away_score'], row['home_score'],
                     '/' in row['status'])
        if (not re.fullmatch(r'Final(?:/\d*OT)?', row['status'], re.I)
                or not date(year, 8, 1) <= day <= through
                or game.away not in CODES or game.home not in CODES or game.away == game.home
                or not all(type(n) is int and n > 0 for n in (game.game_id, game.home_score, game.away_score))
                or game.away_score == game.home_score):
            return None
        return game
    except (KeyError, TypeError, ValueError):
        return None


def _finals(snapshot, now):
    year = season.season_start_year(now.astimezone(ET).date())
    try:
        start = datetime.fromisoformat(snapshot['fetched_at'])
        end = datetime.fromisoformat(snapshot.get('capture_completed_at', snapshot['fetched_at']))
        through = start.astimezone(ET).date()
        if (not start <= end <= now or snapshot['provider'] != 'BALLDONTLIE'
                or snapshot['season'] != year or snapshot['season_type'] != 'regular'
                or not isinstance(snapshot['games'], list)):
            return None
    except (TypeError, KeyError, AttributeError, ValueError, OverflowError):
        return None
    # 相同记录只留一次。对阵、比分或同队同日身份冲突时整组排除。
    games = {g for row in snapshot['games'] if (g := _final(row, year, through))}
    ids = Counter(g.game_id for g in games)
    dates = Counter((g.day, team) for g in games for team in (g.home, g.away))
    return sorted((g for g in games if ids[g.game_id] == dates[g.day, g.home] == dates[g.day, g.away] == 1),
                  reverse=True)


def _coverage(game, side, record):
    """仅计算可核实的覆盖。部分统计可供聊天取样，但仍保留补采缺口。"""
    if not record:
        return 'missing'
    players = [p for p in record['players'] if p.get('stats')]
    if not players:
        return 'minutes_only'
    total = sum(p['stats']['pts'] for p in players)
    score = game.home_score if side == 'home' else game.away_score
    if 'overtime_score' in record and record['overtime_score'] != [game.home_score, game.away_score]:
        return 'inconsistent'
    if (total > score or not (game.overtime or record.get('overtime_score')) and (any(p['minutes'] > 48 for p in players)
            or sum(p['minutes'] for p in players) == 240 and total != score)):
        return 'inconsistent'
    if total == score and len(players) == len(record['players']) and len(players) >= 5:
        return 'score_matched'
    return 'partial'


def _plan(games, now, report, targets=None):
    counts = Counter()
    pending = []
    for game in games:
        missing = {}
        needed = False
        for side in SIDES:
            record = box.historical(game.fixture(side), now)
            state = _coverage(game, side, record)
            targeted = targets is None or (game, getattr(game, side)) in targets
            if targeted:
                counts[state] += 1
            if state != 'score_matched':
                missing[side] = (state, record)
                needed |= targeted
        # 因目标队缺口下载时可同页解析双方，不为无关对手单独发请求。
        if needed:
            pending.append((game, missing))
    report.update(finals=len(games), minutes_only=counts['minutes_only'], partial=counts['partial'],
                  missing_sides=sum(counts.values())-counts['score_matched'], pending_games=len(pending),
                  preview=[g.key for g, _ in pending[:5]])
    return pending


def _adds_overtime(game, old, new):
    return (old and not old.get('overtime_score') and new.get('overtime_score') == [game.home_score, game.away_score]
            and new.get('players') == old['players'])


def _save(game, side, result, previous):
    fixture = game.fixture(side)
    if not box._valid(fixture, result, _now()):
        return result.get('status', 'invalid') if result.get('status') != 'matched' else 'invalid'
    state = _coverage(game, side, result)
    if state not in ('score_matched', 'partial'):
        return state
    old_state, old = previous
    if old_state == 'partial' and state == 'partial' and not _adds_overtime(game, old, result):
        old_ids = {p.get('player_id') for p in old['players'] if p.get('stats')}
        if not old_ids < {p.get('player_id') for p in result['players'] if p.get('stats')}:
            return 'unchanged'
    box.remember(fixture, result)
    saved = box.historical(fixture, _now())
    return state if saved == box._clean_record(result) else 'save_failed'


def _save_pair(game, missing, results):
    # 只补缺少的一侧时也要核对对方已保存的身份，避免跨队串人。
    ids = []
    updates = dict(missing)
    for side in SIDES:
        current = results[side] if side in missing else box.historical(game.fixture(side), _now())
        if side not in missing and _adds_overtime(game, current, results[side]):
            updates[side] = ('score_matched', current)
        ids.append({p['player_id'] for p in (current or {}).get('players', []) if 'player_id' in p})
    if ids[0] & ids[1]:
        return {side: 'player_conflict' for side in missing}
    return {side: _save(game, side, results[side], old) for side, old in updates.items()}


def _collect(pending, report, progress, limit, stop):
    # 未尝试过的比赛排在重试前，防止固定几个坏页占满下一批名额。
    pending.sort(key=lambda item: progress.get(item[0].key, 0))
    for game, missing in pending:
        if stop.is_set() or report['requests'] >= limit:
            break
        if progress.get(game.key, 0) > _now().timestamp():
            continue
        delay = progress.get('next', 0) - _now().timestamp()
        if delay > SPACING:
            report['status'] = 'cooldown'
            break
        if delay > 0 and stop.wait(delay):
            break
        report['requests'] += 1
        results = box.fetch_pair(game.day, game.away, game.home)
        progress['next'] = _now().timestamp() + SPACING
        outcomes = _save_pair(game, missing, results)
        report['outcomes'][game.key] = outcomes
        report['saved_sides'] += sum(s in ('score_matched', 'partial') for s in outcomes.values())
        if all(s == 'score_matched' for s in outcomes.values()):
            progress.pop(game.key, None)
            continue
        progress[game.key] = (_now() + RETRY).timestamp()
        halt = next((s for s in outcomes.values() if s in ('http_403', 'http_429')), None)
        if halt:
            report['status'] = halt
            progress['next'] = progress[game.key]
            break
    if stop.is_set():
        report['status'] = 'stopped'


def _slate_games(day, last, games, now):
    """按已保存赛程选仍未开赛球队，不依赖盘口是否覆盖该场。"""
    saved = schedule.load_schedule()
    if not saved or sampling.completion_bound(saved) > now:
        raise ValueError('missing or future schedule')
    slate = sampling.plan(day.isoformat(), saved, None)
    if (slate['coverage']['status'] != 'covered_local_schedule' or day < now.astimezone(ET).date()
            or season.season_start_year(day) != season.season_start_year(now.astimezone(ET).date())):
        raise ValueError('unverified schedule')
    teams = {}
    for event in slate['games']:
        tip = sampling.instant(event['start_utc'])
        if not tip or tip <= now:
            continue
        for side in SIDES:
            team = event[side]
            if team not in CODES or team in teams:
                raise ValueError('ambiguous team')
            teams[team] = [g for g in games if g.day < day and team in (g.home, g.away)][:last]
    # 较新赛程可能已经有昨晚的终场，而整季快照还没有。不能拿第 11 场替代。
    for row in saved['games']:
        if row['date'] >= str(day) or not str(row.get('status', '')).lower().startswith('final'):
            continue
        for team in (row['home'], row['away']):
            if team not in teams:
                continue
            history = teams[team]
            if len(history) == last and row['date'] < str(history[-1].day):
                continue
            if not any(g.game_id == row['id'] and str(g.day) == row['date']
                       and (g.away, g.home) == (row['away'], row['home'])
                       and g.home_score == row.get('home_score', g.home_score)
                       and g.away_score == row.get('away_score', g.away_score) for g in history):
                raise ValueError('season and schedule disagree')
    # 两队窗口重合时只请求一次。优先近五场，再补此前五场。
    recent = {g for rows in teams.values() for g in rows[:5]}
    all_games = {g for rows in teams.values() for g in rows}
    return sorted(recent, reverse=True) + sorted(all_games-recent, reverse=True), teams


def _team_coverage(teams, pending):
    missing = {(game, getattr(game, side)) for game, gaps in pending for side in gaps}
    result = {}
    for team, rows in sorted(teams.items()):
        result[CODES[team]] = dict(
            finals=len(rows),
            last5=sum((game, team) not in missing for game in rows[:5]),
            previous5=sum((game, team) not in missing for game in rows[5:]),
            missing=[game.key for game in rows if (game, team) in missing])
    return result


def _batch(report, progress, limit, stop, daily, slate, last):
    now = _now()
    local = now.astimezone(ET)
    today = local.date().toordinal()
    if daily:
        if local.hour < DAILY_HOUR or progress.get('daily', 0) >= today:
            return dict(report, status='not_due')
        if progress.get('budget_day') != today:
            progress.update(budget_day=today, used=0)
        limit -= int(progress['used'])
        if limit <= 0:
            return dict(report, status='not_due')
        if progress.get('next', 0) > now.timestamp() + SPACING:
            return dict(report, status='cooldown')
        report['refresh'] = season.refresh_season()
        now = _now()
    snapshot = season.load_season()
    games = _finals(snapshot, now)
    if games is None:
        return dict(report, status='invalid_season')
    report.update(season=snapshot['season'], fetched_at=snapshot['fetched_at'])
    if daily:
        if datetime.fromisoformat(snapshot['fetched_at']).astimezone(ET).date() != local.date():
            return dict(report, status='stale_season')
        games = [game for game in games if game.day >= local.date()-timedelta(days=DAILY_DAYS)]
    targets = None
    if slate is not None:
        try:
            games, teams = _slate_games(slate, last, games, now)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return dict(report, status='invalid_schedule')
        report.update(slate=str(slate), last=last)
        targets = {(game, team) for team, rows in teams.items() for game in rows}
        report['target_sides'] = len(targets)
    pending = _plan(games, now, report, targets)
    if progress is not None:
        _collect(pending, report, progress, limit, stop)
        if report['requests']:
            pending = _plan(games, _now(), report, targets)
        if daily:
            progress['used'] += report['requests']
            if report['status'] == 'ok':
                progress['daily'] = today
    if slate is not None:
        report['teams'] = _team_coverage(teams, pending)
    return report


def run(*, apply=False, limit=10, daily=False, stop=None, slate=None, last=10):
    if type(limit) is not int or not 1 <= limit <= 50 or daily and not apply:
        raise ValueError('每批限 1 至 50 场，每日模式必须显式执行')
    if (slate is not None and (daily or type(slate) is not date)
            or type(last) is not int or last not in (5, 10) or slate is None and last != 10):
        raise ValueError('指定赛程仅适用于手动盘点或补采，范围为最近 5 或 10 场')
    stop = stop or Event()
    report = dict(status='ok', requests=0, saved_sides=0, outcomes={})
    if not apply:
        return _batch(report, None, limit, stop, False, slate, last)
    if stop.is_set():
        return dict(report, status='stopped')
    # 采集调度库独占写锁，和业务库、聊天历史库分离。进程中断后依靠已写的逐场记录恢复。
    box.CACHE_ROOT.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(box.CACHE_ROOT / 'collection.sqlite3', timeout=0)) as db, db:
        try:
            db.execute('BEGIN IMMEDIATE')
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                return dict(report, status='busy')
            raise
        db.execute('CREATE TABLE IF NOT EXISTS progress (key TEXT PRIMARY KEY, value REAL NOT NULL)')
        progress = dict(db.execute('SELECT key, value FROM progress'))
        result = _batch(report, progress, limit, stop, daily, slate, last)
        db.execute('DELETE FROM progress')
        db.executemany('INSERT INTO progress VALUES (?, ?)', progress.items())
        return result


class PlayerDailyJob:
    def __init__(self, settings):
        self.enabled = settings.player_daily_auto
        self.stop = Event()
        self.closed = asyncio.Event()
        self.task = None

    def start(self):
        if self.enabled and self.task is None and not self.stop.is_set():
            self.task = asyncio.create_task(self._loop(), name='player-daily')

    async def _loop(self):
        while not self.stop.is_set():
            try:
                result = await asyncio.to_thread(run, apply=True, daily=True, limit=20, stop=self.stop)
                if result['status'] != 'not_due':
                    log.info('球员终场采集 %s', result)
            except Exception as exc:
                log.warning('球员终场采集失败 %s', type(exc).__name__)
            try:
                await asyncio.wait_for(self.closed.wait(), timeout=1800)
            except TimeoutError:
                continue

    async def close(self):
        self.stop.set()
        self.closed.set()
        if self.task:
            await self.task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='按本机赛季快照联网补采')
    parser.add_argument('--limit', type=int, default=10, help='单批 1 至 50 场，默认 10')
    parser.add_argument('--slate', type=date.fromisoformat, help='只看指定美东比赛日尚未开赛球队的赛前终场')
    parser.add_argument('--last', type=int, choices=(5, 10), help='配合 --slate 使用，默认每队近十场')
    args = parser.parse_args()
    if not 1 <= args.limit <= 50:
        parser.error('每批限 1 至 50 场')
    if args.last and not args.slate:
        parser.error('--last 需要指定 --slate')
    result = run(apply=args.apply, limit=args.limit, slate=args.slate, last=args.last or 10)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['status'] == 'ok' else 1


if __name__ == '__main__':
    raise SystemExit(main())
