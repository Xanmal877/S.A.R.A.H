import asyncio
import unittest
from unittest.mock import AsyncMock

from modules.reflection import ReflectionScheduler


class PreEntryCancel(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_before_first_instruction_requires_fresh_success(self):
        for lane in ('reflection', 'perception'):
            with self.subTest(lane=lane):
                now = 0
                callback = AsyncMock(side_effect=[True, None, True])
                scheduler = ReflectionScheduler(callback, callback, perception_interval_s=60,
                                                clock_fn=lambda: now)

                def cancel():
                    task = getattr(scheduler, '_' + lane + '_task')
                    self.assertTrue(task.cancel())

                perceive = lane == 'perception'
                launch = scheduler.maybe_perceive if perceive else scheduler.maybe_reflect
                states = []
                for now in (0, 60, 61, 120, 180):
                    if now == 60 and perceive:
                        asyncio.get_running_loop().call_soon(cancel)
                    started = await launch()
                    self.assertEqual(started, now != 61)
                    if now == 60 and not perceive:
                        cancel()
                    await asyncio.sleep(0)
                    states.append(scheduler.get_diagnostics()[lane + '_status'])
                await scheduler.shutdown()
                print(lane, states, 'entries:', callback.await_count)
                self.assertEqual(callback.await_count, 3)
                self.assertEqual(states, ['ok', 'failed', 'failed', 'failed', 'ok'])
