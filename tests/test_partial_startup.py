import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from modules.avatar import get_bridge
from modules.hive import HiveCore, HiveServer


class StartupRollback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.agent = agent = object.__new__(BaseCharacter)
        agent.character_id = agent.characterName = 'fixture'
        agent._start_llm_server = AsyncMock()
        agent.personalityModule = agent.watchdog = Mock()
        agent.soul = agent.character = Mock()
        agent.stateMachine = Mock(reflection_scheduler=None)
        agent.stateMachine.StateMachineLogic = AsyncMock(side_effect=asyncio.CancelledError)
        self.save = self.enterContext(patch('agents.baseAgent.save_mental_state'))
        self.enterContext(patch.dict('modules.avatar.avatar_bridge._bridges', {}, clear=True))
        self.enterContext(patch('modules.hive.load_config', return_value={
            'node_name': 'fixture', 'port': 1, 'role': 'core'}))
        self.discovery = self.enterContext(patch('modules.hive.HiveDiscovery')).return_value
        self.discovery.start = AsyncMock()
        self.discovery.stop = AsyncMock()
        with patch('modules.hive.server.load_secret', return_value=b'fixture'), \
             patch('modules.hive.core.load_secret', return_value=b'fixture'):
            self.server = HiveServer('fixture', 1)
            self.core = HiveCore()
        self.enterContext(patch('modules.hive.HiveServer', return_value=self.server))
        self.enterContext(patch('modules.hive.HiveCore', return_value=self.core))
        self.enterContext(patch('modules.hive.server.server_context', return_value=object()))
        self.core._poll_loop = AsyncMock(side_effect=asyncio.Event().wait)
        self.hive = Mock(wait_closed=AsyncMock())
        self.avatar = Mock(wait_closed=AsyncMock())
        self.listen = self.enterContext(patch('asyncio.start_server', side_effect=[self.hive, self.avatar]))
        self.runtime = self.enterContext(patch('modules.robotics.RoboticsRuntime')).return_value
        self.runtime.start = AsyncMock()
        self.runtime.close = AsyncMock()
        self.runtime.tick = AsyncMock()
        self.register = self.enterContext(patch('modules.robotics.register_runtime'))

    def check_released(self):
        self.discovery.stop.assert_awaited_once()
        for listener in (self.hive, self.avatar):
            listener.close.assert_called_once()
            listener.wait_closed.assert_awaited_once()
        self.assertTrue(self.core._task is None or self.core._task.done())
        self.assertIsNone(get_bridge('fixture'))
        self.runtime.close.assert_awaited_once()

    async def test_listener_failure_after_discovery(self):
        self.listen.side_effect = OSError('bind failed')
        with self.assertRaisesRegex(OSError, 'bind failed'):
            await self.agent.Run()
        self.discovery.start.assert_awaited_once()
        self.discovery.stop.assert_awaited_once()
        self.runtime.start.assert_not_awaited()
        self.save.assert_not_called()

    async def test_cancel_during_start_unwinds_polling_and_both_listeners(self):
        entered = asyncio.Event()

        async def wait():
            entered.set()
            await asyncio.Event().wait()

        self.runtime.start.side_effect = wait
        task = asyncio.create_task(self.agent.Run())
        await asyncio.wait_for(entered.wait(), 1)
        poll = self.core._task
        self.assertFalse(poll.done())
        self.assertIsNotNone(get_bridge('fixture'))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(task, 1)
        self.assertTrue(poll.cancelled(), 'poller survived startup cancellation')
        self.check_released()
        self.register.assert_not_called()
        self.save.assert_not_called()

    async def test_arm_failure_unwinds_even_if_another_close_raises(self):
        scheduler = self.agent.stateMachine.reflection_scheduler = Mock(shutdown=AsyncMock())
        self.agent.watchdog.arm.side_effect = RuntimeError('arm')
        self.avatar.wait_closed.side_effect = RuntimeError('avatar close')
        with self.assertRaisesRegex(RuntimeError, 'avatar close'):
            await self.agent.Run()
        self.agent.watchdog.disarm.assert_called_once()
        scheduler.shutdown.assert_awaited_once()
        self.check_released()
        self.save.assert_not_called()

    async def test_optional_start_error_closes_once_and_allows_core_loop(self):
        self.runtime.start.side_effect = OSError('optional startup failed')
        with self.assertRaises(asyncio.CancelledError):
            await self.agent.Run()
        self.agent.stateMachine.StateMachineLogic.assert_awaited_once()
        self.register.assert_not_called()
        self.save.assert_called_once()
        self.check_released()
