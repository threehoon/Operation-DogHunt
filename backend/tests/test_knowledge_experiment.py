import _isolation  # noqa: F401
import asyncio
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from app.schemas.chat import ChatResponse
from app.services.knowledge import experiment as lab
from app.services.knowledge.__main__ import main
from app.services.knowledge.catalog import DEFAULT_ROOT, load_route
from app.services.knowledge.facts import prepare

AT = datetime(2026, 12, 10, 18, tzinfo=timezone.utc)
HOME, AWAY = 'Boston Celtics', 'Miami Heat'
ARGS = ['--regular-season', '--event', 'game', '--book', 'example', '--market', 'total']


def sources():
    stamp = AT.isoformat()
    common = dict(fetched_at=stamp, capture_completed_at=stamp)
    games = [dict(id=i, date=f'2026-12-{i:02}', home=HOME, away=AWAY, status='Final',
                  home_score=117, away_score=106) for i in range(1, 10)]
    games.append(dict(id=10, date='2026-12-10', home=HOME, away=AWAY, status='2026-12-10T21:00:00Z'))
    schedule = dict(**common, provider='BALLDONTLIE', games=games, dates=[g['date'] for g in games])
    markets = [dict(key=key, last_update=stamp, outcomes=[dict(name=a, price=1.9, point=p),
                                                           dict(name=b, price=1.9, point=q)])
               for key, a, b, p, q in [('totals', 'Over', 'Under', 220, 220), ('spreads', HOME, AWAY, -4, 4)]]
    event = dict(id='game', sport_key='basketball_nba', home_team=HOME, away_team=AWAY,
                 commence_time='2026-12-10T21:10:00Z', bookmakers=[dict(key='example', markets=markets)])
    odds = dict(**common, provider='The Odds API', sport='basketball_nba', odds_format='decimal', raw_events=[event])
    return dict(odds=odds, schedule=schedule, season=None, injuries=None, team_stats=None)


def excerpt(route, entry_id):
    # The operator can revise basketball prose without editing the Python test suite.
    text = next(row['text'] for row in route if row['id'] == entry_id)
    return next(line[:80].strip() for line in text.splitlines()
                if not line.startswith('#') and len(line[:80].strip()) >= 8)


def answer():
    route = load_route('total')
    return dict(event_id='game', market='total', book='example', status='lean', side='Over',
                evidence='测试：基础估计高于盘口', counterexample='节奏下滑', missing='轮换未知', next_check='核实名单',
                citations=[dict(id=key, quote=excerpt(route, key), effect='测试方法引用')
                           for key in ('DEC-02', 'PRE-01')])


class KnowledgeTest(unittest.TestCase):
    def setUp(self):
        clock = patch.object(lab, 'datetime', wraps=datetime)
        clock.start().now.return_value = AT
        self.addCleanup(clock.stop)

    def test_command_preview_and_replay_never_call(self):
        with patch('app.services.knowledge.__main__.snapshots', side_effect=sources), \
                patch.object(lab, 'request_model') as model, patch.object(lab, 'get_settings') as settings:
            for flags, mode in [([], 'preview'), (['--replay'], 'replay')]:
                with redirect_stdout(StringIO()) as out:
                    self.assertEqual(main(ARGS + flags), 0)
                report = json.loads(out.getvalue())
                self.assertEqual(report['mode'], mode)
                self.assertIsNone(report['independent'])
                self.assertEqual(report['loaded'][-1]['id'], 'DEC-02')
            for flags in [['--run'], ['--run-model', '--replay'], ['--run-model', '--topic', 'unknown']]:
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                    main(ARGS + flags)
            model.assert_not_called()
            settings.assert_not_called()

    def test_blind_call_uses_edited_rule_and_preserves_v2(self):
        data = sources()
        original = deepcopy(data)
        def run(root):
            return asyncio.run(lab.experiment(data, 'game', 'example', 'total', ('rotation_change',),
                                              run=True, root=root))
        with tempfile.TemporaryDirectory() as folder, patch.object(lab, 'get_settings'), \
                patch.object(lab, 'chat_settings'), patch.object(lab, 'request_model') as model:
            root = shutil.copytree(DEFAULT_ROOT, Path(folder) / 'knowledge')
            model.return_value = ChatResponse(reply=json.dumps(answer()), model='offline-test')
            before = run(root)
            path = root / 'decision/独立判断.md'
            marker = '测试反证条件：替补节奏证据'
            path.write_text(path.read_text().replace('## 怎么分析', '## 怎么分析\n\n' + marker), encoding='utf-8')
            modified = answer()
            modified['citations'][0]['quote'] = marker
            model.return_value = ChatResponse(reply=json.dumps(modified), model='offline-test')
            after = run(root)
            self.assertEqual(model.await_count, 2)
            _, messages, instructions = model.await_args.args
            self.assertNotIn(marker, model.await_args_list[0].args[2])
            self.assertIn(marker, instructions)
            self.assertIn('ANA-05', instructions)
            for forbidden in ('CAS-01', 'REV-01', 'DEC-01', 'PRE-02'):
                self.assertNotIn(forbidden, instructions)
            self.assertEqual(len(messages), 1)
            text = messages[0].content
            for forbidden in ('confidence_reason', '"side"', '"status"', '"probability"', 'home_score',
                              'away_score', '"spread"', '"basis"', '滚动误差仅', '需更新伤病'):
                self.assertNotIn(forbidden, text)
            self.assertEqual(json.loads(text), after['facts'])
            self.assertEqual(after['comparison'], 'different_status')
            self.assertEqual(after['v2']['status'], 'pass')
            self.assertEqual(after['independent']['side'], 'Over')
            self.assertNotEqual(before['input_sha256'], after['input_sha256'])
            self.assertNotEqual(before['loaded'][-1], after['loaded'][-1])
            self.assertEqual(before['v2'], after['v2'])
            self.assertEqual(before['facts'], after['facts'])
            self.assertEqual(original, data)

    def test_spread_and_answer_binding(self):
        facts, _, _ = prepare(sources(), 'game', 'example', 'spread', AT)
        self.assertEqual([o['point'] for o in facts['quote']['outcomes']], [-4, 4])
        route = load_route('spread')
        result = dict(answer(), market='spread', side=AWAY)
        result['citations'][1].update(id='PRE-02', quote=excerpt(route, 'PRE-02'))
        self.assertEqual(lab.validate_answer(json.dumps(result), facts, route)['side'], AWAY)
        for invalid in [dict(side='Over'), dict(event_id='other'), dict(market='total'), dict(book='other'),
                        dict(status='pass'), dict(status='recommend'), dict(evidence=' '), dict(extra='x'),
                        dict(citations=answer()['citations']), dict(citations=result['citations'] * 2)]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                lab.validate_answer(json.dumps(result | invalid), facts, route)
        facts['statistics']['estimate'] = None
        with self.assertRaises(ValueError):
            lab.validate_answer(json.dumps(result), facts, route)
        result.update(status='pass', side='Pass')
        lab.validate_answer(json.dumps(result), facts, route)
        result['citations'][0]['quote'] = '这句话不是本次知识正文'
        with self.assertRaises(ValueError):
            lab.validate_answer(json.dumps(result), facts, route)

    def test_invalid_snapshots_stop_before_request(self):
        for case in ('one_sided', 'duplicate', 'late', 'expired', 'future_quote', 'final', 'postponed',
                     'swapped', 'postseason', 'tip', 'missing_book', 'wrong_provider', 'collision'):
            data = sources()
            event = data['odds']['raw_events'][0]
            game = data['schedule']['games'][-1]
            quote = event['bookmakers'][0]['markets'][0]
            match case:
                case 'one_sided': quote['outcomes'].pop()
                case 'duplicate': event['bookmakers'] *= 2
                case 'late': data['schedule']['capture_completed_at'] = (AT + timedelta(microseconds=1)).isoformat()
                case 'expired': quote['last_update'] = (AT - timedelta(seconds=901)).isoformat()
                case 'future_quote': quote['last_update'] = (AT + timedelta(seconds=1)).isoformat()
                case 'final': game.update(home_score=119, away_score=98)
                case 'postponed': data['schedule']['postponements'] = [game]
                case 'swapped': game.update(home=AWAY, away=HOME)
                case 'postseason': game['postseason'] = True
                case 'tip': game['status'] = '2026-12-10T21:20:00Z'
                case 'missing_book': event['bookmakers'][0]['key'] = 'other'
                case 'wrong_provider': data['schedule']['provider'] = 'other'
                case 'collision': data['schedule']['games'].append(game)
            with self.subTest(case=case), patch.object(lab, 'request_model') as model:
                with self.assertRaises(ValueError):
                    asyncio.run(lab.experiment(data, 'game', 'example', 'total', run=True))
                model.assert_not_called()

    def test_no_future_scores_or_late_response(self):
        data = sources()
        before = prepare(data, 'game', 'example', 'total', AT)[0]
        data['schedule']['games'].append(dict(id=11, date='2026-12-11', home=HOME, away=AWAY,
                                              status='Final', home_score=200, away_score=77))
        self.assertEqual(before, prepare(data, 'game', 'example', 'total', AT)[0])
        with patch.object(lab, 'get_settings'), patch.object(lab, 'chat_settings'), \
                patch.object(lab, 'request_model') as model:
            lab.datetime.now.side_effect = [AT, AT, AT + timedelta(seconds=901)]
            model.return_value = ChatResponse(reply=json.dumps(answer()), model='offline-test')
            with self.assertRaisesRegex(ValueError, '过期'):
                asyncio.run(lab.experiment(data, 'game', 'example', 'total', run=True))
            model.assert_awaited_once()
