import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from modules.hive import HiveDiscovery


class DiscoveryOwnership(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch('modules.hive.discovery.load_secret', return_value=None):
            self.node = HiveDiscovery('fixture', 1)
        self.enterContext(patch('modules.hive.discovery._local_ip', return_value='127.0.0.1'))
        self.enterContext(patch('modules.hive.discovery.AsyncServiceInfo'))
        self.browse = self.enterContext(patch('modules.hive.discovery.AsyncServiceBrowser'))
        self.browse.return_value.async_cancel = AsyncMock()
        self.first, self.second = [Mock(async_register_service=AsyncMock(),
                                        async_unregister_service=AsyncMock(),
                                        async_close=AsyncMock()) for _ in range(2)]
        self.enterContext(patch('modules.hive.discovery.AsyncZeroconf',
                                side_effect=[self.first, self.second]))

    async def test_rejected_name_is_not_ours_to_unregister(self):
        self.first.async_register_service.side_effect = RuntimeError('name already in use')
        with self.assertRaisesRegex(RuntimeError, 'name already in use'):
            await self.node.start()
        await self.node.stop()
        self.first.async_close.assert_awaited_once()
        self.first.async_unregister_service.assert_not_awaited()
        self.browse.assert_not_called()

    async def test_late_callback_from_previous_browser_after_restart(self):
        self.node._handle_change = AsyncMock()
        await self.node.start()
        old = self.browse.call_args.kwargs['handlers'][0]
        await self.node.stop()
        await self.node.start()
        current = self.browse.call_args.kwargs['handlers'][0]
        old(self.first.zeroconf, 'type', 'stale', None)
        current(self.second.zeroconf, 'type', 'current', None)
        await asyncio.sleep(0)
        await self.node.stop()
        self.node._handle_change.assert_awaited_once_with(self.second.zeroconf, 'type', 'current', None)
        for transport in (self.first, self.second):
            transport.async_close.assert_awaited_once()
            transport.async_unregister_service.assert_awaited_once()
