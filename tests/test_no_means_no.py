"""Live on December 30: 36 seconds after the owner rejected a restart, an unattended round filed it again."""
from contextlib import contextmanager
from datetime import datetime, timedelta
import os
import tempfile
import unittest
from unittest.mock import patch

from modules import audit_log
from modules.context import character_scope
from modules.soul.action_proposals import get_action_proposal_store, rehearsal
from modules.soul.action_proposals import action_proposal_tools as tools
from modules.tools.init_tools import register_all_tools

OWNER = "local:operator"


@contextmanager
def unattended():
    token = audit_log.acting.set("autonomous")
    try:
        with character_scope("sarah", None):
            yield
    finally:
        audit_log.acting.reset(token)


class NoMeansNo(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        register_all_tools()
        # What runs on this machine must not decide the result.
        self.enterContext(patch.object(rehearsal, "look", return_value={"states": [], "missing": []}))
        self.store = get_action_proposal_store("sarah")

    def chat(self, tool="restart_service", **args):
        with character_scope("sarah", OWNER):
            tools.propose_action(tool, args or {"service": "bluetooth"})
            return self.store.list_pending(limit=None)[0]["id"]

    def alone(self, tool="restart_service", **args):
        with unattended():
            return tools.propose_action(tool, args or {"service": "bluetooth"})

    def test_a_round_does_not_file_again_what_he_rejected(self):
        self.store.reject(self.chat())
        for service in ("bluetooth", "bluetooth.service"):
            self.assertIn("said no to this", self.alone(service=service))
        self.assertEqual(self.store.list_pending(limit=None), [])

    def test_another_subject_or_action_may_be_filed(self):
        self.store.reject(self.chat())
        self.assertIn("Proposed action", self.alone(service="cups"))
        self.assertIn("Proposed action", self.alone("start_service", service="bluetooth"))

    def test_he_may_ask_for_it_again_himself(self):
        self.store.reject(self.chat())
        self.assertTrue(self.chat())
        self.assertEqual(len(self.store.list_pending(limit=None)), 1)

    def test_a_later_yes_or_a_week_ends_it(self):
        self.store.reject(self.chat())
        with patch.object(tools, "_now", lambda: datetime.now() + timedelta(days=8)):
            self.assertIn("Proposed action", self.alone())
        self.store.reject(self.store.list_pending(limit=None)[0]["id"])
        self.store.approve(self.chat())
        self.store.expire_old() if hasattr(self.store, "expire_old") else None
        self.assertNotIn("said no to this", self.alone())

    def test_a_tool_without_a_subject_is_compared_by_its_arguments(self):
        self.store.reject(self.chat("run_command", command="true"))
        self.assertIn("said no to this", self.alone("run_command", command="true"))
        self.assertIn("Proposed action", self.alone("run_command", command="false"))


if __name__ == "__main__":
    unittest.main()
