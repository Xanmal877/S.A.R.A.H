import asyncio
import io
import os
from contextlib import redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from modules import operator_stop
from modules.context import character_scope
from modules.reflection.scheduler import ReflectionScheduler
from modules.soul.action_proposals import get_action_proposal_store
from modules.tools.executor import executor, probe_tool_dispatch
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry
from modules.watchdog import Watchdog, _report_status

ARGS = {'interest': 'tea'}
REPO = Path(__file__).resolve().parents[1]


class OperatorStop(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.enterContext(patch.dict(registry._tools))
        self.calls = []
        registry.register('stop_probe', lambda: self.calls.append(1) or 'ran')

    def approved(self):
        store = get_action_proposal_store('sarah')
        pid = store.propose('add_interest', ARGS)
        store.approve(pid)
        return store, pid

    def ctl(self, *args):
        return subprocess.run([sys.executable, '-B', 'sarah_ctl.py', *args], cwd=REPO, timeout=20,
                              capture_output=True, text=True)

    async def test_executor_refuses_and_resume_restores(self):
        register_all_tools()
        operator_stop.stop('maintenance')
        self.assertEqual(await executor.execute('stop_probe'),
                         'Stopped by operator: maintenance. Nothing was run.')
        self.assertEqual(await probe_tool_dispatch(), 'ok')
        self.assertEqual(self.calls, [])
        self.assertEqual(os.stat(self.root / 'operator_stop.json').st_mode & 0o777, 0o600)
        operator_stop.resume()
        self.assertEqual(await executor.execute('stop_probe'), 'ran')

    def test_unreadable_record_means_stopped(self):
        path = self.root / 'operator_stop.json'
        for content in ('{', '[]', '{}'):
            path.write_text(content)
            self.assertTrue(operator_stop.is_stopped(), content)
        path.unlink()
        path.mkdir()
        self.assertTrue(operator_stop.is_stopped())
        path.rmdir()
        self.assertFalse(operator_stop.is_stopped())

    def test_latch_survives_a_fresh_process(self):
        operator_stop.stop('reboot')
        code = 'from modules import operator_stop as s; raise SystemExit(0 if s.is_stopped() else 1)'
        subprocess.run([sys.executable, '-B', '-c', code], cwd=REPO, timeout=8, check=True)

    async def test_orchestrator_stops_without_model_call_or_spending_approval(self):
        register_all_tools()
        store, pid = self.approved()
        llm = AsyncMock()
        gate = ToolOrchestrator(llm, character_id='sarah')
        operator_stop.stop('halt')
        self.assertTrue((await gate.process_request('x')).startswith(operator_stop.PREFIX))
        llm.generate_decision.assert_not_awaited()
        with character_scope('sarah', None):
            result = await gate._execute_gated('add_interest', ARGS, pid)
        self.assertTrue(result.startswith(operator_stop.PREFIX))
        self.assertEqual(store.get(pid)['status'], 'approved')

    async def test_stop_during_model_call_blocks_the_tool(self):
        async def decide(_):
            operator_stop.stop('halt')
            return '{"tool": "stop_probe", "args": {}}'

        llm = AsyncMock()
        llm.generate_decision.side_effect = decide
        result = await ToolOrchestrator(llm, character_id='sarah').process_request('x')
        self.assertTrue(result.startswith(operator_stop.PREFIX))
        self.assertEqual(self.calls, [])

    def test_command_line_stop_run_and_resume(self):
        store, pid = self.approved()
        self.assertEqual(self.ctl('stop-status').stdout.strip(), 'running')
        self.assertIn('"reason": "drill"', self.ctl('stop', '--reason', 'drill').stdout)
        refused = self.ctl('run', pid)
        self.assertEqual(refused.returncode, 1)
        self.assertIn('Stopped by operator: drill', refused.stderr)
        self.assertEqual(store.get(pid)['status'], 'approved')
        self.assertEqual(self.ctl('resume').stdout.strip(), 'running')
        done = self.ctl('run', pid)
        self.assertEqual(done.returncode, 0, done.stderr)

    async def test_scheduler_cancels_in_flight_reflection(self):
        cancelled = asyncio.Event()

        async def reflect():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        scheduler = ReflectionScheduler(AsyncMock(return_value=True), reflect,
                                        perception_interval_s=float('inf'), reflection_interval_s=0)
        self.assertTrue(await scheduler.maybe_reflect())
        await asyncio.sleep(0)
        operator_stop.stop('halt')
        self.assertFalse(await scheduler.maybe_perceive())
        self.assertTrue(cancelled.is_set())
        self.assertFalse(scheduler.should_reflect())
        self.assertFalse(await scheduler.maybe_reflect())
        self.assertEqual(scheduler.get_diagnostics()['reflection_status'], 'stopped')
        operator_stop.resume()
        self.assertEqual(scheduler.get_diagnostics()['reflection_status'], 'stopped')
        self.assertTrue(scheduler.should_reflect())

    def test_status_line_reports_the_stop_without_failing(self):
        path = str(self.root / 'heartbeat.json')
        guard = Watchdog(heartbeat_path=path)
        guard.kick({'character': 'sarah', 'operator_stop': False})
        guard.kick({'character': 'sarah', 'operator_stop': 'drill', 'reflection_status': 'stopped'})
        out = io.StringIO()
        with patch('modules.watchdog.DEFAULT_HEARTBEAT_PATH', path), redirect_stdout(out):
            self.assertEqual(_report_status(os.getpid()), 0)
        self.assertIn('stopped by operator: drill', out.getvalue())
        self.assertIn('reflection=stopped', out.getvalue())
