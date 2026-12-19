import asyncio
import unittest
from unittest.mock import AsyncMock

from modules.reflection import ReflectionScheduler


class ReflectionStall(unittest.IsolatedAsyncioTestCase):
    async def test_old_success_cannot_mask_stall_or_cancellation(self):
        now = 0
        release = asyncio.Event()
        calls = 0

        async def reflect():
            nonlocal calls
            calls += 1
            if calls == 2:
                await release.wait()
            if calls == 3:
                raise asyncio.CancelledError
            return True

        scheduler = ReflectionScheduler(AsyncMock(), reflect, clock_fn=lambda: now)
        outcomes = []

        async def launch():
            self.assertTrue(await scheduler.maybe_reflect())
            await asyncio.sleep(0)
            outcomes.append(scheduler.get_diagnostics()['reflection_status'])

        await launch()
        now = 60
        await launch()
        now = 241
        self.assertFalse(await scheduler.maybe_reflect())
        outcomes.append(scheduler.get_diagnostics()['reflection_status'])
        release.set()
        await asyncio.sleep(0)
        outcomes.append(scheduler.get_diagnostics()['reflection_status'])
        await launch()
        now = 301
        await launch()
        await scheduler.shutdown()
        self.assertEqual(calls, 4)
        self.assertEqual(outcomes, ['ok', 'ok', 'failed', 'ok', 'failed', 'ok'])
