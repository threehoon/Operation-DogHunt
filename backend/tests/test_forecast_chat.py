import _isolation  # noqa: F401

import unittest
from unittest.mock import patch

from app.core.config import Settings
from app.integrations.llm import ModelError, TextDelta
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.chat import service
from app.services.forecast.conversation import classify_turn, public_decisions, store_turn


def snapshot():
    return {'fetched_at': '2026-12-11T17:00:00Z', 'status': 'available', 'stale': False,
            'selection': {'event_id': 'ev', 'bookmaker_key': 'alpha'},
            'events': [{'id': 'ev', 'home_team': 'Boston Celtics', 'away_team': 'San Antonio Spurs',
                        'commence_time': '2026-12-11T18:00:00Z', 'bookmakers': [
                            {'key': 'alpha', 'title': 'Alpha', 'markets': [
                                {'key': 'spreads', 'updated_at': '2026-12-11T16:59:00Z', 'outcomes': [
                                    {'selection': 'Boston Celtics', 'point': -3.5, 'price': 1.91},
                                    {'selection': 'San Antonio Spurs', 'point': 3.5, 'price': 1.91}]},
                                {'key': 'totals', 'updated_at': '2026-12-11T16:59:00Z', 'outcomes': [
                                    {'selection': 'Over', 'point': 220.5, 'price': 1.91},
                                    {'selection': 'Under', 'point': 220.5, 'price': 1.91}]}]}]}]}


class PublicDecisionTests(unittest.TestCase):
    def test_explicit_model_decision_has_its_own_quote_and_evidence(self):
        text = '**让分**：推荐马刺 +3.5，把握：中。\n大小分：观望，倾向小 220.5'
        spread, total = public_decisions(snapshot(), text)
        self.assertEqual((spread['decision'], spread['side'], spread['line'], spread['confidence']),
                         ('recommend', 'away', 3.5, '中'))
        self.assertEqual((total['decision'], total['side'], total['basis']), ('lean', 'under', [text.splitlines()[1]]))
        self.assertIsNone(total['probability'])
        passed, = public_decisions(snapshot(), '让分：观望')
        self.assertEqual((passed['decision'], passed['side']), ('pass', None))

    def test_prose_cannot_leave_an_earlier_pick_in_force(self):
        for ending in ('最终结论：撤销让分推荐，这场观望。', '撤销上面的推荐，最终观望。', '不再考虑这场。'):
            with self.subTest(ending=ending):
                self.assertEqual(public_decisions(snapshot(), '让分：推荐客队 +3.5\n' + ending), [])

    def test_conflicting_or_unverified_picks_never_count_as_recommendations(self):
        data = snapshot()
        for text in ('让分：推荐马刺 -3.5', '让分：推荐客队 +3.5\n让分：观望', '大小分：推荐大 218',
                     '让分：不推荐马刺 +3.5', '如果让分：推荐马刺 +3.5', '```\n让分：推荐马刺 +3.5\n```'):
            with self.subTest(text=text):
                self.assertEqual(public_decisions(data, text), [])
        data['selection']['bookmaker_key'] = 'other'
        self.assertEqual(public_decisions(data, '让分：推荐马刺 +3.5'), [])
        data['events'] *= 2
        self.assertEqual(public_decisions(data, '让分：观望'), [])


class ProjectionTests(unittest.IsolatedAsyncioTestCase):
    def test_only_new_decisions_are_candidates(self):
        for question, expected in [('按选中的平台，分析这场的让分和大小分', 'analysis'), ('请重新判断', 'update'),
                                   ('深度分析', 'deep'), ('解释为什么推荐客队', 'explanation'),
                                   ('假设换成主场，再分析一下', 'hypothetical'), ('赛后复盘分析', 'postgame'),
                                   ('资料更新了吗？', 'other')]:
            self.assertEqual(classify_turn(question, followup=False), expected)
        self.assertEqual(classify_turn('分析这场', followup=True), 'update')

    def test_explicit_update_before_request_for_explanation(self):
        for query in ('重新判断让分并解释为什么', '请重新分析这场并解释原因', '这场根据伤停消息请给我最新判断', '这场现在还推荐吗？'):
            self.assertEqual(classify_turn(query, followup=True), 'update')
        self.assertEqual(classify_turn('不用重新判断，只解释理由', followup=True), 'explanation')
        self.assertEqual(public_decisions(snapshot(), '让分：首发未定，暂时撤销推荐。\n最终让分：观望')[0]['decision'], 'pass')

    async def test_opt_in_normal_failure_and_stream_disconnect(self):
        req = ChatRequest(messages=[dict(role='user', content='分析这场')], odds_selection=snapshot()['selection'])
        settings = Settings(_env_file=None, model_name='stub', model_api_key='test', model_base_url='http://localhost',
                            chat_agent_mode=False, forecast_archive=False)
        data = ('', '', {'memory_ids': ['private']}, None, snapshot())
        answer = ChatResponse(reply='让分：推荐客队 +3.5', model='actual-model')

        async def stream(*unused):
            yield TextDelta('部分文字')
            yield answer

        with patch.object(service, '_build', return_value=data), patch.object(service, '_finish'), \
                patch.object(service.applog, 'current_trace', return_value='abcdef012345'), \
                patch.object(service, 'request_model', return_value=answer) as model, \
                patch.object(service, 'stream_model', stream), patch('app.services.forecast.archive.archive_chat') as save:
            await service.chat(req, settings)
            save.assert_not_called()
            settings.forecast_archive = True
            await service.chat(req, settings)
            record = save.call_args.kwargs
            self.assertEqual((record['kind'], record['model'], record['judgments'][0]['side']),
                             ('analysis', 'actual-model', 'away'))
            self.assertNotIn('memory_ids', record['summary'])
            items = await service.prepare_stream(req, settings)
            self.assertIn('delta', await anext(items))
            await items.aclose()
            record = save.call_args.kwargs
            self.assertEqual((record['kind'], record['reply'], record['judgments']), ('incomplete', '', []))
            events = [s async for s in await service.prepare_stream(req, settings)]
            self.assertIn('event: done', events[-1])
            self.assertEqual(save.call_args.kwargs['outcome'], 'done')
            model.side_effect = ModelError('测试失败', 503)
            with self.assertRaises(ModelError):
                await service.chat(req, settings)
            self.assertEqual(save.call_args.kwargs['outcome'], 'error')
            model.side_effect = None
            save.side_effect = RuntimeError('不在日志中披露')
            with self.assertLogs('app.services.forecast.conversation') as logs:
                self.assertEqual((await service.chat(req, settings)).reply, answer.reply)
            self.assertNotIn('不在日志中披露', str(logs.output))
            self.assertEqual(save.call_count, 5)

    async def test_research_reference_only_preserves_public_ids(self):
        ref = dict(hypothesis_id='a'*64, approval_hash='b'*64, market='spread')
        with patch('app.services.forecast.archive.archive_chat') as save:
            await store_turn(request_id='turn', payload=snapshot(), summary={'research_refs': [dict(ref, body='private')]},
                             started_at='2026-12-11T17:00Z', ended_at='2026-12-11T17:01Z', outcome='done',
                             model='offline', reply='依据不够。\n最终让分：观望', kind='update')
            self.assertEqual(save.call_args.kwargs['summary']['research_refs'], [ref])
            self.assertEqual(save.call_args.kwargs['judgments'][0]['decision'], 'pass')

    async def test_no_storage_without_request_id_or_game(self):
        with patch('app.services.forecast.conversation.asyncio.to_thread') as worker:
            for trace, data in [(None, snapshot()), ('turn', {})]:
                await store_turn(request_id=trace, payload=data, summary={}, model='offline', reply='未交付',
                                 started_at='2026-12-11T17:00Z', ended_at='2026-12-11T17:01Z',
                                 outcome='disconnected', kind='analysis')
            worker.assert_not_called()
