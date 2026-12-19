import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from modules.watchdog import Watchdog, recent_core_tick


class WatchdogLifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / 'heartbeat.json')
        self.exit = Mock()
        self.now = 0.0
        self.guard = Watchdog(heartbeat_path=self.path, timeout_s=60,
                              dump_path=str(Path(tmp.name) / 'dump'),
                              incident_path=str(Path(tmp.name) / 'incident'),
                              exit_fn=self.exit, clock_fn=lambda: self.now,
                              poll_slice_s=120)
        self.addCleanup(self.guard.disarm)

    def test_disarm_between_deadline_check_and_fire_wins(self):
        self.guard.arm()
        self.now = 61
        self.guard.disarm()
        self.guard._fire()
        self.exit.assert_not_called()
        self.assertFalse(self.guard.fired)

    def test_kick_between_deadline_check_and_fire_keeps_waiter(self):
        self.guard.arm()
        self.now = 61
        self.guard.kick()
        self.assertFalse(self.guard._fire())
        self.exit.assert_not_called()
        self.now = 122
        self.assertTrue(self.guard._fire())
        self.exit.assert_called_once_with(75)

    async def test_opt_out_keeps_actual_loop_tick_without_exit_thread(self):
        agent = Mock(character_id='sarah', characterName='Sarah', currentTask='fixture',
                     robotics_runtime=None, watchdog=Watchdog(heartbeat_path=self.path,
                                                            exit_fn=self.exit))
        for fn in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                   '_start_robotics', '_stop_robotics'):
            setattr(agent, fn, AsyncMock())
        agent.stateMachine.reflection_scheduler = None
        seen = []

        async def step():
            seen.append((agent.watchdog.armed, Path(self.path).exists()))
            if len(seen) == 2:
                raise asyncio.CancelledError

        agent.stateMachine.StateMachineLogic = step
        with patch.dict(os.environ, SARAH_WATCHDOG='off'), \
                patch('agents.baseAgent.save_mental_state') as save, \
                patch('agents.baseAgent.asyncio.sleep', new_callable=AsyncMock):
            with self.assertRaises(asyncio.CancelledError):
                await BaseCharacter.Run(agent)
        self.assertEqual(seen, [(False, False), (False, True)])
        self.assertTrue(recent_core_tick(os.getpid(), self.path))
        save.assert_called_once_with(agent.soul.mental_state, 'sarah')
        self.exit.assert_not_called()
