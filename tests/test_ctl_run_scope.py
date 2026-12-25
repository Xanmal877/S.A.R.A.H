"""#82: `sarah_ctl.py run` executed an approved proposal with no caller bound,
so a memory Sarah filed while talking to someone (the owner in the CLI is
local:operator) was stored as general memory, which every caller's
conversation can recall, Discord members included. The run now binds the
proposal's own caller, as when it was filed."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import modules.tools.init_tools  # noqa: F401 - registers the real tools
import sarah_ctl
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.soul.action_proposals.action_proposal_tools import propose_action
from modules.soul.identity_state.identity_state import active_character_id, active_person_id


class RunKeepsTheCaller(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root, HOME=root))
        self.addCleanup(active_person_id.reset, active_person_id.set(None))
        self.addCleanup(active_character_id.reset, active_character_id.set("sarah"))
        _clear_episodic_store_cache()
        self.addCleanup(_clear_episodic_store_cache)

    def ctl(self, *argv):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()

    def test_a_private_memory_stays_with_its_caller(self):
        active_person_id.set("local:operator")
        reply = propose_action("record_episode", {"kind": "note", "content": "the owner has a private appointment"})
        active_person_id.set(None)
        pid = reply.split("id=")[1].split()[0]
        self.assertEqual(self.ctl("approve", pid)[0], 0)
        self.assertEqual(self.ctl("run", pid)[0], 0)
        store = get_episodic_store("sarah")
        self.assertEqual([e["person_id"] for e in store.retrieve("appointment", strict=True, person_id="local:operator")],
                         ["local:operator"])
        self.assertEqual(store.retrieve("appointment", strict=True, person_id="discord:9"), [])
        self.assertIsNone(active_person_id.get())


if __name__ == "__main__":
    unittest.main()
