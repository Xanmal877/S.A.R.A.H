"""Drive the daemon scheduler without capturing a screen or calling a model."""
import asyncio
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine


class AutonomousBudget(unittest.IsolatedAsyncioTestCase):
    def driver(self, raw):
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent = None
        machine.reflection_scheduler = None
        machine.screen_watcher = Mock(maybe_capture=AsyncMock())
        machine._do_reflection = AsyncMock()
        with patch.dict(os.environ, SARAH_AUTONOMOUS_ROUNDS_PER_HOUR=raw):
            machine._setup_scheduler()
        scheduler = getattr(machine, 'reflection_scheduler')
        self.assertIsNotNone(scheduler)
        self.addAsyncCleanup(scheduler.shutdown)
        return machine

    async def tick_at(self, machine, second):
        machine.reflection_scheduler.clock_fn = lambda: second
        await machine.StateMachineLogic()
        await asyncio.sleep(0)
        return (machine.screen_watcher.maybe_capture.await_count,
                machine._do_reflection.await_count)

    async def test_zero_or_invalid_blocks_even_first_round(self):
        for raw in ('0', '-1', 'inf', 'bad', '1.5', ''):
            with self.subTest(raw=raw):
                machine = self.driver(raw)
                self.assertEqual(await self.tick_at(machine, 0), (0, 0))
                self.assertEqual(await self.tick_at(machine, 7200), (0, 0))

    async def test_spaced_rounds_no_catchup_after_suspend(self):
        machine = self.driver('2')
        for second, rounds in [(0, 1), (60, 1), (1799, 1), (1800, 2),
                               (9000, 3), (9001, 3)]:
            with self.subTest(second=second):
                self.assertEqual(await self.tick_at(machine, second), (rounds, rounds))

    async def test_high_budget_cannot_speed_up_one_minute_cadence(self):
        machine = self.driver('99999')
        self.assertEqual(await self.tick_at(machine, 0), (1, 1))
        self.assertEqual(await self.tick_at(machine, 59), (1, 1))
        self.assertEqual(await self.tick_at(machine, 60), (2, 2))

    async def test_shutdown_is_final_for_both_callbacks(self):
        machine = self.driver('60')
        self.assertEqual(await self.tick_at(machine, 0), (1, 1))
        await machine.reflection_scheduler.shutdown()
        self.assertEqual(await self.tick_at(machine, 3600), (1, 1))
