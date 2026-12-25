"""#79: a memory the model files could label itself "tool evidence", and recall
then showed her own claim as an observation. Only the runtime records tool
evidence; a proposal that claims it is filed as inferred, which the operator
sees when approving, and the model is told why."""
import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import modules.tools.init_tools  # noqa: F401 - registers the real tools
from modules.soul.action_proposals import ActionProposalStore
from modules.soul.action_proposals.action_proposal_tools import propose_action
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.tools.tool_registry import registry

ROOT = Path(__file__).resolve().parents[1]


class MemorySourceTrust(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root, HOME=root))
        self.addCleanup(active_person_id.reset, active_person_id.set(None))
        self.addCleanup(active_character_id.reset, active_character_id.set("sarah"))

    def test_a_proposed_memory_cannot_claim_tool_evidence(self):
        for tool, args in (("add_semantic_fact", {"topic": "disk", "value": "healthy"}),
                           ("record_episode", {"kind": "observation", "content": "disk healthy"}),
                           ("set_person_preference", {"person_id": "pat", "pref_key": "tea", "value": "yes"})):
            with self.subTest(tool=tool):
                reply = propose_action(tool, dict(args, source_kind="tool_evidence"))
                self.assertIn("Its source_kind was filed as 'inferred': only the runtime records tool evidence.", reply)
                pid = reply.split("id=")[1].split()[0]
                self.assertEqual(ActionProposalStore("sarah").get(pid)["args"]["source_kind"], "inferred")

    def test_other_kinds_pass_unchanged(self):
        reply = propose_action("add_semantic_fact", {"topic": "tea", "value": "likes it", "source_kind": "user_stated"})
        self.assertNotIn("filed as 'inferred'", reply)
        pid = reply.split("id=")[1].split()[0]
        self.assertEqual(ActionProposalStore("sarah").get(pid)["args"]["source_kind"], "user_stated")

    def test_the_model_is_not_told_to_claim_tool_evidence(self):
        tools = registry.list_tools()
        for name in ("record_episode", "add_semantic_fact", "consolidate_episode", "upsert_person_profile",
                     "set_person_preference", "set_person_consent_boundary", "add_person_relationship_note"):
            with self.subTest(tool=name):
                self.assertIn("only the runtime records tool evidence", tools[name])
                self.assertNotIn("tool_evidence", tools[name])

    def test_the_runtime_is_the_only_writer_of_tool_evidence(self):
        writers = []
        for path in ROOT.joinpath("modules").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.keyword) and node.arg == "source_kind" \
                        and isinstance(node.value, ast.Constant) and node.value.value == "tool_evidence":
                    writers.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(writers, ["modules/soul/action_proposals/action_proposals.py"])


if __name__ == "__main__":
    unittest.main()
