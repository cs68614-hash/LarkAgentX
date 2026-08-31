"""Offline tests for the webhook agent backend (HTTP mocked)."""
import json
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, __import__('pathlib').Path(__file__).resolve().parents[1].as_posix())

from larkx.agent.backend import NullBackend, WebhookBackend, get_backend
from larkx.agent.dispatcher import AgentDispatcher, build_xml_message


def _msg(**overrides):
    m = {
        'msg_id': '7666999999999999001',
        'msg_type': 4,
        'msg_type_name': 'TEXT',
        'from_id': '7314999000000000001',
        'chat_id': '7627124577683934408',
        'chat_type': 2,
        'chat_type_name': 'GROUP',
        'scope': 'chat',
        'anchor': 'topic-1',
        'at_me': True,
        'root_id': '',
        'parent_id': '',
        'cid': '',
        'position': 1,
        'create_time': 1785000000,
        'content': '方案看一下',
        'content_data': None,
        '_chat_name': '项目A群',
        '_sender_name': '张三',
    }
    m.update(overrides)
    return m


class TestGetBackend(unittest.TestCase):
    def test_claude_is_selected(self):
        from larkx.agent.backend import ClaudeCodeBackend
        fake = MagicMock(spec=ClaudeCodeBackend)
        fake.name = 'claude'
        with patch('larkx.agent.backend.ClaudeCodeBackend', return_value=fake) as cls:
            backend = get_backend('claude')
        cls.assert_called_once_with()
        self.assertIs(backend, fake)

    def test_none_is_null(self):
        self.assertIsInstance(get_backend('none'), NullBackend)

    def test_unknown_is_null(self):
        self.assertIsInstance(get_backend('nope'), NullBackend)

    def test_webhook_name(self):
        self.assertIsInstance(get_backend('webhook'), WebhookBackend)


class TestNullBackendKwargs(unittest.IsolatedAsyncioTestCase):
    async def test_none_accepts_dispatcher_kwargs(self):
        out = await NullBackend().run('k', '<message/>', chat_id='1', anchor='', msg={}, xml='')
        self.assertEqual(out, '')


class TestWebhookBackend(unittest.IsolatedAsyncioTestCase):
    async def test_posts_json_on_200(self):
        backend = WebhookBackend(url='https://hooks.example/lark', key='secret-key')
        msg = _msg()
        xml = build_xml_message(msg)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch('larkx.agent.backend.requests.post', return_value=mock_resp) as post:
            out = await backend.run('chat:topic-1', xml + '\n\ninstructions',
                                    chat_id=str(msg['chat_id']), anchor=msg['anchor'],
                                    msg=msg, xml=xml)
        self.assertEqual(out, '')
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://hooks.example/lark')
        self.assertEqual(kwargs['timeout'], 8)
        headers = kwargs['headers']
        self.assertEqual(headers['Content-Type'], 'application/json')
        self.assertEqual(headers['Authorization'], 'Bearer secret-key')
        self.assertEqual(headers['X-Automation-Key'], 'secret-key')
        body = json.loads(kwargs['data'].decode('utf-8'))
        self.assertEqual(body['chat_id'], '7627124577683934408')
        self.assertEqual(body['chat_name'], '项目A群')
        self.assertEqual(body['chat_type'], 'GROUP')
        self.assertEqual(body['anchor'], 'topic-1')
        self.assertEqual(body['sender_id'], '7314999000000000001')
        self.assertEqual(body['sender_name'], '张三')
        self.assertTrue(body['at_me'])
        from larkx.agent.dispatcher import _ts
        self.assertEqual(body['time'], _ts(msg))
        self.assertEqual(body['content'], '方案看一下')
        self.assertEqual(body['session_key'], 'chat:topic-1')
        self.assertEqual(body['xml'], xml)
        dumped = json.dumps(body)
        self.assertNotIn('secret-key', dumped)
        self.assertNotIn('cookie', dumped.lower())

    async def test_missing_url_or_key_no_post(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        with patch('larkx.agent.backend.requests.post', return_value=mock_resp) as post:
            self.assertEqual(await WebhookBackend(url='', key='k').run('s', 'p'), '')
            self.assertEqual(await WebhookBackend(url='https://x', key='').run('s', 'p'), '')
        post.assert_not_called()

    async def test_non_200_returns_empty(self):
        backend = WebhookBackend(url='https://hooks.example/lark', key='k')
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        with patch('larkx.agent.backend.requests.post', return_value=mock_resp):
            self.assertEqual(await backend.run('s', '<message></message>'), '')

    async def test_timeout_returns_empty(self):
        import requests as req
        backend = WebhookBackend(url='https://hooks.example/lark', key='k')
        with patch('larkx.agent.backend.requests.post', side_effect=req.Timeout('timed out')):
            self.assertEqual(await backend.run('s', '<message></message>'), '')

    async def test_network_error_returns_empty(self):
        import requests as req
        backend = WebhookBackend(url='https://hooks.example/lark', key='k')
        with patch('larkx.agent.backend.requests.post', side_effect=req.ConnectionError('down')):
            self.assertEqual(await backend.run('s', '<message></message>'), '')

    async def test_dispatcher_handle_message_posts_once(self):
        backend = WebhookBackend(url='https://hooks.example/lark', key='secret-key')
        replies = []

        async def reply_fn(chat_id, text, root_id=None):
            replies.append((chat_id, text, root_id))

        disp = AgentDispatcher(backend, reply_fn)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        msg = _msg()
        with patch('larkx.agent.backend.requests.post', return_value=mock_resp) as post:
            await disp.handle_message('7627124577683934408:topic-1', msg)
        self.assertEqual(replies, [])
        post.assert_called_once()
        body = json.loads(post.call_args.kwargs['data'].decode('utf-8'))
        self.assertEqual(body['xml'], build_xml_message(msg))
        self.assertEqual(body['session_key'], '7627124577683934408:topic-1')
        self.assertEqual(body['content'], '方案看一下')


class TestConfigWebhook(unittest.TestCase):
    def test_env_loads_webhook_fields(self):
        env = {
            'LARKX_WEBHOOK_URL': 'https://hooks.example/lark',
            'LARKX_WEBHOOK_KEY': 'from-env',
            'LARKX_AGENT_BACKEND': 'webhook',
        }
        with patch.dict(os.environ, env, clear=False):
            from larkx.config import load_config
            cfg = load_config()
        self.assertEqual(cfg['webhook_url'], 'https://hooks.example/lark')
        self.assertEqual(cfg['webhook_key'], 'from-env')
        self.assertEqual(cfg['agent_backend'], 'webhook')


if __name__ == '__main__':
    unittest.main()
