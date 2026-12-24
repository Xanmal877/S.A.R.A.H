import argparse
import asyncio
import io
import os
from contextlib import redirect_stderr
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch

import sarah_ctl
from modules.context import character_scope
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.identity_state.identity_state import active_character_id
from modules.tools.executor import ToolTimeout, executor
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry, validate_arguments

ARGS = {'interest': 'tea'}


class ToolTimeouts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.enterContext(patch.dict(registry._tools))
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    def hang_sync(self, interest=''):
        self.release.wait(5)
        return 'late'

    async def hang_async(self, interest=''):
        await asyncio.Event().wait()

    def approved(self):
        store = get_action_proposal_store('sarah')
        pid = store.propose('add_interest', ARGS)
        store.approve(pid)
        return store, pid

    def assert_interrupted(self, store, pid):
        self.assertEqual([p['id'] for p in store.list_interrupted()], [pid])
        entry = store.get(pid)
        self.assertFalse(entry.get('outcome'))
        self.assertNotEqual(entry['status'], 'failed')

    async def test_hanging_tools_time_out(self):
        for func in (self.hang_sync, self.hang_async):
            registry.register('hang', func)
            with self.assertRaises(ToolTimeout) as caught:
                await executor.execute('hang', timeout_s=0.05)
            self.assertEqual((caught.exception.tool, caught.exception.seconds), ('hang', 0.05))

    async def test_registry_timeout_and_per_call_override(self):
        async def slow():
            await asyncio.sleep(0.2)
            return 'done'

        registry.register('slow', slow, timeout_s=0.02)
        with self.assertRaises(ToolTimeout):
            await executor.execute('slow')
        self.assertEqual(await executor.execute('slow', timeout_s=5), 'done')

    async def test_default_bound_applies(self):
        registry.register('hang', self.hang_async)
        with patch('modules.tools.executor.DEFAULT_TIMEOUT_S', 0.02), self.assertRaises(ToolTimeout):
            await executor.execute('hang')

    async def test_tool_raising_its_own_timeout_is_a_definite_error(self):
        def fail():
            raise TimeoutError

        registry.register('fail', fail)
        self.assertEqual(await executor.execute('fail'), 'Error executing fail: TimeoutError')

    async def test_sync_tool_keeps_the_character_scope(self):
        registry.register('who', lambda: active_character_id.get())
        with character_scope('mira', None):
            self.assertEqual(await executor.execute('who'), 'mira')

    def test_model_cannot_set_the_bound(self):
        registry.register('open', lambda **kwargs: None)
        with self.assertRaises(TypeError):
            validate_arguments(registry.get_tool('open'), {'timeout_s': 1e9})

    async def test_ordinary_tool_reports_unknown_outcome(self):
        registry.register('send_notification', self.hang_async, timeout_s=0.02)
        result = await ToolOrchestrator(AsyncMock(), character_id='sarah')._execute_gated(
            'send_notification', {}, None)
        self.assertEqual(result, 'Error: send_notification did not finish within 0.02 s; '
                                 'its outcome is unknown and it may still be running.')

    async def test_approved_action_is_left_interrupted(self):
        registry.register('add_interest', self.hang_sync, timeout_s=0.02)
        store, pid = self.approved()
        gate = ToolOrchestrator(AsyncMock(), character_id='sarah')
        with character_scope('sarah', None):
            result = await gate._execute_gated('add_interest', ARGS, pid)
        self.assertIn('outcome is unknown', result)
        self.assert_interrupted(store, pid)

    async def test_command_line_run_is_left_interrupted(self):
        registry.register('add_interest', self.hang_async, timeout_s=0.02)
        store, pid = self.approved()
        err = io.StringIO()
        with patch('sarah_ctl.register_all_tools'), redirect_stderr(err), character_scope('sarah', None):
            code = await sarah_ctl._run(argparse.Namespace(character='sarah', proposal_id=pid))
        self.assertEqual(code, 2)
        self.assertIn('outcome is unknown', err.getvalue())
        self.assert_interrupted(store, pid)
