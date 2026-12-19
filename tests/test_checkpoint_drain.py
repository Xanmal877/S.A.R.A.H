import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from modules.reflection import ReflectionScheduler


class CheckpointDrain(unittest.IsolatedAsyncioTestCase):
    async def test_interrupt_during_perception_cleanup_joins_both_before_save(self):
        events = []
        draining = asyncio.Event()
        release = asyncio.Event()
        reasoning = asyncio.Event()

        async def perceive():
            try:
                await release.wait()
            finally:
                draining.set()
                try:
                    await release.wait()
                finally:
                    events.append('perception stopped')

        async def reflect():
            reasoning.set()
            try:
                await release.wait()
                events.append('late result')
            finally:
                events.append('reflection stopped')

        scheduler = ReflectionScheduler(perceive, reflect)

        async def tick():
            self.assertTrue(await scheduler.maybe_reflect())
            await reasoning.wait()
            self.assertTrue(await scheduler.maybe_perceive())
            raise asyncio.CancelledError

        agent = Mock(character_id='fixture', characterName='fixture', robotics_runtime=None)
        for name in ('_start_llm_server', '_start_hive', '_start_avatar_bridge',
                     '_start_robotics', '_stop_robotics'):
            setattr(agent, name, AsyncMock())
        agent.stateMachine.reflection_scheduler = scheduler
        agent.stateMachine.StateMachineLogic = tick
        with patch('agents.baseAgent.save_mental_state', side_effect=lambda *_: events.append('save')):
            run = asyncio.create_task(BaseCharacter.Run(agent))
            try:
                await asyncio.wait_for(draining.wait(), 1)
                run.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(run, 1)
            finally:
                release.set()
                await asyncio.sleep(0)
                if not run.done():
                    run.cancel()
                    await asyncio.gather(run, return_exceptions=True)
        print('checkpoint order:', events)
        self.assertEqual(events[-1], 'save')
        self.assertCountEqual(events, ['reflection stopped', 'perception stopped', 'save'])
        self.assertFalse(await scheduler.maybe_reflect())
        self.assertFalse(await scheduler.maybe_perceive())
