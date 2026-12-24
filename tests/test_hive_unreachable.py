"""Live daemon run 2026-12-24: with no hive secret the server stays down, so the
node must not keep advertising itself on the network."""
import unittest
from contextlib import AsyncExitStack
from unittest.mock import AsyncMock, Mock, patch

from agents.baseAgent import BaseCharacter
from modules.hive import HiveServer


class UnreachableNode(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.agent = object.__new__(BaseCharacter)
        self.agent.stateMachine = Mock(screen_watcher=None)
        self.enterContext(patch("modules.hive.load_config", return_value={
            "node_name": "fixture", "port": 1, "role": "peer"}))
        self.discovery = self.enterContext(patch("modules.hive.HiveDiscovery")).return_value
        self.discovery.start = AsyncMock()
        self.discovery.stop = AsyncMock()

    async def start_hive(self, secret, tls):
        with patch("modules.hive.server.load_secret", return_value=secret):
            server = HiveServer("fixture", 1)
        self.enterContext(patch("modules.hive.HiveServer", return_value=server))
        self.enterContext(patch("modules.hive.server.server_context", return_value=tls))
        listener = Mock(wait_closed=AsyncMock())
        self.enterContext(patch("asyncio.start_server", AsyncMock(return_value=listener)))
        resources = AsyncExitStack()
        await self.agent._start_hive(resources)
        return server, resources

    async def test_no_secret_or_no_cert_stops_the_advertisement(self):
        for secret, tls in ((None, object()), (b"fixture", None)):
            with self.subTest(secret=secret, tls=tls):
                self.discovery.stop.reset_mock()
                server, resources = await self.start_hive(secret, tls)
                self.assertFalse(server.serving)
                self.discovery.start.assert_awaited()
                self.discovery.stop.assert_awaited_once()
                await resources.aclose()

    async def test_a_serving_node_keeps_advertising(self):
        server, resources = await self.start_hive(b"fixture", object())
        self.assertTrue(server.serving)
        self.discovery.stop.assert_not_awaited()
        await resources.aclose()
        self.discovery.stop.assert_awaited_once()
        self.assertFalse(server.serving)


if __name__ == "__main__":
    unittest.main()
