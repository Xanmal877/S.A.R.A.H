"""Live on December 30: approved and told to go ahead, she guessed the arguments, was refused and filed it again."""
import functools
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from modules.context import character_scope
from modules.memory import local_mark
from modules.soul.action_proposals import get_action_proposal_store
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry

OWNER = "local:operator"
APPROVED = {"title": "Check the clock", "rationale": "He asked for it"}
DONE = json.dumps({"final_answer": "done"})


class GoAhead(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        register_all_tools()
        self.ran = []

        tool = registry.get_tool("create_goal")

        @functools.wraps(tool["func"])
        def create_goal(**args):
            self.ran.append({key: args[key] for key in APPROVED if key in args})
            return "Created."
        self.enterContext(patch.dict(tool, {"func": create_goal}))
        self.store = get_action_proposal_store("sarah")

    def approved(self, person=OWNER, marked=False):
        with character_scope("sarah", person), local_mark.scope(True, marked):
            found = self.store.propose("create_goal", dict(APPROVED))
        self.store.approve(found)
        return found

    async def go_ahead(self, proposal_id, *calls, person=OWNER, local=True):
        client = AsyncMock(is_local=local)
        client.generate_decision.side_effect = [
            *(json.dumps({"tool": "create_goal", "args": {**args, "proposal_id": proposal_id}}) for args in calls), DONE]
        with character_scope("sarah", person):
            await ToolOrchestrator(client).process_request("I approved it, go ahead.")
        return client.generate_decision.await_args_list[1].args[0]

    async def test_a_wrong_guess_is_told_what_was_approved_and_the_exact_call_runs_once(self):
        found = self.approved()
        told = await self.go_ahead(found, {"title": "Check the clock"}, APPROVED, APPROVED)
        self.assertIn("He asked for it", told)
        self.assertIn("do not propose it again", told)
        self.assertEqual(self.ran, [APPROVED])

    async def test_a_guess_never_runs(self):
        found = self.approved()
        await self.go_ahead(found, {"title": "Something else"})
        self.assertEqual((self.ran, self.store.get(found)["status"]), ([], "approved"))

    async def test_marked_arguments_are_not_shown_to_a_cloud_model(self):
        told = await self.go_ahead(self.approved(marked=True), {"title": "x"}, local=False)
        self.assertNotIn("He asked for it", told)
        self.assertIn("sarah_ctl.py run", told)

    async def test_another_caller_is_not_told_what_a_general_proposal_says(self):
        told = await self.go_ahead(self.approved(person=None), {"title": "x"}, person="discord:7")
        self.assertNotIn("He asked for it", told)


if __name__ == "__main__":
    unittest.main()
