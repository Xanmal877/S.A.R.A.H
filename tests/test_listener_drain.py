import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from modules.avatar import AvatarBridge, get_bridge, register_bridge
from modules.hive import HiveServer


class ListenerDrain(unittest.IsolatedAsyncioTestCase):
    async def test_stop_releases_all_clients_before_waiting_for_listener(self):
        with patch('modules.hive.server.load_secret', return_value=b'fixture'):
            hive = HiveServer('fixture', 1)
        for owner in (AvatarBridge('fixture'), hive):
            with self.subTest(listener=type(owner).__name__):
                server = owner._server = Mock()
                writers = [Mock(), Mock()]
                tasks = []

                async def wait_closed():
                    self.assertTrue(all(w.close.called for w in writers),
                                    'listener waiting on open clients')

                server.wait_closed = AsyncMock(side_effect=wait_closed)
                try:
                    for writer in writers:
                        entered = asyncio.Event()

                        async def readline():
                            entered.set()
                            await asyncio.Event().wait()

                        reader = Mock(readline=readline)
                        tasks.append(asyncio.create_task(owner._handle_client(reader, writer)))
                        await asyncio.wait_for(entered.wait(), 1)
                    await asyncio.wait_for(owner.stop(), 1)
                    self.assertTrue(all(task.done() for task in tasks))
                    for writer in writers:
                        writer.close.assert_called_once()
                    await owner.stop()
                    server.close.assert_called_once()
                    server.wait_closed.assert_awaited_once()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)

    async def test_queued_accept_after_stop_cannot_process_input_or_unpublish_replacement(self):
        with patch('modules.hive.server.load_secret', return_value=b'fixture'):
            hive = HiveServer('fixture', 1)
        with patch.dict('modules.avatar.avatar_bridge._bridges', {}, clear=True):
            replacement = AvatarBridge('fixture')
            register_bridge('fixture', replacement)
            for owner in (AvatarBridge('fixture'), hive):
                with self.subTest(listener=type(owner).__name__):
                    await owner.stop()
                    reader = Mock(readline=AsyncMock(return_value=b''))
                    writer = Mock()
                    await owner._handle_client(reader, writer)
                    writer.close.assert_called_once()
                    reader.readline.assert_not_awaited()
                    self.assertIs(get_bridge('fixture'), replacement)
