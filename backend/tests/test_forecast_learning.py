"""Real frozen inputs and isolated persistence. No external calls."""
import _isolation  # noqa
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, AsyncMock

from sqlalchemy import select
from app.db.session import session_scope
from app.models.learning import LearningDay, LearningCase
from app.services.forecast import daily_history, daily_progress, autonomous, scoring, protocol, slots
from app.services.forecast.learning import cases, experiments, dashboard, reflection, sources, pregame, job
from app.services.strategy_lab import research
from app.services.match_analysis.forecast import fit
from forecast_day import observe, manifest, finals, VERSIONS, REGISTER, DAY, AT
from test_forecast_daily_auto import make_settings
from test_memory_store import temp_database

D = date.fromisoformat(DAY)
NOW = datetime.now(UTC)


def lock(session, count=1):
    plan = manifest(count)
    data, at = observe(60,count)
    data['season'] = dict(provider='BALLDONTLIE',season=2026,games=[],fetched_at=data['odds']['fetched_at'],
                          capture_completed_at=data['odds']['capture_completed_at'])
    for i,g in enumerate(plan['games']):
        data['season']['games'].extend(dict(id=100*i+j, date=f'2026-11-{j:02}', home=g['home'],away=g['away'],
                                            home_score=115,away_score=105,status='Final') for j in range(1,13))
    registered = slots.register(session,plan,at=REGISTER,versions=VERSIONS)
    for slot,g in zip([s for s in registered if s.engine=='program' and s.offset_minutes==60],plan['games']):
        cap = protocol.capture(g,60,at,data)
        slots.stage(session,slot.id,cap,at=at)
        autonomous.finish(session,slot.id,started_at=at,ended_at=at)
    return cap,data


class Learning(TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        for module in (job,scoring,reflection):
            self.enterContext(patch.object(module,'transaction',session_scope))
        self.settings = make_settings(forecast_learning=True)

    def run_day(self,snap):
        with patch.object(job,'load_schedule',return_value=snap):
            job.tick(self.settings)
        return daily_history.day(DAY)['games'][0]['review']

    def test_real_archive_repeated_task_correction_and_withdrawal(self):
        with session_scope() as s:
            lock(s)
        self.assertEqual(self.run_day(None)['status'],'pending')
        snap = finals(1)
        f = self.run_day(snap)
        self.assertTrue(f['overtime'])
        self.assertEqual(f['markets']['total']['actual'],216)
        self.assertEqual(f['markets']['total']['estimate'],220)
        self.assertIsNone(f['markets']['total']['verdict'])
        self.assertEqual(f['teams'][0]['error'],5)
        self.assertEqual(f,self.run_day(snap))
        self.assertEqual(dashboard.read()['total'],1)
        snap['games'][0]['home_score']=121
        snap['capture_completed_at']=(AT+timedelta(hours=6)).isoformat()
        self.assertEqual(self.run_day(snap)['markets']['total']['error'],-7)
        snap['games'][0]['status']='Q4'
        snap['capture_completed_at']=(AT+timedelta(hours=7)).isoformat()
        self.assertEqual(self.run_day(snap)['status'],'pending')

    def test_canceled_does_not_turn_into_pending(self):
        with session_scope() as s:
            lock(s)
        snap = finals(1)
        snap['games'][0]['status']='Canceled'
        self.assertEqual(self.run_day(snap)['status'],'canceled')
        self.assertEqual(self.run_day(None)['status'],'canceled')
        self.assertEqual(dashboard.read()['total'],0)

    def test_ai_failure_is_one_attempt(self):
        with session_scope() as s:
            lock(s)
        self.run_day(finals(1))
        options = make_settings(forecast_learning_ai=True,
                                forecast_learning_approval_ref='offline')
        request = AsyncMock(side_effect=TimeoutError())
        with patch.object(reflection.daily_invoke,'request_model',request), \
             patch.object(reflection.daily_invoke,'chat_settings',return_value=options):
            reflection.reflect(D,options)
            reflection.reflect(D,options)
        self.assertEqual(request.await_count,1)
        self.assertEqual(dashboard.read()['reports'][0]['ai'],'failed')

    def test_unpriced_reflection_requires_approval_and_counts_once_across_reports(self):
        with session_scope() as s:
            lock(s)
        self.run_day(finals(1))
        settings = make_settings(forecast_learning_ai=True, forecast_learning_approval_ref='',
                                 chat_price_input_per_million=0, chat_price_output_per_million=0)
        request = AsyncMock(return_value=SimpleNamespace(
            reply='检测偏差', usage=SimpleNamespace(input_tokens=100, output_tokens=21)))
        with (patch.object(reflection.daily_invoke, 'request_model', request),
              patch.object(reflection.daily_invoke, 'chat_settings', return_value=settings)):
            reflection.reflect(D, settings)
            request.assert_not_awaited()
            with session_scope() as s:
                self.assertFalse(s.get(LearningDay, D).ai)
                self.assertIn('授权', dashboard.summary(s, settings)['ai_block'])
            settings.forecast_learning_approval_ref = 'offline'
            reflection.reflect(D, settings)
            reflection.reflect(D, settings)
            earlier = D - timedelta(days=1)
            with session_scope() as s:
                self.assertIsNone(dashboard.summary(s, settings)['ai_block'])
                missing = make_settings(forecast_learning_ai=True, forecast_learning_approval_ref='ok', model_api_key='')
                self.assertIn('尚未配置', dashboard.summary(s, missing)['ai_block'])
                row = s.get(LearningDay, D)
                s.add(LearningDay(day=earlier, report=row.report, digest=row.digest, ai={}, updated_at=NOW))
            reflection.reflect(earlier, settings)
        self.assertEqual(request.await_count, 1)
        with session_scope() as s:
            ai = s.get(LearningDay, D).ai
            self.assertEqual((ai['state'], ai['text'], ai['cost_state'], ai['cost']),
                             ('done', '检测偏差', 'not_tracked', None))
            self.assertEqual(ai['usage'], {'input_tokens': 100, 'output_tokens': 21})

    def test_unregistered_pending_fixture_blocks_reflection_until_final(self):
        with session_scope() as s:
            lock(s)
        partial = finals(2)
        partial['games'][1]['status'] = 'Q4'
        self.run_day(partial)
        settings = make_settings(forecast_learning_ai=True,
                                 forecast_learning_approval_ref='offline')
        request = AsyncMock(return_value=SimpleNamespace(reply='两场结束', usage=None))
        with (patch.object(reflection.daily_invoke, 'request_model', request),
              patch.object(reflection.daily_invoke, 'chat_settings', return_value=settings)):
            reflection.reflect(D, settings)
            request.assert_not_called()
            with session_scope() as s:
                report = s.get(LearningDay, D).report
                self.assertEqual((report['games'], report['finals'], report['complete']), (2, 1, False))

            final = finals(2)
            final['capture_completed_at'] = (AT + timedelta(hours=6)).isoformat()
            self.run_day(final)
            reflection.reflect(D, settings)
            request.assert_awaited_once()
        with session_scope() as s:
            report = s.get(LearningDay, D)
            self.assertEqual((report.report['games'], report.report['missed'], report.report['complete']),
                             (2, 1, True))
            self.assertEqual(report.ai['state'], 'done')
            self.assertEqual(experiments.window(*experiments.ordered(s), D), [])

    def test_learning_waits_for_schedule_at_least_as_new_as_daily_progress(self):
        older = finals(1)
        pending = finals(1)
        observed = AT + timedelta(hours=6)
        pending['capture_completed_at'] = observed.isoformat()
        pending['games'][0]['status'] = 'Q4'
        with session_scope() as s:
            _, inputs = lock(s)
            daily_progress.reconcile(s, inputs['schedule'], AT)
            daily_progress.reconcile(s, pending, observed)
        self.run_day(older)
        with session_scope() as s:
            self.assertFalse(s.get(LearningDay, D).report['complete'])
        older['capture_completed_at'] = (observed + timedelta(minutes=1)).isoformat()
        self.run_day(older)
        with session_scope() as s:
            self.assertTrue(s.get(LearningDay, D).report['complete'])

    def test_registered_fixture_moved_to_next_day_is_canceled_for_learning(self):
        with session_scope() as s:
            lock(s, count=2)
        pending = finals(2)
        pending['games'][1]['status'] = 'Q4'
        self.run_day(pending)
        rescheduled = finals(2)
        later = D + timedelta(days=1)
        second = rescheduled['games'][1]
        tip = datetime.fromisoformat(second.pop('starts_at')) + timedelta(days=1)
        second.update(date=str(later), status=tip.isoformat())
        rescheduled['dates'].append(str(later))
        rescheduled['capture_completed_at'] = (AT + timedelta(hours=6)).isoformat()
        self.run_day(rescheduled)
        with session_scope() as s:
            report = s.get(LearningDay, D).report
            self.assertEqual((report['games'], report['finals'], report['canceled'], report['complete']),
                             (2, 1, 1, True))

    def test_risk_and_future_data(self):
        with session_scope() as s:
            cap,data=lock(s)
        event=pregame.OddsEvent.model_validate(cap['payload']['events'][0])
        base=cap['payload']['analysis'][event.id]['total']
        model=fit(data['season']['games'],DAY)
        adjusted=pregame.recalculate(event,'total',model,base,-4)
        self.assertEqual((adjusted['estimate'],adjusted['status']),(216,'pass'))
        self.assertEqual(base['estimate'],220)
        with session_scope() as s:
            from app.models.slots import AnalysisSlot
            from app.models.forecast import AnalysisRun
            from app.services.forecast import archive
            slot=s.scalar(select(AnalysisSlot).filter_by(state='locked'))
            run=s.get(AnalysisRun,slot.run_id)
            run.snapshot=slot.snapshot=dict(run.snapshot,fetched_at=NOW.isoformat())
            slot.snapshot_hash=run.snapshot_hash=archive._digest(run.snapshot)
        self.assertEqual(self.run_day(finals(1))['status'],'missed')

    def test_trial_coverage_and_stability(self):
        def sample(i, trial):
            day = date(2026,1,1)+timedelta(days=i//10)
            base=cases.metric(226,220,222,dict(status='pass'))
            return dict(status='final',day=str(day),game_id=str(i),home='BOS',away='NYK',
                        as_of=f'{day}T16:00:00Z',observed=f'{day}T20:00:00Z',
                        markets={'total':dict(**base,base=base,experiment='test',phase='holdout',
                        trial=cases.metric(220,220,222,dict(status='pass')) if trial else None)})
        rows=[sample(i, True) for i in range(120)]
        proposal=experiments.training(rows,'total')
        self.assertEqual(experiments.adjustment(proposal),-6)
        exp=SimpleNamespace(id='test',market='total',proposal=proposal,stages={'holdout':dict(at='2025-12-01T00:00:00Z')})
        for missing, passed in [(0,True),(30,True),(31,False)]:
            stats,_=experiments.compare(rows+[sample(i,False) for i in range(120,120+missing)],exp,'holdout')
            self.assertEqual(stats['passed'],passed)
        self.assertEqual(stats['gains']['V2']['interval'],[6,6])

    def test_full_prospective_calibration_and_revocation(self):
        from pathlib import Path
        from app.services.strategy_lab import review
        from app.services.forecast import archive
        from app.services.forecast.learning import approval
        from app.models.learning import Calibration
        from app.core.config import get_settings
        from unittest.mock import Mock
        path=Path(_isolation.TEMP_ROOT)/'learning-test.sqlite'
        review.Journal(path)
        self.enterContext(patch.object(approval,'path',return_value=path))
        self.enterContext(patch.object(approval,'get_settings',return_value=self.settings))
        self.enterContext(patch.object(approval,'transaction',session_scope))
        clock=Mock(wraps=datetime)
        self.enterContext(patch.object(review,'datetime',clock))
        def moved(x,delta):
            if isinstance(x,list):
                return [moved(y,delta) for y in x]
            if isinstance(x,dict):
                return {k:moved(v,delta) for k,v in x.items()}
            if isinstance(x,str) and x.startswith('2026-'):
                if len(x)==10:
                    return str(date.fromisoformat(x)+delta)
                return (datetime.fromisoformat(x)+delta).isoformat()
            return x

        for i in range(36):
            count = 8 if 13 <= i < 23 else 10
            shift=timedelta(days=i-41+(i>=13)+(i>=23))
            day=D+shift
            data,at=observe(60,count)
            at+=shift
            data=moved(data,shift)
            snap=moved(finals(count),shift)
            data['season']=dict(provider='BALLDONTLIE',season=2026,games=[],fetched_at=data['odds']['fetched_at'],
                                capture_completed_at=data['odds']['capture_completed_at'])
            for j, row in enumerate(data['schedule']['games']):
                row['id']=snap['games'][j]['id']=20000+i*100+j
                snap['games'][j].update(home_score=111,away_score=103)
                data['season']['games'].extend(dict(id=100*j+k,date=str(day-timedelta(days=k)),home=row['home'],
                    away=row['away'],home_score=115,away_score=105,status='Final') for k in range(1,13))
            if i == 5:
                # One played fixture is absent from the archive. The other games
                # on that day must also stay out of the rebuilt approval window.
                snap['games'].append(moved(finals(count + 1)['games'][-1], shift))
                skipped = snap
            slate=protocol.plan(str(day),data['schedule'])
            with session_scope() as s:
                reg=slots.register(s,slate,at=REGISTER+shift,versions=VERSIONS)
                for slot,g in zip([x for x in reg if x.engine=='program' and x.offset_minutes==60],slate['games']):
                    cap=protocol.capture(g,60,at,data)
                    pregame.prepare(s,cap,g,at)
                    slots.stage(s,slot.id,cap,at=at)
                    autonomous.finish(s,slot.id,started_at=at,ended_at=at)
                    if i==35:
                        self.assertEqual(cap['payload']['calibration']['total']['base']['estimate'],220)
                        self.assertEqual(cap['payload']['analysis'][g.get('event_id',cap['evidence']['event_id'])]['total']['estimate'],214)
            scoring.import_results(snap)
            now=at+timedelta(hours=6)
            clock.now.return_value=now
            with session_scope() as s:
                cases.refresh(s,day,now,{}, view=daily_progress._schedule_view(snap))
                if i in (12,22,34):
                    experiments.advance(s,now)
            if i==34:
                clock.now.return_value=NOW
                with session_scope() as s:
                    exp=s.scalar(select(Calibration).filter_by(market='total'))
                    self.assertEqual(exp.state,'pending')
                    version=archive._digest([exp.stages,exp.history])
                    key=exp.id
                result=approval.decide(key,'approve','owner','复核通过',version)
                self.assertEqual(result['state'],'active')
                skipped['games'][0]['home_score'] += 1
                skipped['capture_completed_at'] = NOW.isoformat()
                scoring.import_results(skipped)
        with session_scope() as s:
            exp=s.get(Calibration,key)
            version=archive._digest([exp.stages,exp.history])
        self.assertEqual(approval.decide(key,'withdraw','owner','撤回测试',version)['state'],'withdrawn')
        self.assertFalse(any(x['effective'] for x in dashboard.read()['experiments']))

    def test_box_score_and_missing_stats(self):
        from test_league_logs import sample, DAY as played
        tables=sample()
        facts=dict(day=str(played),home='ATL',away='BOS',score=[110,108])
        info=sources.box_metrics(tables,facts)
        self.assertEqual(info['possessions'],102)
        self.assertEqual(info['efg'],[50,48.9])
        self.assertEqual(info['offense'], [107.8, 105.9])
        self.assertEqual(info['defense'], [105.9, 107.8])
        self.assertEqual(info['offensive_rebound_pct'], [25, 25])
        self.assertEqual(info['opponent_three_pct'], [33.3, 33.3])
        self.assertEqual(sources.box_metrics(tables, dict(facts,home='BOS',away='ATL',score=[108,110]))['offense'],
                         info['defense'])
        tables['team_seasons'].append(tables['team_seasons'][0])
        self.assertIsNone(sources.box_metrics(tables, facts))
        tables['team_seasons'].pop()
        self.assertIsNone(sources.box_metrics(tables,dict(facts,score=[111,108])))

    def test_report_stale_after_correction(self):
        with session_scope() as s:
            lock(s)
        snap=finals(1)
        self.run_day(snap)
        options=make_settings(forecast_learning_ai=True,
                              forecast_learning_approval_ref='offline')
        request=AsyncMock(return_value=SimpleNamespace(reply='本日偏高',usage=None))
        with patch.object(reflection.daily_invoke,'request_model',request), \
             patch.object(reflection.daily_invoke,'chat_settings',return_value=options):
            reflection.reflect(D,options)
            self.assertEqual(dashboard.read()['reports'][0]['text'],'本日偏高')
            snap['games'][0]['away_score']=100
            snap['capture_completed_at']=(AT+timedelta(hours=6)).isoformat()
            self.run_day(snap)
            reflection.reflect(D,options)
        self.assertEqual(request.await_count,1)
        self.assertEqual(dashboard.read()['reports'][0]['ai'],'stale')

    def test_local_learning_api(self):
        from fastapi.testclient import TestClient
        from app.main import create_app
        client=TestClient(create_app(),base_url='http://127.0.0.1',client=('127.0.0.1',54321))
        url='/api/statistics/learning'
        self.assertEqual(client.get(url).json()['total'],0)
        self.assertEqual(client.post(url+'/decision',json={}).status_code,403)
        self.assertEqual(client.post(url+'/decision',json={},headers={'Origin':'http://127.0.0.1'}).status_code,422)

    def test_postgame_schedule_without_odds_and_postponement(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from app.services.odds import schedule
        raw = dict(id=9700,date=str(D),home_team={'abbreviation':'ATL'},visitor_team={'abbreviation':'BOS'},
                   home_team_score=110,visitor_team_score=106,status='Final/OT')
        with TemporaryDirectory() as folder, patch.object(schedule,'SCHEDULE_ROOT',Path(folder)), \
             patch.object(sources.balldontlie,'load_key',return_value='offline'), \
             patch.object(sources.balldontlie,'fetch_games',return_value=[raw]) as fetch:
            snap=sources.fetch([D],D)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(snap,schedule.load_schedule())
            self.assertIn(str(D+timedelta(days=1)),snap['dates'])
        with session_scope() as s:
            lock(s)
        snap=finals(1)
        snap['postponements']=[dict(snap['games'][0],postponed=True,status='Postponed')]
        snap['games']=[]
        self.assertEqual(self.run_day(snap)['status'],'canceled')
        new=finals(1)
        new['capture_completed_at']=(AT+timedelta(hours=7)).isoformat()
        self.assertEqual(self.run_day(new)['status'],'final')
