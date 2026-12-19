import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.soul.identity_state import get_identity_state

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


class ReadOnlyRecall(unittest.TestCase):
    def test_general_lookup_does_not_initialize_databases(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, SARAH_STATE_DIR=tmp):
            for store in (get_episodic_store(), get_semantic_store()):
                with self.subTest(path=store.storage_path):
                    self.assertEqual(store.retrieve(person_id=None), [])
                    self.assertFalse(Path(store.storage_path).exists())


@unittest.skipIf(ClientSession is None, "install requirements-soul-mcp.txt for wire tests")
class RecallWire(unittest.IsolatedAsyncioTestCase):
    async def test_lookup_after_restart_is_bounded_scoped_and_read_only(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(root)))
        script = Path(__file__).resolve().parents[1] / 'sarah_soul_mcp.py'
        params = StdioServerParameters(command=sys.executable, args=[
            '-B', str(script), '--state-root', str(root), '--allow-general-recall'])
        name = 'soul_recall'
        query = {'query': 'beacon'}
        async with asyncio.timeout(20):
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()
                self.assertTrue((await session.call_tool(name, query)).isError)
                self.assertEqual(list(root.iterdir()), [])
                get_identity_state().add_interest('dispatch')
                for args in ({}, {'query': '  '}, {'query': False}, {'query': 'x'*161},
                             {**query, 'person_id': 'alice'}, {**query, 'character_id': 'tama'}):
                    self.assertTrue((await session.call_tool(name, args)).isError)
                empty = await session.call_tool(name, query)
                self.assertFalse(empty.isError)
                self.assertEqual(list(root.rglob('*.sqlite')), [])
            for cid, person, label in [('sarah', None, 'visible'), ('sarah', 'alice', 'private'),
                                       ('tama', None, 'foreign')]:
                episodes = get_episodic_store(cid)
                episodes.record('task', 'x'*2400, person_id=person)
                key = episodes.record('task', 'beacon ' + label, person_id=person,
                                      metadata={'hidden': 'untrusted metadata'})
                facts = get_semantic_store(cid)
                facts.add_fact('beacon', 'superseded', person_id=person)
                facts.add_fact('beacon', label, person_id=person, source_episode_id=key)
            def snapshot():
                return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in root.rglob('*') if p.is_file()}
            before = snapshot()
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()
                result = await session.call_tool(name, query)
                self.assertFalse(result.isError, result.content)
                data = result.structuredContent or json.loads(result.content[0].text)
                self.assertEqual([e['content'] for e in data['episodes']], ['beacon visible'])
                self.assertEqual([f['value'] for f in data['facts']], ['visible'])
                self.assertEqual(data['facts'][0]['source_episode_id'], data['episodes'][0]['id'])
                self.assertNotIn('metadata', json.dumps(data))
                self.assertEqual(before, snapshot())
                Path(get_episodic_store().storage_path).write_bytes(b'not a database')
                broken = await session.call_tool(name, query)
                self.assertTrue(broken.isError)
                self.assertNotIn(str(root), str(broken.content))
