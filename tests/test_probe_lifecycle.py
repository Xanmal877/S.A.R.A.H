import asyncio
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from modules.tools.executor import executor, tool_dispatch_check
from modules.tools.tool_registry import registry
from modules.watchdog import Watchdog


class ProbeLifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SARAH_WATCHDOG='off'))
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        registry.register('tool_dispatch_check', tool_dispatch_check, 'fixture')
        self.save = self.enterContext(patch('agents.baseAgent.save_mental_state'))
        self.dispatch = self.enterContext(patch.object(executor, 'execute'))
        self.agent = Mock(character_id='sarah', characterName='fixture', currentTask='test',
                          robotics_runtime=None, watchdog=Watchdog(heartbeat_path=None))
        for name in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                     '_start_robotics', '_stop_robotics'):
            setattr(self.agent, name, AsyncMock())
        self.agent.stateMachine.StateMachineLogic = AsyncMock()
        self.agent.stateMachine.reflection_scheduler = None
        self.rows = []
        self.agent.watchdog.kick = lambda row: self.rows.append(row['tool_dispatch_status'])

    async def ticks(self, clocks):
        async def after_tick(_):
            if len(self.rows) == len(clocks):
                raise asyncio.CancelledError

        with patch('agents.baseAgent.time', clock_gettime=Mock(side_effect=clocks)), \
                patch('asyncio.sleep', after_tick), self.assertRaises(asyncio.CancelledError):
            await BaseCharacter.Run(self.agent)
        print('ticks:', self.rows, 'dispatches:', self.dispatch.await_count)
        self.assertEqual(self.rows, ['failed', 'failed', 'ok'])
        self.assertEqual(self.agent.soul.mental_state.tick.call_count, 3)
        self.save.assert_called_once()

    async def test_probe_cancellation_keeps_tick_and_cooldown(self):
        self.dispatch.side_effect = [asyncio.CancelledError(), True]
        await self.ticks([100, 101, 160])
        self.assertEqual(self.dispatch.await_count, 2)

    async def test_clock_failure_skips_probe_without_stopping_ticks(self):
        self.dispatch.return_value = True
        await self.ticks([OSError('clock'), OSError('clock'), 100])
        self.dispatch.assert_awaited_once()

    async def test_daemon_cancellation_during_probe_still_stops_and_saves(self):
        entered, stopped = asyncio.Event(), asyncio.Event()

        async def pending(_):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        self.dispatch.side_effect = pending
        async with asyncio.timeout(2):
            daemon = asyncio.create_task(BaseCharacter.Run(self.agent))
            await entered.wait()
            daemon.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await daemon
        self.assertTrue(stopped.is_set())
        self.assertEqual(self.rows, [])
        self.save.assert_called_once()
