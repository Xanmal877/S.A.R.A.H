"""#183: asked for plainly and low in risk is done, without a second yes; everything else keeps it."""
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from modules import operator_stop
from modules.context import character_scope
from modules.inbox import store as inbox_store
from modules.soul.action_proposals import get_action_proposal_store
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator

OWNER = "local:operator"


def call(tool, /, **args):
    return json.dumps({"tool": tool, "args": args})


def propose(tool, args=None):
    return call("propose_action", tool=tool, args={} if args is None else args)


DONE = json.dumps({"final_answer": "Nothing further."})
MILK = "Add milk to my list."
LIVE_MILK = propose("add_inbox_item", {"item": "milk"})


class Chat(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        register_all_tools()

    async def say(self, text, *replies, person=OWNER, **options):
        client = AsyncMock(is_local=False)
        client.generate_decision.side_effect = [*replies, DONE]
        self.orchestrator = ToolOrchestrator(client, **options)
        with character_scope("sarah", person):
            self.reply = await self.orchestrator.process_request(text)
        return [entry.args[0] for entry in client.generate_decision.await_args_list]

    def inbox(self, person=OWNER):
        return [item["text"] for item in inbox_store.items("sarah", person)]

    def pending(self):
        return [(row["tool"], row["args"]) for row in get_action_proposal_store("sarah").list_pending(limit=None)]


class ProposingWhatNeedsNoApproval(Chat):
    async def test_the_live_decision_for_milk(self):
        await self.say(MILK, LIVE_MILK)
        self.assertEqual((self.inbox(), self.pending()), (["milk"], []))
        self.assertEqual((self.orchestrator.tools_run, self.orchestrator._filed), (["add_inbox_item"], []))
        self.assertEqual(self.reply, "Nothing further.")

    async def test_arguments_as_json_text(self):
        await self.say(MILK, propose("add_inbox_item", json.dumps({"text": "milk", "kind": "idea"})))
        self.assertEqual((self.inbox(), self.pending()), (["milk"], []))

    async def test_wrong_names_are_told_with_the_right_ones(self):
        prompts = await self.say(MILK, propose("add_inbox_item", {"item": "milk", "list": "shopping"}),
                                 call("add_inbox_item", text="milk"))
        self.assertIn("text", prompts[1].split("TOOL: ")[-1])
        self.assertEqual((self.inbox(), self.pending()), (["milk"], []))

    async def test_unreadable_arguments_are_not_taken_as_the_text(self):
        await self.say(MILK, propose("add_inbox_item", '{"text": "milk"'))
        self.assertEqual((self.inbox(), self.pending()), ([], []))

    async def test_a_direct_call_takes_no_other_name(self):
        await self.say(MILK, call("add_inbox_item", item="milk"))
        self.assertEqual(self.inbox(), [])

    async def test_an_unattended_round_still_files(self):
        await self.say(MILK, propose("add_inbox_item", {"text": "milk"}), observe_only=True, person=None)
        self.assertEqual((self.inbox(), self.orchestrator.tools_run), ([], ["propose_action"]))

    async def test_the_checks_of_a_direct_call_hold(self):
        await self.say(MILK, LIVE_MILK, allowed_tools={"propose_action"})
        self.assertEqual((self.inbox(), self.pending()), ([], []))
        operator_stop.stop("test")
        await self.say(MILK, LIVE_MILK)
        self.assertEqual((self.inbox(), self.orchestrator.tools_run), ([], []))

    async def test_what_needs_approval_is_still_filed(self):
        await self.say("Restart nginx.", propose("restart_service", {"service": "nginx"}))
        self.assertEqual((self.pending(), self.orchestrator._filed),
                         ([("restart_service", {"service": "nginx"})], ["propose_action"]))


if __name__ == "__main__":
    unittest.main()
