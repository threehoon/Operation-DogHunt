"""Read-only analyst reports: fixed r4 control + ordinary chat archive."""

import _isolation  # noqa: F401
import unittest
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.session import session_scope
from app.main import create_app
from app.models.forecast import AnalysisRun, Prediction, Result, ResultWithdrawal
from app.services.analyst import archive, control, calculations as calc
from app.services.analyst import evidence as ev
from app.services.forecast import archive as forecast_archive
from app.services.wagers import WagerError
from test_forecast_archive import START, chat_data
from test_memory_store import temp_database

PREFIX = '/api/analyst'
CONTROL_EVENT = '3b94066b7b4f0aebb4edf86db90eedfe'


class AnalystApiBase(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_database())
        self.http = self.make_http()

    def make_http(self, client=('127.0.0.1', 12345)):
        http = TestClient(create_app(), base_url='http://127.0.0.1:8016', client=client)
        self.addCleanup(http.close)
        return http

    def archive_chat(self, **data):
        with patch.object(forecast_archive, 'transaction', session_scope):
            return forecast_archive.archive_chat(**data)

    def counts(self):
        with session_scope() as session:
            return {model.__name__: session.scalar(select(func.count()).select_from(model))
                    for model in (AnalysisRun, Prediction, Result, ResultWithdrawal)}


class ControlReportTests(AnalystApiBase):
    def setUp(self):
        super().setUp()
        if not control.CONTROL_PATH.is_file():
            self.skipTest('fixed r4 control batch is not present in this checkout')

    def test_control_events_and_report_are_read_only_and_separate_v1(self):
        before = self.counts()
        events = self.http.get(f'{PREFIX}/reports/control/events')
        self.assertEqual(events.status_code, 200)
        self.assertEqual(len(events.json()['events']), 23)
        response = self.http.get(f'{PREFIX}/reports/control/events/{CONTROL_EVENT}')
        self.assertEqual(response.status_code, 200)
        group = response.json()
        self.assertEqual(group['source'], 'control_r4')
        self.assertEqual(group['origin']['protocol'], 'r4-v2-frozen')
        self.assertEqual(group['counts']['tracks'], 2)
        self.assertEqual(group['counts']['historical_excerpt_only'], 2)
        self.assertEqual([m['market'] for m in group['markets']], ['spread', 'total'])
        for market in group['markets']:
            self.assertIn('program', market['tracks'])
            self.assertTrue(all(track['status'] == 'pass' for track in market['tracks'].values()))
            self.assertTrue(all(not track['direction_verified'] for track in market['tracks'].values()))
            excerpt = market['historical_v1_excerpt']
            self.assertIsNotNone(excerpt)
            self.assertIsNone(market['tracks']['program']['side'])
            self.assertFalse(market['tracks']['program']['direction_verified'])
            self.assertFalse(excerpt['estimate']['available'])
            # Reasons are folded by (code, trigger) across the market and its tracks.
            market_pairs = [(r['code'], r['trigger']) for r in market['reasons']]
            self.assertEqual(len(market_pairs), len(set(market_pairs)))
            for track in market['tracks'].values():
                for reason in track['reasons']:
                    self.assertIn((reason['code'], reason['trigger']), market_pairs)
            self.assertGreater(len(market['reasons']), 0)
        # Stable digest on replay.
        again = self.http.get(f'{PREFIX}/reports/control/events/{CONTROL_EVENT}').json()
        self.assertEqual(again['digest'], group['digest'])
        self.assertEqual(self.counts(), before)

    def test_market_filter_and_errors(self):
        base = self.http.get(f'{PREFIX}/reports/control/events/{CONTROL_EVENT}').json()
        total = self.http.get(f'{PREFIX}/reports/control/events/{CONTROL_EVENT}?market=total').json()
        self.assertEqual([m['market'] for m in total['markets']], ['total'])
        # Filtering display does not alter the canonical original rows.
        self.assertEqual(total['markets'][0]['tracks']['program']['status'], 'pass')
        self.assertNotEqual(total['digest'], base['digest'])
        bad_event = self.http.get(f'{PREFIX}/reports/control/events/not-a-real-event')
        self.assertEqual(bad_event.status_code, 404)
        self.assertEqual(bad_event.json()['code'], 'event_not_found')
        bad_market = self.http.get(f'{PREFIX}/reports/control/events/{CONTROL_EVENT}?market=winner')
        self.assertEqual(bad_market.status_code, 422)
        self.assertEqual(bad_market.json()['code'], 'validation_error')
        extra = self.http.get(f'{PREFIX}/reports/control/events/{CONTROL_EVENT}?request_id=x')
        self.assertEqual(extra.status_code, 422)

    def test_control_future_hides_result_even_if_batch_contains_one(self):
        group = control.report_for_event(CONTROL_EVENT, now=ev.parse_time('2026-12-01T00:00:00Z'))
        self.assertIsNotNone(group)
        for market in group['markets']:
            self.assertEqual(market['postgame']['result_state'], 'not_started')
            self.assertNotIn('home_score', market['postgame'])
            self.assertNotIn('away_score', market['postgame'])

    def test_inventory_lists_anchors_without_absolute_paths(self):
        response = self.http.get(f'{PREFIX}/reports/inventory')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data['anchors']), 5)
        for anchor in data['anchors']:
            self.assertTrue(anchor['path'].startswith('data/'))
            self.assertNotIn('/Users/', str(anchor))
        notes = ' '.join(data.get('notes', []))
        self.assertIn('不是任何玩法或时点的覆盖率', notes)

    def test_local_only_boundary(self):
        remote = self.make_http(client=('203.0.113.9', 4321))
        response = remote.get(f'{PREFIX}/reports/control/events')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'local_only')


class ArchiveReportTests(AnalystApiBase):
    def setUp(self):
        super().setUp()
        self.run = self.archive_chat(**chat_data())
        self.prediction = next(p for p in self.run['predictions']
                               if p['engine'] == 'program' and p['market'] == 'spread')

    def test_event_and_prediction_expand_original_without_leaking_time(self):
        before = self.counts()
        first = self.http.get(f'{PREFIX}/reports/events/a?request_id=chat')
        self.assertEqual(first.status_code, 200)
        group = first.json()
        self.assertEqual(group['source'], 'chat')
        self.assertEqual(group['evidence_time']['state'], 'not_applicable')
        self.assertEqual(group['evidence_time']['precision'], 'unknown')
        self.assertEqual(group['evidence_time']['on_time'], None)
        self.assertIsNone(group['evidence_time']['as_of'])
        self.assertEqual(group['counts']['tracks'], 4)
        self.assertEqual(group['counts']['directional_settled'], 0)
        self.assertEqual(len(group['markets']), 2)
        spread = next(m for m in group['markets'] if m['market'] == 'spread')
        total = next(m for m in group['markets'] if m['market'] == 'total')
        self.assertEqual(set(spread['tracks']), {'program', 'model'})
        self.assertEqual(spread['tracks']['program']['original_status'], 'lean')
        self.assertEqual(spread['tracks']['program']['side'], 'home')
        self.assertEqual(spread['tracks']['program']['line'], -2.5)
        self.assertEqual(total['tracks']['program']['original_status'], 'insufficient')
        self.assertEqual(total['tracks']['program']['status'], 'insufficient')
        self.assertNotIn('historical_v1_excerpt', spread)
        for market in group['markets']:
            self.assertEqual(market['postgame']['result_state'], 'pending')
            self.assertNotIn('home_score', market['postgame'])
            self.assertNotIn('away_score', market['postgame'])
        again = self.http.get(f'{PREFIX}/reports/events/a?request_id=chat').json()
        self.assertEqual(again['digest'], group['digest'])
        expected = 200 if control.CONTROL_PATH.is_file() else 503
        self.assertEqual(self.http.get(f'{PREFIX}/reports/events/a').status_code, expected)

        by_prediction = self.http.get(f"{PREFIX}/reports/judgments/{self.prediction['id']}")
        self.assertEqual(by_prediction.status_code, 200)
        self.assertEqual(by_prediction.json()['digest'], group['digest'])
        only_spread = self.http.get(f"{PREFIX}/reports/judgments/{self.prediction['id']}?market=spread").json()
        self.assertEqual([m['market'] for m in only_spread['markets']], ['spread'])
        self.assertEqual(only_spread['markets'][0]['tracks']['program']['side'], 'home')
        only_total = self.http.get(f"{PREFIX}/reports/judgments/{self.prediction['id']}?market=total").json()
        self.assertEqual([m['market'] for m in only_total['markets']], ['total'])
        self.assertEqual(only_total['markets'][0]['tracks']['program']['status'], 'insufficient')
        self.assertEqual(self.counts(), before)

    def test_multiple_turns_conflict_until_request_id_is_given(self):
        self.archive_chat(**chat_data('chat-two'))
        conflict = self.http.get(f'{PREFIX}/reports/events/a')
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()['code'], 'ambiguous_turn')
        selected = self.http.get(f'{PREFIX}/reports/events/a?request_id=chat-two')
        self.assertEqual(selected.status_code, 200)
        with session_scope() as session:
            run = session.scalar(select(AnalysisRun).filter_by(request_id='chat-two'))
            expected_group = f'chat:{run.id}:a'
        self.assertEqual(selected.json()['group_id'], expected_group)
        self.assertNotEqual(selected.json()['group_id'].split(':')[1], self.run['id'])
        missing = self.http.get(f'{PREFIX}/reports/events/a?request_id=no-such-turn')
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()['code'], 'run_not_found')

    def test_control_and_chat_same_event_are_not_merged(self):
        # Simulate the event also existing in the fixed r4 batch; the chat run
        # itself stays intact and must remain reachable only by its request_id.
        with patch.object(control, 'event_exists', return_value=True), patch.object(control, 'report_for_event') as fixed:
            conflict = self.http.get(f'{PREFIX}/reports/events/a')
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.json()['code'], 'ambiguous_event_source')
            fixed.assert_not_called()
            chat = self.http.get(f'{PREFIX}/reports/events/a?request_id=chat')
            self.assertEqual(chat.status_code, 200)
            self.assertEqual(chat.json()['source'], 'chat')
            self.assertTrue(chat.json()['group_id'].startswith('chat:'))
            fixed.assert_not_called()

    def test_bad_identifiers_and_snapshots(self):
        bad_uuid = self.http.get(f'{PREFIX}/reports/judgments/not-a-uuid')
        self.assertEqual(bad_uuid.status_code, 422)
        missing_uuid = self.http.get(f'{PREFIX}/reports/judgments/00000000-0000-0000-0000-000000000000')
        self.assertEqual(missing_uuid.status_code, 404)
        self.assertEqual(missing_uuid.json()['code'], 'prediction_not_found')
        blank = self.http.get(f'{PREFIX}/reports/events/a?request_id=')
        self.assertEqual(blank.status_code, 422)
        with session_scope() as session:
            row = session.get(AnalysisRun, UUID(self.run['id']))
            row.snapshot = {**row.snapshot, 'stale': not row.snapshot.get('stale', False)}
        tampered = self.http.get(f'{PREFIX}/reports/events/a?request_id=chat')
        self.assertEqual(tampered.status_code, 409)
        self.assertEqual(tampered.json()['code'], 'snapshot_mismatch')

    def test_postgame_only_after_timely_final_and_conflicts_withhold_score(self):
        with session_scope() as session:
            pred = session.get(Prediction, UUID(self.prediction['id']))
            game_id, game_revision = pred.game_id, pred.game_revision
            snapshot = {'home_score': 97, 'away_score': 89, 'source': 'test-final'}
            captured = START + timedelta(hours=3)
            session.add(Result(game_id=game_id, game_revision=game_revision, revision=1, source='test',
                               source_id='final-1', home_score=97, away_score=89, captured_at=captured,
                               recorded_at=captured, source_hash=ev.digest(snapshot), snapshot=snapshot))

        def reports(now=None):
            return archive.report_for_event('a', request_id='chat', now=now)

        before = reports(now=START - timedelta(minutes=5))
        self.assertTrue(all(m['postgame']['result_state'] == 'not_started' for m in before['markets']))
        self.assertTrue(all('home_score' not in m['postgame'] for m in before['markets']))

        final = reports(now=START + timedelta(hours=4))
        for market in final['markets']:
            self.assertEqual(market['postgame']['result_state'], 'final')
            self.assertEqual(market['postgame']['home_score'], 97)
            self.assertEqual(market['postgame']['away_score'], 89)
        spread = next(m for m in final['markets'] if m['market'] == 'spread')
        program_eval = spread['postgame']['evaluations']['program']
        self.assertTrue(program_eval['settled'])
        self.assertEqual(program_eval['line_result'], 'win')
        self.assertIsNotNone(program_eval['estimate_error'])
        self.assertFalse(spread['postgame']['evaluations']['model']['settled'])

        with session_scope() as session:
            row = session.get(Result, (game_id, game_revision, 1))
            row.snapshot = {'home_score': 100, 'away_score': 89, 'source': 'test-final'}
        with self.assertRaises(WagerError) as raised:
            reports(now=START + timedelta(hours=4))
        self.assertEqual(raised.exception.status, 409)

        with session_scope() as session:
            row = session.get(Result, (game_id, game_revision, 1))
            row.source_hash = ev.digest(row.snapshot)
            session.add(ResultWithdrawal(game_id=game_id, game_revision=game_revision, revision=1,
                                         observed_at=START + timedelta(hours=5), reason='corrected'))
        withdrawn = reports(now=START + timedelta(hours=6))
        for market in withdrawn['markets']:
            self.assertEqual(market['postgame']['result_state'], 'withdrawn')
            self.assertNotIn('home_score', market['postgame'])
            self.assertNotIn('away_score', market['postgame'])
            self.assertEqual(market['postgame']['evaluations'], {})
            self.assertEqual(market['postgame']['settled_count'], 0)



class AnalystRegression(AnalystApiBase):
    """Synthetic fixtures, except the explicitly pinned r4 replay."""

    base = '/api/statistics/analyst'

    def test_t01_selected_side_and_adverse_scenario(self):
        for market, side, line in [('spread', 'home', -5), ('spread', 'away', 5),
                                   ('total', 'over', 225), ('total', 'under', 225)]:
            self.assertEqual(calc.settle(market, side, line, 115, 110)['verdict'], 'push')
        self.assertEqual(calc.settle('spread', 'home', -5.5, 115, 110)['verdict'], 'loss')
        for market, side, line, expected in [
            ('spread', 'away', 8, 'push'), ('spread', 'away', 7.5, 'loss'),
            ('spread', 'home', -7.5, 'win'), ('total', 'under', 186, 'push'),
            ('total', 'over', 185.5, 'win'), ('total', 'over', 186.5, 'loss'),
        ]:
            self.assertEqual(calc.settle(market, side, line, 97, 89)['verdict'], expected)
        for market, side, line, values in [('spread', 'away', 7.5, [1, 10]), ('spread', 'home', -7.5, [10, 1]),
                                            ('total', 'over', 200, [210, 170]), ('total', 'under', 200, [170, 210])]:
            _, counter = calc.directional_scenarios(market, side, line,
                [dict(label='模拟', value=v) for v in values], None)
            self.assertEqual(counter['index'], 1)
            self.assertLess(counter['chosen_margin'], 0)
            self.assertEqual(counter['reference'], f'{market}.scenarios[1]')

    def test_t02_t09_t10_real_control(self):
        if not control.CONTROL_PATH.is_file():
            self.skipTest('requires local r4')
        import hashlib
        before = control.CONTROL_PATH.read_bytes()
        self.assertEqual(hashlib.sha256(before).hexdigest(), 'e1cc0a6b56336e9f81d928966282bd5944997137f1e1ffd27f34bf1072a2762d')
        envelope, inspected, raw = control._load_verified(None)
        self.assertEqual(inspected['batch_id'], ev.CONTROL_ID)
        for m in ('spread', 'total'):
            self.assertEqual(inspected['summary'][m]['scored']['n'], 23)
            self.assertEqual(inspected['summary'][m]['all']['n'], 23)
        batch = self.http.get(self.base + '/control').json()
        self.assertEqual(len(batch['events']), 23)
        for m, scorable in (('spread_quote', 0), ('total_quote', 1)):
            c = batch['readiness'][m]
            self.assertEqual((c['valid'], c['scorable'], c['reasons']), (9, scorable, {'stale': 14}))
        for event in batch['events']:
            report = control._group_from_inspected(envelope, inspected, raw, event['event_id'])
            outcomes = report['counts']['outcomes']
            if event['event_id'] == '968478b41b6e76e76d67c222a52b2506':
                self.assertEqual((outcomes['pass'], outcomes['win']), (1, 1))
                self.assertEqual(report['counts']['hit_rate'], 1.0)
            else:
                self.assertEqual(outcomes['pass'], 2)
                self.assertIsNone(report['counts']['hit_rate'])
            for section in report['markets']:
                self.assertNotIn('historical_v1_excerpt', section['postgame']['evaluations'])
        group = self.http.get(self.base + '/control/' + CONTROL_EVENT).json()
        self.assertEqual(group['identity']['tip_difference_seconds'], 600)
        self.assertEqual(group['evidence_time']['basis'], 'frozen_replay_cutoff')
        comp = group['comparisons']['program']
        self.assertEqual((comp['estimate']['home'], comp['estimate']['away']), (111.25, 111.15))
        self.assertEqual((comp['consensus']['home'], comp['consensus']['away']), (112, 104.5))
        self.assertEqual(comp['largest'], 'away')
        self.assertEqual([(s['historical_v1_excerpt']['side'], s['historical_v1_excerpt']['line'])
                          for s in group['markets']], [('away', 7.5), ('over', 216.5)])
        self.assertEqual(group['context']['home']['sample_n'], 10)
        for section, err in zip(group['markets'], (-7.90, 36.4)):
            review = section['postgame']['evaluations']['program']
            self.assertEqual((review['home_error'], review['away_error'], review['estimate_error']), (14.25, 22.15, err))
            self.assertEqual(review['absolute_error'], abs(err))
            self.assertTrue(review['error_identity']['home_minus_away_equals_margin'])
            self.assertNotIn('pace', section['postgame'])
        self.assertEqual(control.CONTROL_PATH.read_bytes(), before)

    def test_t03_t04_availability_and_expiry(self):
        stamp = lambda seconds: (START + timedelta(seconds=seconds)).isoformat()
        meta = dict(fetched_at=stamp(-2), capture_completed_at=stamp(-1), published_at=stamp(1))
        row = ev.source_evidence('season', meta, as_of=stamp(0), cutoff=stamp(20))
        self.assertEqual(row['state'], 'late')
        self.assertEqual(ev.parse_time(row['available_at']), START + timedelta(seconds=1))
        meta.pop('published_at')
        self.assertEqual(ev.source_evidence('season', dict(meta, reason='wrong_season'), as_of=stamp(0))['state'], 'conflict')
        for name, hours in [('team_stats', 36), ('injuries', 12)]:
            row = ev.source_evidence(name, dict(meta, fetched_at=stamp(-hours*3600-1)), as_of=stamp(0))
            self.assertEqual(row['state'], 'stale')
        for value in (123, [], stamp(0)[:-6], '2026-06-06T04:30:00.0000001Z'):
            self.assertEqual(ev.source_evidence('season', {'fetched_at': value})['state'], 'conflict')
        for age, state in [(900, 'valid'), (901, 'stale'), (-1, 'conflict')]:
            quote = dict(last_update=stamp(-age), outcomes=[dict(name='a', point=-4, price=1.91),
                                                         dict(name='b', point=4, price=1.91)])
            checks, _ = calc.quote_checks(quote, market='spread', book='test', as_of=stamp(0), home='a', away='b')
            self.assertEqual(checks['state'], state)

    def test_t06_units_missing_and_rest(self):
        for value, expected in [(54.0, 54.0), (5400, None)]:
            ctx = control._context(dict(team_stats={'teams': {'A': {'efg_pct': value}}}), START.date(),
                                   'A', 'B', {'team_stats'})
            self.assertEqual(ctx['home']['efg_pct'], expected)
            self.assertIsNone(ctx['home']['back_to_back'])
            self.assertIsNone(ctx['home']['allowed'])

    def test_t09_away_push_revision_and_exclusion(self):
        data = chat_data()
        card = data['payload']['analysis']['a']
        card['spread'].update(side='Los Angeles Lakers', point=3)
        card.update(consensus_home_point=-4, consensus_total=200)
        outcomes = data['payload']['events'][0]['bookmakers'][0]['markets'][0]['outcomes']
        outcomes[0]['point'], outcomes[1]['point'] = -3, 3
        run = self.archive_chat(**data)
        pid = next(p['id'] for p in run['predictions'] if p['engine'] == 'program' and p['market'] == 'spread')
        url = self.base + '/predictions/' + pid + '?market=spread'
        for revision, h, outcome in [(1, 93, 'push'), (2, 94, 'loss')]:
            with session_scope() as session:
                pred = session.get(Prediction, UUID(pid))
                snapshot = {'home_score': h, 'away_score': 90}
                at = START + timedelta(hours=revision+2)
                session.add(Result(game_id=pred.game_id, game_revision=pred.game_revision, revision=revision,
                    source='test', source_id='test', captured_at=at, recorded_at=at, snapshot=snapshot,
                    source_hash=ev.digest(snapshot), **snapshot))
            group = self.http.get(url).json()
            section, = group['markets']
            track = section['tracks']['program']
            self.assertEqual((track['line'], track['home_line']), (3, -3))
            self.assertEqual(track['market_quote']['consensus_home_point'], -4)
            self.assertTrue(track['direction_verified'])
            self.assertEqual(group['counts']['tracks'], 2)
            self.assertEqual(group['counts']['directional_settled'], 1)
            self.assertEqual(group['counts']['outcomes'][outcome], 1)
            self.assertEqual(group['counts']['hit_denominator'], revision-1)
            if revision == 1:
                self.assertIsNone(group['counts']['hit_rate'])
            self.assertEqual(section['postgame']['revised'], revision > 1)
        with session_scope() as session:
            pred = session.get(Prediction, UUID(pid))
            pred.eligible, pred.exclusion = False, 'hypothetical'
        self.assertEqual(self.http.get(url).json()['counts']['directional_settled'], 0)

    def test_daily_clock_and_tamper(self):
        from app.services.forecast import autonomous, slots
        from test_forecast_slots import _capture, _register
        from app.models.slots import AnalysisSlot
        capture, at = _capture()
        with session_scope() as session:
            slot = _register(session)[60, 'program']
            slots.stage(session, slot.id, capture, at=at)
            run = autonomous.finish(session, slot.id, started_at=at, ended_at=at)
            p = session.scalar(select(Prediction).filter_by(run_id=run.id))
            url = self.base + '/predictions/' + str(p.id)
            sid = slot.id
        first = self.http.get(url)
        self.assertEqual(first.status_code, 200, first.text[:240])
        self.assertEqual(first.json()['source'], 'daily')
        self.assertEqual(first.json()['as_of'], capture['evidence']['as_of'])
        with session_scope() as session:
            slot = session.get(AnalysisSlot, sid)
            slot.evidence = dict(slot.evidence, as_of='invalid')
        self.assertEqual(self.http.get(url).status_code, 409)

    def test_t10_no_database_writes_no_replay_after_tamper(self):
        from sqlalchemy import event
        from app.db.session import get_engine
        run = self.archive_chat(**chat_data())
        engine = get_engine()
        sql = []
        def capture(conn, cursor, statement, parameters, context, executemany):
            sql.append(statement.strip().lower())
        event.listen(engine, 'before_cursor_execute', capture)
        try:
            for _ in range(2):
                group = archive.report_for_prediction(run['predictions'][0]['id'], now=START)
                self.assertNotIn('home_score', str(group))
        finally:
            event.remove(engine, 'before_cursor_execute', capture)
        self.assertTrue(sql and all(stmt.startswith('select') for stmt in sql))
        self.assertFalse(any('from results' in stmt or 'from wagers' in stmt for stmt in sql))
        with session_scope() as session:
            pred = session.scalar(select(Prediction).filter_by(engine='program', market='spread'))
            pred.detail = dict(pred.detail, scenarios=[dict(label='changed', value=500)])
        self.assertEqual(self.http.get(self.base + '/events/a?request_id=chat').status_code, 409)

    def test_t12_guard_parameters_and_identity(self):
        self.assertFalse(archive._same_team('BOS', 'Detroit Pistons'))
        self.assertTrue(archive._same_team('BOS', 'Boston Celtics'))
        for path in ('/inventory?file=x', '/control?path=test', '/events/a?market=spread&market=total',
                     '/events/a?query=x', '/control/..%5Cexample'):
            r = self.http.get(self.base + path)
            self.assertEqual(r.status_code, 422, path)
            self.assertEqual(r.headers.get('cache-control'), 'no-store')
        with patch.object(control, 'CONTROL_PATH', control.CONTROL_PATH.with_name('absent-control.json')):
            self.assertEqual(self.http.get(self.base + '/control').status_code, 503)
        data = chat_data()
        data['payload']['analysis']['a'].pop('version')
        run = self.archive_chat(**data)
        path = self.base + '/events/a?request_id=chat'
        self.assertEqual(self.http.get(path).status_code, 200)
        with session_scope() as session:
            row = session.get(AnalysisRun, UUID(run['id']))
            row.snapshot = dict(row.snapshot, events=[dict(row.snapshot['events'][0], home_team='Detroit Pistons')])
            row.snapshot_hash = ev.digest(row.snapshot)
        self.assertEqual(self.http.get(path).status_code, 409)


if __name__ == '__main__':
    unittest.main()
