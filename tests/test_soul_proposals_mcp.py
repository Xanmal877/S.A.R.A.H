import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from modules.soul.identity_state import IdentityState

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except ImportError:
    ClientSession = None


REPO = Path(__file__).resolve().parents[1]


@unittest.skipIf(ClientSession is None, "install requirements-soul-mcp.txt for wire tests")
class SoulProposalTests(unittest.IsolatedAsyncioTestCase):
    async def test_operator_owns_commit_and_a_restarted_reader_observes_it(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "soul"
        path = root / "state/sarah/identity_state.json"
        identity = IdentityState(storage_path=path)
        params = StdioServerParameters(command=sys.executable, args=[
            "-B", str(REPO / "sarah_soul_mcp.py"), "--state-root", str(root),
            "--allow-interest-proposals"])

        async def call(name, args):
            answer = await session.call_tool(name, args)
            self.assertFalse(answer.isError, answer.content)
            return answer.structuredContent or json.loads(answer.content[0].text)

        async def ctl(verb, code):
            proc = await asyncio.to_thread(subprocess.run,
                [sys.executable, "-B", str(REPO / "sarah_ctl.py"), verb, pid],
                env=dict(os.environ, SARAH_STATE_DIR=str(root)), timeout=6,
                capture_output=True, text=True)
            self.assertEqual(proc.returncode, code, proc.stderr[-400:])
            return proc.stdout

        proposal = "soul_propose_interest"
        request = {"interest": "new marker"}
        async with asyncio.timeout(22):
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()
                self.assertTrue((await session.call_tool(proposal, request)).isError)
                self.assertFalse(root.exists())
                identity.add_interest("original marker")
                before = path.read_bytes()
                for bad in ({**request, "character_id": "tama"}, {**request, "tool": "run_command"},
                            {"interest": True}, {"interest": "   "}, {"interest": "bad\ntext"}):
                    self.assertTrue((await session.call_tool(proposal, bad)).isError)
                self.assertFalse((path.parent / "action_proposals.json").exists())
                result = await call(proposal, request)
                self.assertEqual(result["status"], "proposed")
                pid = result["proposal_id"]
                self.assertIn("new marker", await ctl("show", 0))
                for verb in ("approve_action", "run", "add_interest"):
                    self.assertTrue((await session.call_tool(verb, {"proposal_id": pid})).isError)
                await ctl("run", 1)
                await ctl("approve", 0)
                self.assertEqual(path.read_bytes(), before)
                await ctl("run", 0)
                await ctl("run", 1)
                self.assertEqual((await call("soul_status", {}))["revision"], 2)
                self.assertEqual(identity.interests, ["original marker", "new marker"])
            params.args.pop()
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()
                self.assertEqual((await call("soul_status", {}))["revision"], 2)
                self.assertTrue((await session.call_tool(proposal, request)).isError)
                self.assertFalse((root / "state/tama").exists())
