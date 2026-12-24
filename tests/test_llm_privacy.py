import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import unittest
from unittest.mock import patch

from modules.llmClient import LLMClient


@contextmanager
def reasoning_fixture():
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            calls.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            if self.path == '/redirect/api/generate':
                self.send_response(307)
                self.send_header('Location', '/should-not-receive')
                self.end_headers()
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"response":"fixture answer","choices":[{"message":{"content":"fixture answer"}}]}')

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}', calls
        finally:
            server.shutdown()
            thread.join(timeout=2)


class LocalInferenceTests(unittest.TestCase):
    def test_local_text_and_vision_ignore_ambient_proxy(self):
        with reasoning_fixture() as (base, calls), reasoning_fixture() as (proxy, proxied):
            with patch.dict(os.environ, {'HTTP_PROXY': proxy, 'http_proxy': proxy, 'NO_PROXY': '', 'no_proxy': ''}):
                ollama = LLMClient(base, 'fixture')
                compat = LLMClient(base, 'fixture', api_type='openai')
                self.assertEqual(asyncio.run(ollama.generate_decision('fixture request')), 'fixture answer')
                self.assertEqual(asyncio.run(ollama.describe_image('Zml4dHVyZQ==', 'fixture image')), 'fixture answer')
                self.assertEqual(asyncio.run(compat.generate_response('fixture request')), 'fixture answer')
            self.assertEqual([path for path, _ in calls], ['/api/generate', '/api/generate', '/v1/chat/completions'])
            self.assertEqual(calls[1][1]['images'], ['Zml4dHVyZQ=='])
            self.assertEqual(proxied, [])

    def test_cloud_model_reasons_through_local_daemon_but_never_sees_images(self):
        with reasoning_fixture() as (base, calls):
            client = LLMClient(base, 'fixture:CLOUD')
            self.assertEqual(asyncio.run(client.generate_decision('fixture request')), 'fixture answer')
            with self.assertRaisesRegex(RuntimeError, 'not local'):
                asyncio.run(client.describe_image('Zml4dHVyZQ==', 'fixture image'))
            self.assertEqual([path for path, _ in calls], ['/api/generate'])
            self.assertNotIn('images', calls[0][1])

    def test_nonlocal_or_invalid_endpoint_never_connects(self):
        for base in ('http://192.0.2.1:11434', 'http://127.0.0.1:abc', 'http://127.0.0.1?query=1'):
            with self.subTest(base=base), patch('socket.socket.connect') as connect:
                answer = asyncio.run(LLMClient(base, 'fixture').generate_decision('fixture request'))
                connect.assert_not_called()
                self.assertIn('local-only', answer)

    def test_redirect_never_receives_payload(self):
        with reasoning_fixture() as (base, calls):
            reply = asyncio.run(LLMClient(base + '/redirect', 'fixture').generate_decision('fixture request'))
            self.assertIn('redirect refused', reply)
            self.assertEqual([path for path, _ in calls], ['/redirect/api/generate'])
