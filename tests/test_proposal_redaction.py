"""Proposal text that a person or model writes is stored redacted; args stay exact."""
import os
import tempfile
import unittest
from unittest import mock

from modules.soul.action_proposals import ActionProposalStore, _clear_action_proposal_store_cache

TOKEN = "ghp_" + "a1B2" * 10
NOTE = "pass" + "word=hunter2-fixture"


class ProposalRedaction(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, {"SARAH_STATE_DIR": self.directory}))
        _clear_action_proposal_store_cache()
        self.addCleanup(_clear_action_proposal_store_cache)
        self.store = ActionProposalStore("sarah")
        self.args = {"command": f"git push https://{TOKEN}@example.invalid/repo", "use_sudo": False}

    def saved(self):
        with open(self.store.storage_path, encoding="utf-8") as handle:
            return handle.read()

    def test_rationale_evidence_and_decision_notes_are_redacted(self):
        pid = self.store.propose("run_command", self.args, rationale=f"push with {TOKEN}",
                                 evidence=f"the user said {NOTE}")
        approved = self.store.approve(pid, decision=f"ok, {NOTE}")
        self.assertEqual(approved["rationale"], "push with [REDACTED]")
        self.assertEqual(approved["evidence"], "the user said password=[REDACTED]")
        self.assertEqual(approved["decision"], "ok, password=[REDACTED]")
        self.assertEqual(approved["history"][-1]["note"], "ok, password=[REDACTED]")
        self.assertNotIn("hunter2", self.saved())
        self.assertEqual(self.store.get(pid)["args"], self.args)

    def test_a_rejection_note_is_redacted(self):
        pid = self.store.propose("run_command", self.args)
        rejected = self.store.reject(pid, decision=f"no, {NOTE}")
        self.assertEqual(rejected["decision"], "no, password=[REDACTED]")
        self.assertNotIn("hunter2", self.saved())

    def test_a_resolve_note_is_redacted(self):
        pid = self.store.propose("run_command", self.args)
        self.store.approve(pid)
        self.assertNotIn("error", self.store.validate_and_consume(pid, "run_command", dict(self.args)))
        with self.store._transaction():
            self.store._proposals[pid]["runner"] = {"pid": 2 ** 22 + 7, "start": "gone"}
            self.store._save()
        self.assertEqual([p["id"] for p in self.store.list_interrupted()], [pid])
        self.store.resolve(pid, True, note=f"checked, {NOTE}")
        self.assertNotIn("hunter2", self.saved())
        self.assertIn("password=[REDACTED]", self.store.get(pid)["history"][-1]["note"])

    def test_empty_notes_stay_empty(self):
        pid = self.store.propose("run_command", self.args)
        approved = self.store.approve(pid)
        self.assertEqual((approved["rationale"], approved["evidence"], approved["decision"]), ("", "", None))


if __name__ == "__main__":
    unittest.main()
