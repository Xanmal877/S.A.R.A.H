import asyncio
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from modules.health import RuntimeHealth
from modules.llmClient import LLMClient


@contextmanager
def backend(body, status=200):
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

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


class RuntimeHealthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))

    async def check(self, client, **kwargs):
        health = RuntimeHealth(client, 'audit')
        self.assertEqual(health.status, {})
        health.poll(**kwargs)
        await health._task
        return health.status

    async def test_model_is_ok_only_when_the_local_backend_lists_it(self):
        with backend({'models': [{'name': 'one:9b'}, {'name': 'two:latest'}]}) as (base, calls):
            for model, expected in [('one:9b', 'ok'), ('two', 'ok'), ('one', 'missing'), ('three:9b', 'missing')]:
                with self.subTest(model=model):
                    status = await self.check(LLMClient(base, model))
                    self.assertEqual(status, {'storage_status': 'ok', 'model_status': expected})
            self.assertEqual(set(calls), {'/api/tags'})
        with backend({'data': [{'id': 'anything.gguf'}]}) as (base, calls):
            self.assertEqual((await self.check(LLMClient(base, 'x', api_type='openai')))['model_status'], 'ok')
            self.assertEqual(calls, ['/v1/models'])

    async def test_cloud_down_and_broken_backends_are_told_apart(self):
        with patch('socket.socket.connect') as connect:
            remote = LLMClient('http://192.0.2.1:11434', 'x:cloud')
            self.assertEqual((await self.check(remote))['model_status'], 'blocked')
            connect.assert_not_called()
        self.assertEqual((await self.check(LLMClient('http://127.0.0.1:9', 'x')))['model_status'], 'failed')
        for body, status in [({'models': 'private'}, 200), ([], 200), ({}, 500)]:
            with self.subTest(body=body), backend(body, status) as (base, _):
                self.assertEqual((await self.check(LLMClient(base, 'x')))['model_status'], 'failed')

    async def test_model_is_not_needed_when_reasoning_is_off(self):
        with patch('socket.socket.connect') as connect:
            status = await self.check(LLMClient('http://127.0.0.1:9', 'x'), reasoning=False)
            connect.assert_not_called()
        self.assertEqual(status, {'storage_status': 'ok', 'model_status': 'disabled'})

    async def test_storage_failure_and_recovery(self):
        client = LLMClient('http://192.0.2.1:11434', 'x:cloud')
        with patch('os.replace', side_effect=OSError('disk full')):
            self.assertEqual((await self.check(client))['storage_status'], 'failed')
        self.assertEqual((await self.check(client))['storage_status'], 'ok')
        self.assertEqual([p.name for p in (self.root / 'state' / 'audit').iterdir()], ['.health.json'])

    async def test_a_stuck_check_is_a_failure_and_never_overlaps(self):
        release = threading.Event()
        self.addCleanup(release.set)
        health = RuntimeHealth(LLMClient('http://192.0.2.1:11434', 'x:cloud'), 'audit')
        with patch('modules.health._storage_status', side_effect=lambda _: release.wait(5) and 'ok') as storage:
            health.poll()
            await asyncio.sleep(0.05)
            health.poll()
            self.assertEqual(health.status, {})
            with patch('modules.health.STUCK_AFTER_S', 0):
                health.poll()
            self.assertEqual(health.status, {'storage_status': 'failed', 'model_status': 'failed'})
            self.assertEqual(storage.call_count, 1)
            release.set()
            await health._task
        self.assertEqual(health.status, {'storage_status': 'ok', 'model_status': 'blocked'})
        await health.stop()

    def test_status_command_names_the_problem(self):
        import contextlib
        import io
        from modules import watchdog
        for model, rc in [('ok', 0), ('disabled', 0), ('unknown', 0), ('blocked', 3), ('missing', 3), ('failed', 3)]:
            with self.subTest(model=model), patch.object(
                    watchdog, '_recent_heartbeat', return_value={'model_status': model, 'storage_status': 'ok'}):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(watchdog._report_status(1), rc)
                self.assertIn('model=' + model, out.getvalue())
                self.assertIn('storage=ok', out.getvalue())
