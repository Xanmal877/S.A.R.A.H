import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.action_proposals.action_proposal_tools import list_pending_actions
from modules.context import character_scope
from modules.tools.executor import executor
from modules.tools.tool_orchestrator import ToolOrchestrator

ARGS = {'interest': 'tea'}
REPO = Path(__file__).resolve().parents[1]


class InterruptedActions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.store = get_action_proposal_store('sarah')

    def approved(self):
        pid = self.store.propose('add_interest', ARGS)
        self.store.approve(pid)
        return pid

    def crash(self):
        pid = self.approved()
        code = ('import os, sys; from modules.soul.action_proposals import get_action_proposal_store as g\n'
                'r = g("sarah").validate_and_consume(sys.argv[1], "add_interest", {"interest": "tea"})\n'
                'os._exit(0 if "error" not in r else 1)')
        subprocess.run([sys.executable, '-B', '-c', code, pid], cwd=REPO, timeout=8, check=True)
        return pid

    def ctl(self, *args):
        return subprocess.run([sys.executable, '-B', 'sarah_ctl.py', *args], cwd=REPO, timeout=20,
                              capture_output=True, text=True)

    def test_running_and_finished_actions_are_not_interrupted(self):
        pid = self.approved()
        self.assertNotIn('error', self.store.validate_and_consume(pid, 'add_interest', ARGS))
        self.assertEqual(self.store.list_interrupted(), [])
        self.assertIsNone(self.store.resolve(pid, success=True))
        self.store.record_outcome(pid, '', True)
        self.assertEqual(self.store.list_interrupted(), [])

    def test_crash_is_reported_and_blocks_a_blind_repeat_until_resolved(self):
        pid = self.crash()
        self.assertEqual([p['id'] for p in self.store.list_interrupted()], [pid])
        with character_scope('sarah', None):
            self.assertIn(pid, list_pending_actions())
            self.assertIn('outcome unknown', list_pending_actions())
        again = self.approved()
        self.assertIn(pid, self.store.validate_and_consume(again, 'add_interest', ARGS)['error'])
        self.assertEqual(self.store.get(again)['status'], 'approved')
        other = self.store.propose('add_interest', {'interest': 'chess'})
        self.store.approve(other)
        self.assertNotIn('error', self.store.validate_and_consume(other, 'add_interest', {'interest': 'chess'}))
        self.assertEqual(self.store.resolve(pid, success=False, note='checked')['status'], 'failed')
        self.assertIsNone(self.store.resolve(pid, success=True))
        self.assertNotIn('error', self.store.validate_and_consume(again, 'add_interest', ARGS))

    def test_operator_resolves_from_the_command_line(self):
        pid = self.crash()
        listed = self.ctl('pending')
        self.assertIn(pid, listed.stdout)
        self.assertIn('outcome unknown', listed.stdout)
        done = self.ctl('resolve', pid, 'succeeded', '--note', 'saw it happen')
        self.assertEqual(done.returncode, 0, done.stderr)
        entry = self.store.get(pid)
        self.assertEqual(entry['status'], 'executed')
        self.assertIn('saw it happen', entry['outcome'])
        self.assertEqual(self.store.list_interrupted(), [])
        self.assertEqual(self.ctl('resolve', pid, 'failed').returncode, 1)

    async def test_cancelled_run_is_unknown_while_the_process_lives(self):
        pid = self.approved()
        gate = ToolOrchestrator(AsyncMock(), character_id='sarah')
        with patch.object(executor, 'execute', AsyncMock(side_effect=asyncio.CancelledError)):
            with self.assertRaises(asyncio.CancelledError), character_scope('sarah', None):
                await gate._execute_gated('add_interest', ARGS, pid)
        self.assertEqual([p['id'] for p in self.store.list_interrupted()], [pid])
