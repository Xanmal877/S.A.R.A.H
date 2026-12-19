import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from modules.watchdog import Watchdog, _report_status


class DiagnosticsRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_unavailable_or_partial_diagnostics_do_not_stop_or_misreport_core(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'beat'
        agent = Mock(character_id='sarah', characterName='fixture', currentTask='fixture',
                     robotics_runtime=None, watchdog=Watchdog(heartbeat_path=str(path), heartbeat_interval_s=0))
        for name in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                     '_start_robotics', '_stop_robotics'):
            setattr(agent, name, AsyncMock())
        agent.stateMachine.StateMachineLogic = AsyncMock()
        agent.stateMachine.scheduler_status = 'ok'
        scheduler = agent.stateMachine.reflection_scheduler
        scheduler.shutdown = AsyncMock()
        good = dict(perception_status='ok', reflection_status='ok',
                    reflection_task_in_flight=False, reflection_seconds_since_last=2)
        scheduler.get_diagnostics.side_effect = [good, RuntimeError('private'),
                                                 {'perception_status': 'ok'}, good]
        rows = []

        async def tick(_):
            data = json.loads(path.read_text())
            rows.append((_report_status(os.getpid()), data['scheduler_status'],
                         data.get('perception_status'), data.get('reflection_status')))
            self.assertEqual(data['tool_dispatch_status'], 'ok')
            self.assertNotIn('private', path.read_text())
            if len(rows) == 4:
                raise asyncio.CancelledError

        with patch.dict(os.environ, SARAH_WATCHDOG='off'), patch('agents.baseAgent.save_mental_state'), \
                patch('agents.baseAgent.probe_tool_dispatch', return_value='ok'), \
                patch('modules.watchdog.DEFAULT_HEARTBEAT_PATH', str(path)), \
                patch('asyncio.sleep', tick), self.assertRaises(asyncio.CancelledError):
            await BaseCharacter.Run(agent)
        healthy = (0, 'ok', 'ok', 'ok')
        degraded = (3, 'failed', None, None)
        self.assertEqual(rows, [healthy, degraded, degraded, healthy])
        self.assertEqual(agent.soul.mental_state.tick.call_count, 4)
        scheduler.shutdown.assert_awaited_once()
