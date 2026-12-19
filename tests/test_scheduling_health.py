import asyncio
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from mainAgent import SarahStateMachine
from modules.watchdog import Watchdog, _report_status


class SchedulingHealth(unittest.IsolatedAsyncioTestCase):
    async def test_scheduling_failure_visible_until_next_successful_check(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'beat'
        agent = Mock(character_id='sarah', characterName='fixture', currentTask='fixture',
                     isProcessingState=False, robotics_runtime=None,
                     watchdog=Watchdog(heartbeat_path=str(path), heartbeat_interval_s=0))
        for name in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                     '_start_robotics', '_stop_robotics'):
            setattr(agent, name, AsyncMock())
        machine = agent.stateMachine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent = agent
        scheduler = machine.reflection_scheduler = Mock(shutdown=AsyncMock())
        scheduler.maybe_perceive = AsyncMock(side_effect=[False, RuntimeError('fixture fault'), False])
        scheduler.maybe_reflect = AsyncMock(return_value=False)
        scheduler.get_diagnostics.return_value = dict(perception_status='ok', reflection_status='ok',
            reflection_task_in_flight=False, reflection_seconds_since_last=1)
        rows = []

        async def tick(_):
            record = json.loads(path.read_text())
            with redirect_stdout(io.StringIO()):
                status = _report_status(os.getpid())
            rows.append((record.get('scheduler_status'), status))
            agent.isProcessingState = len(rows) == 2
            if len(rows) == 4:
                raise asyncio.CancelledError

        with patch.dict(os.environ, SARAH_WATCHDOG='off'), patch('agents.baseAgent.save_mental_state'), \
                patch('agents.baseAgent.probe_tool_dispatch', return_value='ok'), \
                patch('modules.watchdog.DEFAULT_HEARTBEAT_PATH', str(path)), \
                patch('asyncio.sleep', tick), self.assertRaises(asyncio.CancelledError):
            await BaseCharacter.Run(agent)
        print('scheduler / status:', rows)
        self.assertEqual(scheduler.maybe_perceive.await_count, 3)
        self.assertEqual(scheduler.maybe_reflect.await_count, 2)
        self.assertEqual(rows, [('ok', 0), ('failed', 3), ('failed', 3), ('ok', 0)])
