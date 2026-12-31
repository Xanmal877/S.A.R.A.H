"""#144: what a proposed action would meet is read, never run, and shown with the proposal."""
import asyncio
from datetime import datetime, timedelta
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from modules import audit_log
from modules.context import character_scope
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.action_proposals import action_proposal_tools as tools
from modules.soul.action_proposals.action_proposals import APPROVAL_REQUIRED_TOOLS
from modules.tools import skill_catalogue
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry

OWNER = "local:operator"
ACTIVE = "LoadState=loaded\nActiveState=active\nType=simple\n"
INACTIVE = "LoadState=loaded\nActiveState=inactive\nType=simple\n"
READS = (("systemctl", "show"), ("docker", "inspect"), ("pacman", "-Q"), ("pacman", "-Sg"))
ARGS = {"service": "bluetooth", "name": "web", "package": "htop", "command": "true"}


class Answer:
    def __init__(self, out, code=0):
        self.out, self.returncode = out, code

    async def communicate(self):
        return self.out.encode(), b""


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        register_all_tools()
        self.store = get_action_proposal_store("sarah")
        self.out, self.asked, self.changed, self.lacking = ACTIVE, [], [], []
        self.enterContext(patch.object(asyncio, "create_subprocess_exec", self.spawn))
        for name in ("run", "Popen"):
            self.enterContext(patch.object(subprocess, name, self.forbidden))
        self.enterContext(patch.object(os, "system", self.forbidden))
        self.enterContext(patch.object(skill_catalogue, "needs", lambda tool: [(w, False) for w in self.lacking]))

    async def spawn(self, *argv, **options):
        if argv[:2] not in READS:
            self.changed.append(argv)
            raise AssertionError(argv)
        self.asked.append(argv)
        return Answer(self.out)

    def forbidden(self, *args, **options):
        self.changed.append(args)
        raise AssertionError(args)

    def ask(self, tool="restart_service", **args):
        with character_scope("sarah", OWNER):
            return tools.propose_action(tool, args or {"service": "bluetooth"})

    def alone(self, tool="restart_service", **args):
        token = audit_log.acting.set("autonomous")
        try:
            with character_scope("sarah", None):
                return tools.propose_action(tool, args or {"service": "bluetooth"})
        finally:
            audit_log.acting.reset(token)

    def only(self):
        (entry,) = self.store.list_pending(limit=None)
        return entry


class Rehearsed(Base):
    def test_no_approval_required_tool_is_run_to_rehearse_it(self):
        def never(**args):
            self.changed.append(args)

        for tool in sorted(APPROVAL_REQUIRED_TOOLS):
            info = registry.get_tool(tool)
            if info is None:
                continue
            with patch.dict(info, {"func": never}):
                self.store.propose(tool, {key: value for key, value in ARGS.items()
                                          if key in info["args_schema"]["properties"]})
        self.assertEqual(self.changed, [])
        rows = self.store.list(limit=10 ** 6)
        self.assertGreater(len(rows), 30)
        self.assertTrue(all(row["rehearsal"]["at"] for row in rows))
        self.assertTrue(self.asked)

    def test_what_is_there_now_is_kept_with_the_proposal(self):
        self.ask()
        self.assertEqual(self.only()["rehearsal"]["states"], [True])

    def test_a_reader_that_hangs_is_given_up_on(self):
        async def hang(*argv, **options):
            await asyncio.sleep(30)

        from modules.soul.action_proposals import rehearsal
        with patch.object(asyncio, "create_subprocess_exec", hang), patch.object(rehearsal, "LOOK_SECONDS", 0.05):
            self.ask()
        self.assertEqual(self.only()["rehearsal"]["states"], [None])


if __name__ == "__main__":
    unittest.main()
