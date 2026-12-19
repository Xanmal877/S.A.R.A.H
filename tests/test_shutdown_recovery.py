import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from modules.reflection import ReflectionScheduler


class ShutdownRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_cleanup_error_does_not_skip_other_cleanup_or_checkpoint(self):
        for failure in ('robotics', 'scheduler'):
            with self.subTest(failure=failure):
                agent = Mock(character_id='sarah', characterName='Sarah', robotics_runtime=None)
                for name in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                             '_start_robotics', '_stop_robotics'):
                    setattr(agent, name, AsyncMock())
                agent.stateMachine.StateMachineLogic = AsyncMock(side_effect=asyncio.CancelledError)
                shutdown = agent.stateMachine.reflection_scheduler.shutdown = AsyncMock()
                broken = agent._stop_robotics if failure == 'robotics' else shutdown
                broken.side_effect = RuntimeError(failure)
                with patch('agents.baseAgent.save_mental_state') as save:
                    with self.assertRaisesRegex(RuntimeError, failure):
                        await BaseCharacter.Run(agent)
                    agent.watchdog.disarm.assert_called_once()
                    agent._stop_robotics.assert_awaited_once()
                    shutdown.assert_awaited_once()
                    save.assert_called_once_with(agent.soul.mental_state, 'sarah')

    async def test_stalled_reasoning_cancelled_after_grace(self):
        entered = asyncio.Event()
        stopped = asyncio.Event()

        async def reflection():
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        scheduler = ReflectionScheduler(AsyncMock(), reflection)
        await scheduler.maybe_reflect()
        await asyncio.wait_for(entered.wait(), timeout=1)
        with patch('modules.reflection.scheduler.SHUTDOWN_GRACE_S', 0.01, create=True):
            closing = asyncio.create_task(scheduler.shutdown())
            try:
                done, _ = await asyncio.wait([closing], timeout=0.5)
                self.assertIn(closing, done, 'shutdown still waiting on reasoning')
                await closing
                self.assertTrue(stopped.is_set())
                self.assertFalse(await scheduler.maybe_reflect())
            finally:
                closing.cancel()
                await asyncio.gather(closing, return_exceptions=True)

    async def test_cancellation_of_shutdown_is_not_swallowed(self):
        entered = asyncio.Event()

        async def reflection():
            entered.set()
            await asyncio.Event().wait()

        scheduler = ReflectionScheduler(AsyncMock(), reflection)
        await scheduler.maybe_reflect()
        await asyncio.wait_for(entered.wait(), timeout=1)
        closing = asyncio.create_task(scheduler.shutdown())
        await asyncio.sleep(0)
        closing.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(closing, timeout=1)
        self.assertFalse(scheduler.get_diagnostics()['reflection_task_in_flight'])
