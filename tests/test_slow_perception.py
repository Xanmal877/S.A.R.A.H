import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from mainAgent import SarahStateMachine


class SlowPerception(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 100
        self.release = asyncio.Event()
        self.stopped = asyncio.Event()
        machine = self.machine = Mock(spec=SarahStateMachine)
        machine.StateMachineLogic = SarahStateMachine.StateMachineLogic.__get__(machine)
        machine._setup_scheduler = SarahStateMachine._setup_scheduler.__get__(machine)
        machine.agent = None
        machine.reflection_scheduler = None
        machine.screen_watcher = Mock(maybe_capture=AsyncMock(side_effect=self.capture), last_capture_ok=False)
        machine._do_reflection = AsyncMock(return_value=True)
        machine._setup_scheduler()
        self.scheduler = machine.reflection_scheduler
        self.scheduler.clock_fn = lambda: self.now
        self.addAsyncCleanup(self.scheduler.shutdown)

    async def capture(self):
        try:
            await self.release.wait()
            self.machine.screen_watcher.last_capture_ok = True
        finally:
            self.stopped.set()

    async def tick(self):
        try:
            await asyncio.wait_for(self.machine.StateMachineLogic(), 0.6)
        except TimeoutError:
            self.fail('core tick blocked on outstanding perception')
        await asyncio.sleep(0)
        return self.scheduler.get_diagnostics()

    async def test_slow_frame_does_not_stop_ticks_or_duplicate_work(self):
        first = await self.tick()
        self.assertTrue(first['perception_task_in_flight'])
        self.now += 61
        self.assertTrue((await self.tick())['perception_task_in_flight'])
        self.machine._do_reflection.assert_not_awaited()
        self.release.set()
        await asyncio.wait_for(self.stopped.wait(), 1)
        recovered = await self.tick()
        self.machine.screen_watcher.maybe_capture.assert_awaited_once()
        self.machine._do_reflection.assert_awaited_once()
        self.assertFalse(recovered['perception_task_in_flight'])
        self.assertEqual(recovered['perception_status'], 'ok')

    async def test_overdue_frame_degrades_without_blocking_reasoning_or_shutdown(self):
        await self.tick()
        self.now += 200
        stalled = await self.tick()
        self.assertTrue(stalled['perception_task_in_flight'])
        self.assertEqual(stalled['perception_status'], 'failed')
        self.machine._do_reflection.assert_awaited_once()
        self.machine.screen_watcher.maybe_capture.assert_awaited_once()
        await asyncio.wait_for(self.scheduler.shutdown(), 1)
        self.assertTrue(self.stopped.is_set())
        self.assertFalse(self.scheduler.get_diagnostics()['perception_task_in_flight'])
