"""Live daemon run, Dec 24: on Luna, autonomous reflections said "I attempted a
general system, failed-service and recent-change review, but no observation
results were returned" when only list_pending_actions (or nothing) had run.
The journal now records which tools really ran, the daemon line and the next
round's [RECENT EXPERIENCES] show it, and refused calls do not count."""
import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import modules.tools.init_tools  # noqa: F401 - registers the real tools
from modules.soul.reflection_log.reflection_log import (
    ENTRY_AUTONOMOUS,
    get_reflection_log_store,
    recent_experiences_summary,
)
from modules.soul.identity_state.identity_state import active_person_id
from mainAgent import SarahStateMachine
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class _Model:
    is_local = False

    def __init__(self, steps):
        self.steps = [json.dumps(s) for s in steps]

    async def generate_decision(self, prompt):
        return self.steps.pop(0)


class ToolsThatRan(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())))
        self.addCleanup(active_person_id.reset, active_person_id.set(None))
        self.enterContext(patch.dict(registry.get_all_tools()))
        registry.register("get_system_info", lambda: "Linux", "fixture")
        registry.register("run_command", lambda command, use_sudo=False: "ran", "fixture")

    def run_round(self, steps, **config):
        orchestrator = ToolOrchestrator(_Model(steps), character_id="sarah", **config)
        reply = asyncio.run(orchestrator.process_request("observe"))
        return orchestrator, reply

    def test_only_executed_tools_count(self):
        orchestrator, _ = self.run_round([
            {"tool": "get_system_info", "args": {}},
            {"tool": "run_command", "args": {"command": "uptime", "use_sudo": False}},
            {"tool": "get_clipboard", "args": {}},
            {"final_answer": "I checked the system, ran uptime and read the clipboard."}])
        self.assertEqual(orchestrator.tools_run, ["get_system_info"])
        orchestrator, _ = self.run_round([{"final_answer": "I reviewed everything."}], observe_only=True)
        self.assertEqual(orchestrator.tools_run, [])

    def test_the_journal_and_the_next_round_see_what_ran(self):
        store = get_reflection_log_store("sarah")
        store.append(kind=ENTRY_AUTONOMOUS, content="I attempted a full review.", local=False, tools=[])
        store.append(kind=ENTRY_AUTONOMOUS, content="Pending list is empty.", local=False,
                     tools=["list_pending_actions", "list_pending_actions"])
        store.append(kind=ENTRY_AUTONOMOUS, content="Older entry.", local=False)
        summary = recent_experiences_summary("sarah", local_model=False)
        self.assertIn("I attempted a full review. (tools that actually ran: none)", summary)
        self.assertIn("Pending list is empty. (tools that actually ran: list_pending_actions)", summary)
        self.assertIn("- [Autonomous reflection] Older entry.\n", summary + "\n")
        self.assertEqual(store.list()[1]["tools"], ["list_pending_actions"])

    def test_the_daemon_journals_what_ran(self):
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.llm_client = Mock(is_local=False)
        machine.agent = Mock(character_id="sarah")
        machine._tools_run = ["list_pending_actions"]
        machine._persist_autonomous_reflection("Nothing pending.", None)
        self.assertEqual(get_reflection_log_store("sarah").list()[0]["tools"], ["list_pending_actions"])


if __name__ == "__main__":
    unittest.main()
