"""只读隔离的终场快照，测试球员样本与球队窗口的对应关系。"""
import _isolation  # noqa: F401
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.integrations import previous_box as box
from app.services.chat import evidence, player_form, prediction, service

HOME, AWAY = 'Brooklyn Nets', 'Washington Wizards'
NOW = datetime(2026, 12, 20, 3, tzinfo=timezone.utc)
TIP = '2026-12-20T20:10:00Z'
LINE = dict(pts=12, fgm=5, fga=12, fg3m=2, fg3a=7, ftm=0, fta=0, ast=5, tov=2)


class PlayerFormTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(box, 'CACHE_ROOT', root))
        self.enterContext(patch.object(box, '_live_fetch', side_effect=AssertionError('unexpected network')))
        self.event = dict(id='x', home_team=HOME, away_team=AWAY, commence_time=TIP, bookmakers=[{'key': 'book'}])
        self.payload = dict(events=[self.event], analysis={'x': dict(home=HOME, away=AWAY)})
        self.season = dict(season=2026, fetched_at=NOW.isoformat(), games=[dict(
            home=HOME, away=AWAY, date=f'2026-12-{day}', home_score=100, away_score=98, status='Final')
            for day in range(13, 19)])

    def cache(self, day, stats=LINE, minutes=30, pid='23', name='Sample Guard', players=None):
        game = dict(day=date(2026, 12, day), home=HOME, away=AWAY, venue='home')
        folder = box._folder(game)
        folder.mkdir(parents=True, exist_ok=True)
        player = dict(player=name, played=True, minutes=minutes)
        if stats is not None:
            player.update(player_id=pid, stats=stats)
        record = dict(status='matched', home=HOME, away=AWAY, team=HOME, source='CBS Sports', single_source=True,
                      url=box.box_url(game['day'], AWAY, HOME), game_date=game['day'].isoformat(),
                      fetched_at=f'2026-12-{day+1:02d}T04:00:00Z', players=players or [player])
        (folder / 'match.json').write_text(json.dumps(record), encoding='utf-8')

    def comparison(self, now=NOW):
        result = prediction.recent_comparison(self.payload, self.season, now)
        self.payload['recent_comparison'] = result
        return result['home'].get('player_form')

    def test_weighted_stats(self):
        self.cache(18)
        self.cache(16, dict(LINE, pts=7, fgm=2, fga=5, fg3m=1, fg3a=3, ftm=2, fta=2, ast=3, tov=0), 20)
        self.cache(15, None)
        self.cache(13)  # 第六场不能补缺口
        form = self.comparison()
        self.assertIsNotNone(form)
        self.assertEqual((form['covered'], form['window']), (2, 5))
        player, = form['players']
        self.assertEqual(player['dates_et'], ['2026-12-18', '2026-12-16'])
        self.assertEqual((player['games'], player['mpg'], player['ppg']), (2, 25, 9.5))
        self.assertEqual((player['fg3m'], player['fg3a'], player['ts_pct']), (3, 10, 53.1))
        self.assertEqual((player['ast'], player['tov'], player['ast_to']), (8, 2, 4))
        self.assertNotIn('estimated_usg_pct', player)
        self.assertNotIn('player_form', self.payload['recent_comparison']['away'])

    def test_new_schedule_final_or_revision_blocks_stale_windows(self):
        schedule = dict(fetched_at=NOW.isoformat(), games=[dict(self.season['games'][-1])])
        def read():
            return prediction.recent_comparison(self.payload, self.season, NOW, schedule=schedule)
        self.assertIsNotNone(read())
        schedule['games'][0]['status'] = 'Final/OT'
        self.assertEqual(read()['home']['no_ot']['games'], 5)
        self.assertEqual(read()['away']['games_log'][0]['overtime_source'], 'BALLDONTLIE')
        schedule['games'][0]['home_score'] += 1
        self.assertIsNone(read())
        schedule['games'][0]['date'] = '2026-12-19'
        self.assertIsNone(read())
        self.assertEqual(player_form.coverage_band(player_form.coverage(read())), 'unavailable')
        schedule['fetched_at'] = '2026-12-21T00:00:00Z'
        self.assertIsNotNone(read())

    def test_overtime_from_local_scoreboard_only_after_capture_and_both_scores_match(self):
        self.cache(18)
        path, = box.CACHE_ROOT.rglob('*.json')
        record = json.loads(path.read_text())
        record.update(overtime_score=[100, 98], fetched_at=NOW.isoformat())
        path.write_text(json.dumps(record))
        def recent(at):
            return prediction.recent_comparison(self.payload, self.season, at)['home']
        self.assertEqual(recent(NOW)['no_ot']['games'], 5)
        self.assertTrue(recent(NOW)['games_log'][0]['overtime'])
        self.assertEqual(recent(NOW)['games_log'][0]['overtime_source'], 'CBS Sports')
        self.season['fetched_at'] = '2026-12-19T20:00:00Z'
        self.assertEqual(recent(datetime(2026, 12, 20, 2, tzinfo=timezone.utc))['no_ot']['games'], 6)
        self.season['games'][-1]['away_score'] = 99
        self.assertEqual(recent(NOW)['no_ot']['games'], 6)
        self.assertNotIn('player_form', recent(NOW))

    def two_windows(self):
        self.season['games'].extend(dict(self.season['games'][0], date=f'2026-12-{day:02d}')
                                    for day in range(8, 13))
        for day in (18, 17, 16):
            self.cache(day)
        for day in (13, 11, 9):
            self.cache(day, dict(LINE, fga=10, ast=3), minutes=24)
        self.cache(8)  # 第十一场不参与任何一段

    def test_same_player_windows_match_table_and_blind_input(self):
        self.two_windows()
        self.cache(14)
        player, = self.comparison()['players']
        earlier = player['previous5']
        self.assertEqual(earlier['dates_et'], ['2026-12-13', '2026-12-11', '2026-12-09'])
        self.assertEqual((earlier['games'], earlier['mpg'], earlier['fga'], earlier['ts_pct']), (3, 24, 30, 60))
        self.assertEqual((player['games'], player['mpg'], player['fga'], player['ts_pct']), (4, 30, 48, 50))
        self.assertEqual((earlier['fga_pg'], player['fga_pg']), (10, 12))
        rows = evidence.panel(self.payload, 'x', NOW)['rows']
        previous, = [r for r in rows if '此前五场' in r[0] and 'Sample Guard' in r[1]]
        for fragment in ('3场', '12-09', '场均出手 10 次', '真实命中率 60%'):
            self.assertIn(fragment, previous[1])
        self.assertEqual(previous[2], '—')
        counts = player_form.coverage(self.payload['recent_comparison'])
        self.assertEqual(counts['home'], dict(covered=4, selected=1, comparable=1))
        self.assertEqual(counts['away'], dict(covered=0, selected=0, comparable=0))
        self.assertEqual(player_form.coverage_band(counts), 'partial')
        blind = service._independent_input('', self.payload)
        facts = json.loads(blind.split('<saved_odds_snapshot>')[1].split('</saved_odds_snapshot>')[0])
        self.assertEqual(facts['recent_comparison']['home']['player_form']['players'], [player])
        self.assertNotIn('player_id', blind)

    def test_short_samples_do_not_trigger_player_comparison(self):
        self.two_windows()
        self.cache(9, None)
        self.assertNotIn('previous5', self.comparison()['players'][0])
        self.cache(9)
        self.cache(16, None)
        self.assertNotIn('previous5', self.comparison()['players'][0])
        self.cache(16)
        self.season['games'] = [g for g in self.season['games'] if g['date'] >= '2026-12-10']
        self.cache(10)
        self.assertNotIn('previous5', self.comparison()['players'][0])

    def test_old_pinned_player_sample_still_renders(self):
        self.cache(18)
        player, = self.comparison()['players']
        player.pop('fga_pg')
        rows = evidence.panel(self.payload, 'x', NOW)['rows']
        line, = [r for r in rows if 'Sample Guard' in r[1]]
        self.assertIn('投篮 12 次', line[1])
        self.assertNotIn('场均出手', line[1])

    def test_past_name_conflict_invalidates_comparison_only(self):
        self.two_windows()
        for conflict in ({'pid': '99'}, {'name': 'Another Guard'}):
            self.cache(12, **conflict)
            player, = self.comparison()['players']
            self.assertEqual(player['games'], 3)
            self.assertNotIn('previous5', player)
        self.cache(12, None)
        self.assertIn('previous5', self.comparison()['players'][0])

    def test_prompt_compares_rates_instead_of_raw_totals(self):
        self.assertIn('mpg、ppg、fga_pg 为场均', service.static_prompt().text)
        for text in (service.static_prompt().text, service.analyst_prompt().text):
            for phrase in ('previous5', '场均出手', '各至少三场'):
                self.assertTrue(phrase in text, phrase)

    def test_zero_denominators_and_conflicting_names(self):
        self.cache(18, {key: 0 for key in LINE})
        form = self.comparison()
        self.assertIsNotNone(form)
        player, = form['players']
        self.assertEqual(player['ppg'], 0)
        self.assertNotIn('ts_pct', player)
        self.assertNotIn('ast_to', player)
        self.cache(17, pid='32')
        self.assertIsNone(self.comparison())
        self.cache(17, name='Another Guard')
        self.assertIsNone(self.comparison())

    def test_pregame_cutoff_and_old_cache(self):
        self.cache(18, None)
        self.assertIsNone(self.comparison())
        self.cache(18)
        self.assertIsNone(self.comparison(datetime.fromisoformat(TIP)))
        self.cache(18, dict(LINE, pts=101, fgm=42, fga=55, fg3m=17, fg3a=20))
        self.assertIsNone(self.comparison())

    def test_usage_requires_reconciled_team_minutes_and_points(self):
        stats = dict(LINE, pts=10, fgm=5, fga=10, fg3m=0, fg3a=0, tov=1)
        players = [dict(player=f'Player {i}', played=True, minutes=24, player_id=str(i), stats=stats)
                   for i in range(1, 11)]
        self.cache(18, players=players)
        self.assertEqual(self.comparison()['players'][0]['estimated_usg_pct'], 20)
        players[-1]['minutes'] = 23
        self.cache(18, players=players)
        self.assertNotIn('estimated_usg_pct', self.comparison()['players'][0])
        players[-1].update(minutes=24, stats=LINE)
        self.cache(18, players=players)
        self.assertIsNone(self.comparison())

    def test_panel(self):
        self.cache(18)
        form = self.comparison()
        rows = evidence.panel(self.payload, 'x', NOW)['rows']
        line, = [r for r in rows if 'Sample Guard' in r[1]]
        self.assertIn('仅单源', line[0])
        for value in ('1场', '12-18', '投篮 12 次', '罚球 0 次', '三分 2/7', '真实命中率 50%', '5助攻', '2失误'):
            self.assertIn(value, line[1])
        self.assertEqual(line[2], '—')
        blind = service._independent_input('', self.payload)
        self.assertNotIn('bookmakers', blind)
        facts = json.loads(blind.split('<saved_odds_snapshot>')[1].split('</saved_odds_snapshot>')[0])
        self.assertEqual(facts['recent_comparison']['home']['player_form'], form)

    def test_prompt_separates_player_samples_and_availability(self):
        for text in (service.static_prompt().text, service.analyst_prompt().text):
            for phrase in ('player_form', '仅单源', '实际场数', '使用率', '在场'):
                self.assertTrue(phrase in text, phrase)

    def test_previous_minutes_cannot_bypass_cross_checks(self):
        player = dict(player='Sample Guard', minutes=30, played=True, player_id='23', stats=LINE)
        record = dict(status='matched', players=[player])
        self.assertEqual(service._minutes_only(record), dict(status='matched', players=[
            dict(player='Sample Guard', minutes=30, played=True)]))
        self.assertEqual(record['players'][0]['stats'], LINE)
        self.assertEqual(service._minutes_only({'status': 'unavailable'}), {'status': 'unavailable'})
