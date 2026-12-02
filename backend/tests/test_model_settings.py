"""Model settings and provider adapters, with temporary storage and simulated upstreams."""

import _isolation  # noqa: F401
import json
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app.core.config import Settings, get_settings
from app.integrations.llm import ModelError, request_model
from app.main import create_app
from app.schemas.chat import ChatMessage, ChatResponse

CLIENT = httpx.AsyncClient
KEY = 'fixture-key-that-must-stay-private'
PROFILE = dict(action='save', label='Fixture', provider='custom', base_url='https://provider.example/v1/',
               protocol='chat_completions', model='fixture-model', api_key=KEY)
ROUTE = '/api/v1/model/settings'
ORIGIN = {'Origin': 'http://127.0.0.1:5173'}


class ModelSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'settings.json'
        self.config = Settings(_env_file=None, environment='development', model_profiles_path=self.path,
                               model_name='fallback', model_base_url='https://relay.example',
                               model_api_key='fallback-fixture-key', model_extra_headers='{"x-relay":"fixture-header"}')
        self.app = create_app()
        self.app.dependency_overrides[get_settings] = lambda: self.config
        self.client = await self.enterAsyncContext(CLIENT(
            transport=httpx.ASGITransport(app=self.app, client=('127.0.0.1', 9999)),
            base_url='http://127.0.0.1:8000',
        ))

    async def change(self, payload):
        return await self.client.post(ROUTE, json=payload, headers=ORIGIN)

    async def test_saved_profile_routes_chat_and_can_revert(self):
        before = await self.client.get(ROUTE)
        self.assertEqual(before.status_code, 200)
        self.assertEqual(before.json()['fallback']['model'], 'fallback')
        saved = await self.change(PROFILE)
        self.assertEqual(saved.status_code, 200)
        profile_id = saved.json()['active_id']
        self.assertEqual(saved.json()['profiles'][0]['base_url'], 'https://provider.example/v1')
        self.assertNotIn(KEY, saved.text)
        self.assertNotIn(KEY, (await self.client.get(ROUTE)).text)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual((await self.client.get('/api/v1/model')).json()['model'], 'fixture-model')
        data = {'messages': [{'role': 'user', 'content': 'hello'}]}
        upstream = AsyncMock(return_value=ChatResponse(reply='OK', model='fixture-model'))
        with patch('app.services.chat.service.request_model', upstream):
            self.assertEqual((await self.client.post('/api/v1/chat', json=data)).json()['reply'], 'OK')
        effective = upstream.call_args.args[0]
        self.assertEqual(effective.model_api_key.get_secret_value(), KEY)
        self.assertEqual(effective.model_extra_headers.get_secret_value(), '{}')
        self.assertEqual(effective.model_protocol, 'chat_completions')
        reset = await self.change({'action': 'activate', 'id': None})
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(reset.json()['profiles'][0]['id'], profile_id)
        self.assertEqual((await self.client.get('/api/v1/model')).json()['model'], 'fallback')

    async def test_provider_change_requires_new_key_and_validation_hides_secret(self):
        saved = await self.change(PROFILE)
        self.assertEqual(saved.status_code, 200)
        profile_id = saved.json()['active_id']
        edit = {**PROFILE, 'id': profile_id, 'model': 'edited', 'api_key': ''}
        self.assertEqual((await self.change(edit)).status_code, 200)
        refusal = await self.change({**edit, 'base_url': 'https://different.example'})
        self.assertEqual(refusal.status_code, 422)
        bad = await self.change({**PROFILE, 'api_key': [KEY]})
        self.assertEqual(bad.status_code, 422)
        self.assertNotIn(KEY, bad.text)
        status = await self.client.get(ROUTE)
        self.assertEqual(status.json()['profiles'][0]['model'], 'edited')
        gone = await self.change({'action': 'delete', 'id': profile_id})
        self.assertEqual(gone.json()['profiles'], [])
        self.assertIsNone(gone.json()['active_id'])

    async def test_local_origin_and_production_gate(self):
        for headers in ({}, {**ORIGIN, 'Host': 'foreign.example'}, {'Origin': 'https://foreign.example'},
                        {**ORIGIN, 'Sec-Fetch-Site': 'cross-site'}):
            self.assertEqual((await self.client.post(ROUTE, json=PROFILE, headers=headers)).status_code, 403)
        async with CLIENT(transport=httpx.ASGITransport(app=self.app, client=('192.0.2.15', 9999)),
                          base_url='http://127.0.0.1:8000') as remote:
            self.assertEqual((await remote.get(ROUTE)).status_code, 403)
        self.config.environment = 'production'
        self.assertEqual((await self.client.get(ROUTE)).status_code, 403)
        self.assertFalse(self.path.exists())


    async def test_damaged_model_settings_keep_backend_default_available(self):
        self.path.write_text('{damaged', encoding='utf-8')
        self.assertEqual((await self.client.get(ROUTE)).status_code, 503)
        self.assertEqual((await self.client.get('/api/v1/model')).json()['model'], 'fallback')
        data = {'messages': [{'role': 'user', 'content': 'hello'}]}
        upstream = AsyncMock(return_value=ChatResponse(reply='OK', model='fallback'))
        with patch('app.services.chat.service.request_model', upstream):
            self.assertEqual((await self.client.post('/api/v1/chat', json=data)).json()['model'], 'fallback')
        self.assertEqual(upstream.call_args.args[0].model_name, 'fallback')
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{damaged')


class ProviderProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def call(self, protocol, handler):
        config = Settings(_env_file=None, model_base_url='https://provider.example/v1', model_api_key=KEY,
                          model_name='fixture-model', model_protocol=protocol, model_max_output_tokens=1024)
        with patch('app.integrations.llm.httpx.AsyncClient', side_effect=lambda **kwargs: CLIENT(
            transport=httpx.MockTransport(handler), **kwargs,
        )):
            return await request_model(config, [ChatMessage(role='user', content='hello')], 'system prompt')

    async def test_chat_completions_sse_checks_finish_reason(self):
        for reason in ('stop', 'length'):
            with self.subTest(reason=reason):
                def handler(request):
                    self.assertEqual(request.url.path, '/v1/chat/completions')
                    self.assertEqual(request.headers['Authorization'], f'Bearer {KEY}')
                    payload = json.loads(request.content)
                    self.assertEqual(payload['messages'][0], {'role': 'system', 'content': 'system prompt'})
                    events = [dict(choices=[dict(delta={'content': 'ok'}, finish_reason=None)]),
                              dict(choices=[dict(delta={}, finish_reason=reason)],
                                   usage={'prompt_tokens': 8, 'completion_tokens': 1})]
                    body = ''.join(f'data: {json.dumps(event)}\n\n' for event in events) + 'data: [DONE]\n\n'
                    return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, text=body)
                if reason == 'stop':
                    result = await self.call('chat_completions', handler)
                    self.assertEqual(result.reply, 'ok')
                    self.assertEqual(result.usage.input_tokens, 8)
                else:
                    with self.assertRaises(ModelError):
                        await self.call('chat_completions', handler)

    async def test_chat_completions_requires_done_after_finish_reason(self):
        event = {'choices': [{'delta': {'content': 'partial'}, 'finish_reason': 'stop'}]}
        def handler(_request):
            return httpx.Response(200, headers={'Content-Type': 'text/event-stream'},
                                  text=f'data: {json.dumps(event)}\n\n')
        with self.assertRaises(ModelError):
            await self.call('chat_completions', handler)

    async def test_anthropic_messages_sse_checks_message_stop(self):
        def handler(request):
            self.assertEqual(request.url.path, '/v1/messages')
            self.assertEqual(request.headers['x-api-key'], KEY)
            self.assertEqual(request.headers['anthropic-version'], '2023-06-01')
            self.assertNotIn('authorization', request.headers)
            payload = json.loads(request.content)
            self.assertEqual(payload['system'], 'system prompt')
            self.assertEqual(payload['max_tokens'], 1024)
            events = [dict(type='message_start', message={'usage': {'input_tokens': 8, 'output_tokens': 0}}),
                      dict(type='content_block_delta', delta={'type': 'text_delta', 'text': 'ok'}),
                      dict(type='message_delta', delta={'stop_reason': 'end_turn'}, usage={'output_tokens': 1}),
                      dict(type='message_stop')]
            body = ''.join(f'data: {json.dumps(event)}\n\n' for event in events)
            return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, text=body)
        result = await self.call('anthropic_messages', handler)
        self.assertEqual(result.reply, 'ok')
        self.assertEqual(result.usage.output_tokens, 1)
