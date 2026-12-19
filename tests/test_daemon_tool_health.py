"""Fresh daemon imports; no model, capture, or actuator calls."""
import os
import subprocess
import sys
import tempfile
import unittest


class DaemonToolHealth(unittest.TestCase):
    def test_registry_dispatch_loss_and_recovery_with_healthy_reflection(self):
        script = '''
import asyncio, io, json, os, time
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
import main
from agents.baseAgent import BaseCharacter
from modules.tools.executor import executor
from modules.tools.tool_registry import registry
from modules.watchdog import Watchdog, _report_status, DEFAULT_HEARTBEAT_PATH

async def run():
    agent = Mock(character_id='sarah', characterName='Sarah', currentTask='fixture',
                 robotics_runtime=None, watchdog=Watchdog(heartbeat_interval_s=0))
    for name in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                 '_start_robotics', '_stop_robotics'):
        setattr(agent, name, AsyncMock())
    agent.stateMachine.StateMachineLogic = AsyncMock()
    scheduler = agent.stateMachine.reflection_scheduler
    scheduler.shutdown = AsyncMock()
    scheduler.get_diagnostics.return_value = dict(perception_status='ok', reflection_status='ok',
        reflection_task_in_flight=False, reflection_seconds_since_last=0)
    tools = registry.get_all_tools()
    original = tools.copy()
    assert 'list_active_goals' in original
    now = time.clock_gettime(time.CLOCK_BOOTTIME)
    calls, rows = [], []
    execute = executor.execute

    async def dispatch(name, **kwargs):
        assert name == 'tool_dispatch_check'
        calls.append(len(rows))
        if len(rows) == 3:
            return 'Error: private failure'
        if len(rows) == 4:
            raise RuntimeError('private failure')
        return await execute(name, **kwargs)

    async def tick(_):
        nonlocal now
        raw = Path(DEFAULT_HEARTBEAT_PATH).expanduser().read_text()
        record = json.loads(raw)
        output = io.StringIO()
        with redirect_stdout(output):
            rc = _report_status(os.getpid())
        assert 'private' not in raw + output.getvalue()
        assert record['reflection_status'] == 'ok'
        rows.append((record.get('tool_dispatch_status'), rc, output.getvalue()))
        if len(rows) == 6:
            raise asyncio.CancelledError
        now += 1 if len(rows) == 1 else 61
        if len(rows) == 2:
            tools.clear()
        if len(rows) == 3:
            tools.update(original)

    with patch('agents.baseAgent.save_mental_state'), patch('asyncio.sleep', tick), \\
            patch('time.clock_gettime', lambda clock: now), patch.object(executor, 'execute', dispatch):
        try:
            await BaseCharacter.Run(agent)
        except asyncio.CancelledError:
            pass
    print('dispatch ticks:', calls, 'outcomes:', [(s, rc) for s, rc, _ in rows])
    assert [s for s, _, _ in rows] == ['ok', 'ok', 'failed', 'failed', 'failed', 'ok']
    assert calls == [0, 3, 4, 5]
    for status, rc, text in rows:
        assert rc == (3 if status == 'failed' else 0), text
        assert 'tool_dispatch=' + status in text, text

asyncio.run(run())
'''
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run([sys.executable, '-B', '-c', script], timeout=12,
                                    env=dict(os.environ, HOME=home, SARAH_WATCHDOG='off'),
                                    capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        print(result.stdout.strip().splitlines()[-1])
