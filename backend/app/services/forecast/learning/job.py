"""Independent postgame poll. Never holds an archive lock across a provider request."""
import asyncio
from datetime import UTC, datetime, timedelta
import logging
from sqlalchemy import select

from app.models.learning import LearningDay, LearningCase
from app.models.forecast import GameRevision
from app.models.forecast_daily_progress import DailyProgress
from app.services.forecast import archive, daily_progress, protocol
from app.services.odds.schedule import load_schedule
from app.services.wagers import transaction
from . import cases, reflection, sources

log = logging.getLogger(__name__)


def _enrich(day, work, cache):
    for gid, digest, facts in work:
        info = sources.extra(facts, cache)
        with transaction() as session:
            archive._lock_archive(session)
            case = session.get(LearningCase, gid)
            if case and case.digest == digest and case.day == day:
                case.extra = {**case.extra, **info, 'checked':datetime.now(UTC).isoformat(), 'attempts':case.extra.get('attempts',0)+1}
                report = session.get(LearningDay, day, with_for_update=True)
                members = set(report.report['members'])
                group = [c for c in session.scalars(select(LearningCase).filter_by(day=day))
                         if str(c.game_id) in members]
                cases.update_report(report, group, datetime.now(UTC))


def tick(settings):
    from . import experiments
    if not settings.forecast_learning:
        return
    now = datetime.now(UTC)
    today = now.astimezone(protocol.ET).date()
    with transaction() as session:
        days = cases.registered(session)
        progress = session.get(DailyProgress,1)
        if progress and progress.active_day and progress.active_day <= today:
            days.add(progress.active_day)
        reports = {x.day:x.report for x in session.scalars(select(LearningDay))}
        due = {d for d in days if d < today and (not reports.get(d,{}).get('complete') or
                                                d >= today-timedelta(days=2))}
        tips = session.scalars(select(GameRevision.commence_time).where(GameRevision.game_date == today))
        if today in days and any(t and t + timedelta(hours=2) <= now for t in tips):
            due.add(today)
    snapshot = load_schedule()
    missing_calendar = not snapshot or str(today) not in snapshot.get('dates',[])
    if (due or missing_calendar) and settings.forecast_learning_fetch:
        try:
            snapshot = sources.fetch(sorted(due)[:10], today)
        except Exception as exc:
            log.warning('learning.schedule %s', type(exc).__name__)
    view = daily_progress._schedule_view(snapshot)
    try:
        if snapshot:
            relevant = {str(d) for d in days}
            snapshot = dict(snapshot, games=[r for r in snapshot['games'] if r.get('date') in relevant],
                            postponements=[r for r in snapshot.get('postponements',[]) if r.get('date') in relevant])
        canceled = sources.import_snapshot(snapshot)
    except Exception as exc:
        log.warning('learning.scores %s', type(exc).__name__)
        canceled = {}
    now = datetime.now(UTC)
    cache = {}
    for day in sorted(days | set(reports),reverse=True):
        if day > today:
            continue
        try:
            with transaction() as session:
                archive._lock_archive(session)
                progress = session.get(DailyProgress, 1)
                detail = (progress.detail or {}) if progress else {}
                closed = detail.get('last_closed') or {}
                known_ids, minimum, known_at = (), 0, None
                if progress and progress.active_day == day:
                    if detail.get('fixture_day') == str(day):
                        known_ids = detail.get('fixture_ids', ())
                        minimum = detail.get('fixture_minimum')
                        known_at = detail.get('fixture_observed_at')
                    else:
                        minimum = (detail.get('state') or {}).get('total_games')
                elif closed.get('day') == str(day):
                    known_ids = detail.get('last_closed_fixture_ids', ())
                    minimum, known_at = closed.get('games'), closed.get('evidence_at')
                group = cases.refresh(session, day, now, canceled.get(day, {}), view=view,
                                      known_ids=known_ids, minimum=minimum or 0, known_at=known_at)
                work = [(x.game_id,x.digest,x.facts) for x in group if x.facts['status']=='final' and (not x.extra or (
                        x.extra.get('attempts',0)<3 and not {'home','away','stats'}<=x.extra.keys()
                        and now-archive._utc(x.extra['checked']) >= timedelta(hours=6)))]
            if settings.forecast_learning_stats:
                _enrich(day, work, cache)
            reflection.reflect(day, settings)
        except Exception as exc:
            log.warning('learning.day %s %s', day, type(exc).__name__)
    with transaction() as session:
        archive._lock_archive(session)
        experiments.advance(session, datetime.now(UTC))


class LearningJob:
    def __init__(self, settings):
        self.settings = settings
        self.stop = asyncio.Event()
        self.task = None

    def start(self):
        if self.settings.forecast_learning and not self.task:
            self.task = asyncio.create_task(self.run(), name='postgame-learning')

    async def run(self):
        while not self.stop.is_set():
            try:
                await asyncio.to_thread(tick, self.settings)
            except Exception as exc:
                log.warning('learning.tick %s', type(exc).__name__)
            try:
                await asyncio.wait_for(self.stop.wait(), self.settings.forecast_learning_interval_seconds)
            except TimeoutError:
                pass

    async def close(self):
        self.stop.set()
        if self.task:
            await self.task
