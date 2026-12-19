import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from modules.hive import HiveDiscovery


class DiscoveryShutdown(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch('modules.hive.discovery.load_secret', return_value=None):
            self.discovery = HiveDiscovery('fixture', 1)
        self.zc = self.enterContext(patch('modules.hive.discovery.AsyncZeroconf')).return_value
        self.zc.async_register_service = AsyncMock()
        self.zc.async_unregister_service = AsyncMock()
        self.zc.async_close = AsyncMock()
        self.enterContext(patch('modules.hive.discovery._local_ip', return_value='127.0.0.1'))
        self.enterContext(patch('modules.hive.discovery.AsyncServiceInfo'))
        self.browser = self.enterContext(patch('modules.hive.discovery.AsyncServiceBrowser')).return_value
        self.browser.async_cancel = AsyncMock()
        await self.discovery.start()
        self.change = self.browser_factory_callback()

    def browser_factory_callback(self):
        from modules.hive.discovery import AsyncServiceBrowser
        return AsyncServiceBrowser.call_args.kwargs['handlers'][0]

    async def test_inflight_change_drained_and_late_callback_ignored(self):
        entered = asyncio.Event()
        released = asyncio.Event()

        async def pending(*args):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                released.set()

        handler = self.discovery._handle_change = AsyncMock(side_effect=pending)
        self.change(None, 'type', 'peer', None)
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.wait_for(self.discovery.stop(), 1)
        self.change(None, 'type', 'late', None)
        await asyncio.sleep(0)
        self.assertEqual((released.is_set(), handler.await_count), (True, 1))
        await self.discovery.stop()
        self.browser.async_cancel.assert_awaited_once()
        self.zc.async_unregister_service.assert_awaited_once()
        self.zc.async_close.assert_awaited_once()

    async def test_cancel_error_does_not_skip_unregister_or_close(self):
        self.browser.async_cancel.side_effect = RuntimeError('browser')
        with self.assertRaisesRegex(RuntimeError, 'browser'):
            await self.discovery.stop()
        self.zc.async_unregister_service.assert_awaited_once()
        self.zc.async_close.assert_awaited_once()

    async def test_unregister_error_still_closes_transport(self):
        self.zc.async_unregister_service.side_effect = RuntimeError('unregister')
        with self.assertRaisesRegex(RuntimeError, 'unregister'):
            await self.discovery.stop()
        self.zc.async_close.assert_awaited_once()
