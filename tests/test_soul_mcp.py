import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

from modules.soul.identity_state import IdentityState

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


ENTRYPOINT = Path(__file__).resolve().parents[1] / 'sarah_soul_mcp.py'


@unittest.skipIf(ClientSession is None, 'install requirements-soul-mcp.txt for wire tests')
class SoulMCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'soul-root'
        self.path = self.root / 'state' / 'sarah' / 'identity_state.json'
        self.params = StdioServerParameters(command=sys.executable,
            args=['-B', str(ENTRYPOINT), '--state-root', str(self.root)])

    async def status(self, session):
        reply = await session.call_tool('soul_status', {})
        self.assertFalse(reply.isError, reply.content)
        return reply.structuredContent or json.loads(reply.content[0].text)

    async def test_two_clients_see_same_committed_revision_after_write(self):
        async with asyncio.timeout(12), stdio_client(self.params) as (r1, w1), stdio_client(self.params) as (r2, w2):
            async with ClientSession(r1, w1) as first, ClientSession(r2, w2) as second:
                await first.initialize()
                await second.initialize()
                tools = (await first.list_tools()).tools
                self.assertEqual([tool.name for tool in tools], ['soul_status'])
                self.assertTrue(tools[0].annotations.readOnlyHint)
                missing = await self.status(first)
                self.assertEqual(missing, {'character_id': 'sarah', 'status': 'missing', 'revision': None, 'schema_version': None})
                self.assertFalse(self.root.exists())
                writer = IdentityState(storage_path=str(self.path))
                writer.add_interest('private scratch content')
                bytes_before = self.path.read_bytes()
                statuses = [await self.status(s) for s in (first, second)]
                self.assertEqual(statuses, [{'character_id': 'sarah', 'status': 'ready', 'revision': 1, 'schema_version': 1}]*2)
                self.assertEqual(self.path.read_bytes(), bytes_before)
                self.assertTrue((await first.call_tool('soul_status', {'character_id': 'tama'})).isError)
                self.assertTrue((await first.call_tool('write', {})).isError)
                writer.add_interest('new local change')
                self.assertEqual((await self.status(second))['revision'], 2)
                self.assertEqual(await self.status(first), await self.status(second))

    async def test_unreadable_state_is_not_reported_as_empty_or_ready(self):
        self.path.parent.mkdir(parents=True)
        raw = '{"interests": ["private scratch content"], "schema_version": 999}'
        self.path.write_text(raw)
        async with asyncio.timeout(9), stdio_client(self.params) as (r, w), ClientSession(r, w) as session:
            await session.initialize()
            status = await self.status(session)
            self.assertEqual(status, {'character_id': 'sarah', 'status': 'unavailable', 'revision': None, 'schema_version': None})
        self.assertEqual(self.path.read_text(), raw)
