"""One mistake with a tool per request is explained to her; nothing invalid runs (owner's yes, December 30)."""
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from modules.soul.action_proposals import get_action_proposal_store
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry

DONE = json.dumps({"final_answer": "done"})


def call(tool, **args):
    return json.dumps({"tool": tool, "args": args})


class OneCorrection(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        register_all_tools()
        self.ran = []
        for name in ("service_status", "restart_service"):
            self.enterContext(patch.dict(registry.get_tool(name), {"func": self.fake(name)}))

    def fake(self, name):
        def run(service: str) -> str:
            self.ran.append((name, service))
            return "active"
        return run

    async def ask(self, *replies):
        self.client = AsyncMock()
        self.client.generate_decision.side_effect = replies
        reply = await ToolOrchestrator(self.client).process_request("how is the web service")
        return reply, self.client.generate_decision.await_count

    def told(self, number=1):
        return self.client.generate_decision.await_args_list[number].args[0]

    async def test_a_missing_detail_is_named_and_the_second_try_runs(self):
        self.assertEqual(await self.ask(call("service_status"), call("service_status", service="web"), DONE), ("done", 3))
        self.assertEqual(self.ran, [("service_status", "web")])

    async def test_an_unknown_tool_is_named(self):
        self.assertEqual(await self.ask(call("service_state", service="web"), DONE), ("done", 2))
        self.assertIn("no tool with this name", self.told())

    async def test_the_second_mistake_ends_it_whatever_the_first_was(self):
        for first in (call("service_status"), call("service_state"), "{"):
            with self.subTest(first=first):
                reply, asked = await self.ask(first, call("no_such_tool"), call("service_status", service="web"), DONE)
                self.assertEqual((reply, asked), ("Error: Unregistered tool.", 2))
        self.assertEqual(self.ran, [])

    async def test_a_garbled_answer_after_a_tool_ran_is_not_tried_again(self):
        reply, asked = await self.ask(call("service_status", service="web"), "{", DONE)
        self.assertEqual((reply, asked, len(self.ran)), ("Error: Invalid structured model response.", 2, 1))

    async def test_a_corrected_change_still_needs_approval(self):
        await self.ask(call("restart_service"), call("restart_service", service="web"), DONE)
        self.assertEqual(self.ran, [])

    async def test_a_mistake_does_not_use_up_an_approval(self):
        store = get_action_proposal_store("sarah")
        proposal_id = store.propose("restart_service", {"service": "web"}, rationale="it hangs")
        store.approve(proposal_id)
        reply, _ = await self.ask(call("restart_service", proposal_id=proposal_id),
                                  call("restart_service", service="web", proposal_id=proposal_id), DONE)
        self.assertEqual((reply, self.ran), ("done", [("restart_service", "web")]))


if __name__ == "__main__":
    unittest.main()
