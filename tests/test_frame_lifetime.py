import unittest
from unittest.mock import AsyncMock, Mock, patch

from modules.perception import ScreenWatcher


class FrameLifetime(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 300
        self.vision = AsyncMock(return_value='fixture scene')
        self.client = Mock(is_local=True, describe_image=self.vision)
        self.watcher = ScreenWatcher(self.client, clock_fn=lambda: self.now)
        self.capture = Mock(return_value='fixture')
        self.signature = Mock(return_value='same')
        self.watcher._capture_and_encode_sync = self.capture
        self.watcher._frame_signature = self.signature

    async def test_first_round_on_fresh_boot_then_normal_gate(self):
        self.now = 2
        self.assertTrue(await self.watcher.maybe_capture(), 'lost first budgeted round')
        self.now += 1
        self.assertFalse(await self.watcher.maybe_capture())
        self.capture.assert_called_once()
        self.vision.assert_awaited_once()

    async def test_summary_expires_across_suspend_even_when_no_new_round_is_due(self):
        with patch('time.clock_gettime', side_effect=lambda clock: self.now):
            watcher = ScreenWatcher(self.client)
            watcher._capture_and_encode_sync = Mock(return_value='fixture')
            watcher._frame_signature = Mock(return_value='same')
            self.assertTrue(await watcher.maybe_capture())
            self.assertIn('fixture scene', watcher.get_summary())
            self.now += watcher.STALE_AFTER_S
            self.assertNotIn('fixture scene', watcher.get_summary())
            self.assertTrue(await watcher.maybe_capture())
            self.assertEqual(self.vision.await_count, 2)
            self.assertIn('fixture scene', watcher.get_summary())

    async def test_reply_arriving_after_frame_expiry_is_not_published(self):
        async def slow(*args):
            self.now += self.watcher.STALE_AFTER_S + 1
            return 'obsolete'

        self.vision.side_effect = slow
        self.assertFalse(await self.watcher.maybe_capture(), 'published overdue description')
        self.assertFalse(self.watcher.last_capture_ok)
        self.assertNotIn('obsolete', self.watcher.get_summary())
        self.vision.side_effect = None
        self.assertTrue(await self.watcher.maybe_capture())
        self.assertIn('fixture scene', self.watcher.get_summary())

    async def test_bad_frame_does_not_spend_vision_budget_after_expiry(self):
        self.signature.return_value = None
        await self.watcher.maybe_capture()
        self.vision.assert_not_awaited()
        self.assertFalse(self.watcher.last_capture_ok)
        self.now += self.watcher.interval
        self.signature.return_value = 'valid'
        self.assertTrue(await self.watcher.maybe_capture())
        self.vision.assert_awaited_once()
