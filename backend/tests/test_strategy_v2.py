"""V2 公开预测约束：不看赛果和报价拟合，不能为凑方向修改预计值。"""
import _isolation  # noqa: F401
import unittest
from datetime import date, datetime, timedelta, timezone

from app.services import match_analysis
from app.services.chat.context.payload import build_payload
from app.schemas.chat import OddsSelection
from app.services.odds.board import build_board


def card(total=215.5, *, stale=False, doubt=False, empty=False, later=False, missing=False, spread=-2.5,
         age=0, prices=None):
    now = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)
    stamp = now.isoformat()
    home, away = '0', '5'
    markets = [dict(key=key,last_update=stamp,outcomes=[dict(name=name,point=value,price=1.91) for name,value in pair])
               for key,pair in [('totals',[('Over',total),('Under',total)]),('spreads',[(home,spread),(away,-spread)])]]
    event = dict(id='g',sport_key='basketball_nba',home_team=home,away_team=away,
                 commence_time=(now+timedelta(hours=8)).isoformat(),bookmakers=[dict(key='b',markets=markets)])
    board = build_board(dict(raw_events=[event],fetched_at=stamp), now)
    board.stale = stale
    players = [dict(player='A',status='Day-To-Day')] if doubt else []
    injuries = dict(fetched_at=stamp,teams={home:players,away:[]})
    schedule = dict(games=history()+[dict(date='2026-11-18',home=home,away=away)],
                    dates=[(now.date()-timedelta(days=i)).isoformat() for i in range(49)],fetched_at=stamp)
    season = dict(season=2026,games=history(),fetched_at=stamp)
    team = dict(games=48,pace=100,off_rating=110,def_rating=110,efg_pct=55,opp_efg_pct=53,pts=110)
    stats = dict(fetched_at=stamp,season=2027,teams={str(i):dict(team) for i in range(8)})
    if later:
        stats['fetched_at']=(now+timedelta(hours=9)).isoformat()
    board.events[0].bookmakers[0].markets[0].updated_at = (now-timedelta(minutes=age)).isoformat() if age is not None else None
    data = build_payload(board, OddsSelection(event_id='g',bookmaker_key='b'), history=prices or [],
                         team_stats=stats, injuries=injuries, schedule=None if empty else schedule,
                         season=None if missing or empty else season, as_of=now)
    return data['analysis']['g']


def history():
    rows = []
    for i in range(48):
        for j in range(4):
            a, b = str(j), str(4 + (i+j) % 4)
            home, away = (a, b) if i % 2 else (b, a)
            rows.append(dict(date=(date(2026, 10, 1) + timedelta(days=i)).isoformat(), home=home, away=away,
                             home_score=104 + (i*7+j) % 15, away_score=94 + (i+3*j) % 10))
    return rows


class Strategy(unittest.TestCase):
    def test_quote_and_history_cutoffs(self):
        for age in (None, 180, -500):
            with self.subTest(age):
                self.assertEqual(card(180.5, age=age)['total']['side'], 'Pass')
        now = datetime(2026,11,18,12,tzinfo=timezone.utc)
        def prior(minutes, value):
            return ((now-timedelta(minutes=minutes)).isoformat(), {'g':{'b':(-2.5,value)}})
        with self.subTest('future'):
            self.assertEqual(card(180.5, prices=[prior(-660,190)])['total']['side'], 'Over')
        with self.subTest('limit'):
            prices = [prior(60,190)] + [prior(i,180.5) for i in range(59,0,-1)]
            self.assertEqual(card(180.5, prices=prices)['total']['side'], 'Over')
            self.assertEqual(card(180.5, prices=prices[:-1])['total']['side'], 'Pass')

    def test_pin_rechecks_sources_and_quote(self):
        from app.services.chat.service import _age_snapshot
        now = datetime(2026,11,18,12,tzinfo=timezone.utc)
        for source, minutes in [('team_stats',2157), ('injuries',717), ('quote',12)]:
            item = card(180.5, age=minutes if source=='quote' else 0)
            item['sources'] = dict(item['sources'])
            if source != 'quote':
                item['sources'][source] = (now-timedelta(minutes=minutes)).isoformat()
            data = {'fetched_at':now.isoformat(), 'analysis':{'g':item}}
            with self.subTest(source):
                aged = _age_snapshot(data, now+timedelta(minutes=5))['analysis']['g']['total']
                self.assertEqual(aged['status'], 'pass')
                self.assertIsNone(aged['probability'])

    def test_walk_forward(self):
        self.assertTrue(hasattr(match_analysis, 'forecast'))
        fit = match_analysis.forecast.fit
        games = history()
        result = fit(games, '2026-11-18')
        # 8 场热身，同一比赛日四场都用前一天截止的数据。
        self.assertEqual(len(result.errors['total']), 160)
        self.assertEqual(result, fit(games[::-1]+[games[0],dict(games[0],date='2026-11-18',home_score=250)], '2026-11-18'))
        self.assertEqual(result.errors['total'][:4], fit(games[:36], '2026-11-18').errors['total'])
        self.assertGreater(result.predict('0','5')[0], 0)
        self.assertIsNone(result.predict('0','unknown'))

    def test_replay_requires_pre_tip_completed_answer(self):
        from app.services.match_analysis.replay import eligible
        stub = dict(started_at='2026-11-03T18:00:00Z', ended_at='2026-11-03T18:01:00Z', reply_complete=True)
        old = dict(commence_time='2026-11-03T19:00:00Z', sources={'odds':stub['started_at']}, version='match_analysis_v1')
        self.assertTrue(eligible(stub,old))
        self.assertFalse(eligible(dict(stub, ended_at=old['commence_time']),old))
        self.assertFalse(eligible(dict(stub, reply_complete=False),old))
        self.assertFalse(eligible(stub,dict(old, sources={'odds':old['commence_time']})))

    def test_expired_pin_never_repeats_a_live_lean(self):
        from app.services.chat import service
        item = card(180.5)
        data = {'fetched_at':item['sources']['odds'], 'analysis':{'g':item}}
        self.assertTrue(hasattr(service, '_age_snapshot'))
        updated = service._age_snapshot(data, datetime(2026,11,18,12,16,tzinfo=timezone.utc))
        self.assertEqual(updated['analysis']['g']['total']['status'], 'pass')
        self.assertEqual(item['total']['status'], 'lean')
        self.assertIsNone(updated['analysis']['g']['total']['probability'])

    def test_not_an_anchor(self):
        a, b = card(180.5), card(255.5)
        self.assertEqual(a['version'], 'match_analysis_v2')
        self.assertEqual(a['total']['side'], 'Over')
        self.assertEqual(b['total']['side'], 'Under')
        for field in ('estimate', 'expected', 'scenarios', 'sample'):
            self.assertEqual(a['total'][field], b['total'][field])
        self.assertGreater(a['total']['probability'], 0.5)
        self.assertEqual(card(spread=-38.5)['spread']['side'], '5')
        self.assertEqual(card(spread=-38.5)['spread']['point'], 38.5)
        self.assertEqual(card(spread=38.5)['spread']['side'], '0')
        self.assertEqual(card(missing=True)['total']['estimate'],a['total']['estimate'])

    def test_pass_is_not_an_under(self):
        for kwargs in ({'doubt':True}, {'empty':True}, {'stale':True}, {'later':True}):
            with self.subTest(kwargs):
                result = card(180.5, **kwargs)['total']
                self.assertEqual(result['side'], 'Pass')
                self.assertIsNone(result['probability'])
                self.assertTrue(result['confidence_reason'])
        self.assertEqual(card(216.5)['total']['status'], 'pass')
