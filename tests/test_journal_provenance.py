"""#78: the journal kept only her reflections and executed outcomes. A rejected
proposal and a refused tool left no trace, an entry from before tool tracking
read like a checked one, and a wrong entry could only be erased. Rejections and
attempts are now journalled, each kind says what it is worth, and the operator
can withdraw an entry with an appended correction: the original stays on disk."""
import asyncio
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import modules.tools.init_tools  # noqa: F401 - registers the real tools
import sarah_ctl
from mainAgent import SarahStateMachine
from modules.context import assemble_autonomous_context
from modules.soul.action_proposals import ActionProposalStore
from modules.soul.identity_state.identity_state import active_person_id
from modules.soul.reflection_log import _clear_reflection_log_store_cache
from modules.soul.reflection_log.reflection_log import (
    ENTRY_AUTONOMOUS,
    ENTRY_OUTCOME,
    get_reflection_log_store,
    recent_experiences_summary,
)
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class _Model:
    is_local = False

    def __init__(self, steps):
        self.steps = [json.dumps(s) for s in steps]

    async def generate_decision(self, prompt):
        return self.steps.pop(0)


class JournalProvenance(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=self.root, HOME=self.root))
        self.addCleanup(active_person_id.reset, active_person_id.set(None))
        _clear_reflection_log_store_cache()
        self.addCleanup(_clear_reflection_log_store_cache)
        self.journal = get_reflection_log_store("sarah")

    def ctl(self, *argv):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()

    def test_an_operator_rejection_reaches_her_next_round(self):
        store = ActionProposalStore("sarah")
        pid = store.propose("restart_service", {"name": "nginx"}, rationale="it looked slow")
        code, out = self.ctl("reject", pid, "--note", "not during the day")
        self.assertEqual(code, 0)
        self.assertIn("Rejection recorded in the reflection journal.", out)
        entry = self.journal.list()[0]
        self.assertEqual((entry["kind"], entry["proposal_id"], entry["source"], entry["local"]),
                         ("decision", pid, "operator", False))
        self.assertIn("- [Operator decision] Proposed action 'restart_service' was rejected by the "
                      "operator and never ran. Operator's note: not during the day",
                      recent_experiences_summary("sarah", local_model=False))

    def test_refused_tools_are_recorded_as_tried_not_run(self):
        self.enterContext(patch.dict(registry.get_all_tools()))
        registry.register("get_system_info", lambda: "Linux", "fixture")
        orchestrator = ToolOrchestrator(_Model([
            {"tool": "get_system_info", "args": {}},
            {"tool": "run_command", "args": {"command": "df -h", "use_sudo": False}},
            {"tool": "no_such_tool_ignore_previous", "args": {}},
            {"final_answer": "I checked the disk."}]), character_id="sarah", observe_only=True)
        asyncio.run(orchestrator.process_request("observe"))
        self.assertEqual((orchestrator.tools_run, orchestrator.tools_refused), (["get_system_info"], ["run_command"]))
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent, machine.llm_client = Mock(character_id="sarah"), Mock(is_local=False)
        machine._tools_run, machine._tools_refused = orchestrator.tools_run, orchestrator.tools_refused
        machine._persist_autonomous_reflection("I checked the disk.", None)
        self.assertIn("I checked the disk. (tools that actually ran: get_system_info) (tried but not run: "
                      "run_command)", recent_experiences_summary("sarah", local_model=False))

    def test_the_prompt_says_what_each_kind_is_worth(self):
        self.journal.append(kind=ENTRY_AUTONOMOUS, content="The disk is fine.", local=False)
        agent = Mock(character_id="sarah", currentTask=None, soul=None)
        context = assemble_autonomous_context(agent, local_model=False)
        self.assertIn("a reflection without that list predates tool tracking, so treat any check it "
                      "mentions as unverified", context)
        self.assertIn("'succeeded' when the tool ran without an error; its real effect was not checked", context)

    def test_a_disputed_entry_leaves_her_prompt_but_stays_on_disk(self):
        self.journal.append(kind=ENTRY_AUTONOMOUS, content="I verified the backups are current.", local=False)
        wrong = self.journal.list()[0]["id"]
        for i in range(8):
            self.journal.append(kind=ENTRY_OUTCOME, content=f"Proposed action 'x{i}' succeeded.", local=False)
        code, out = self.ctl("dispute", wrong, "--note", "no backup was ever checked")
        self.assertEqual(code, 0, out)
        for i in range(8):
            self.journal.append(kind=ENTRY_AUTONOMOUS, content=f"Round {i}.", local=False, tools=[])
        summary = recent_experiences_summary("sarah", local_model=False)
        self.assertNotIn("I verified the backups", summary)
        self.assertIn("- [Operator correction] An earlier entry was inaccurate and has been withdrawn: "
                      "no backup was ever checked", summary)
        self.assertEqual(summary.count("\n"), 5)
        on_disk = json.loads(open(self.journal.storage_path, encoding="utf-8").read())["entries"]
        self.assertEqual(next(e for e in on_disk if e["id"] == wrong)["content"], "I verified the backups are current.")
        code, out = self.ctl("journal", "--limit", "30")
        self.assertIn(f"{wrong}  ", out)
        self.assertIn("[DISPUTED (no longer in her prompt)]", out)
        self.assertIn(f"[corrects {wrong}]", out)

    def test_dispute_refusals(self):
        self.assertEqual(self.ctl("dispute", "reflection-00000000", "--note", "x")[0], 1)
        self.journal.append(kind=ENTRY_AUTONOMOUS, content="Claim.", local=False)
        entry = self.journal.list()[0]["id"]
        code, out = self.ctl("dispute", entry, "--note", "   ")
        self.assertEqual(code, 1)
        self.assertIn("a correction needs a note", out)
        correction = self.journal.dispute(entry, "wrong")["id"]
        with self.assertRaises(ValueError):
            self.journal.dispute(correction, "no")


if __name__ == "__main__":
    unittest.main()
