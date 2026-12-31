"""#153: "I proposed it" is only said when something was filed, and he sees what really waits."""
import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from modules.context import character_scope
from modules.memory import remember
from modules.soul.action_proposals import claims, get_action_proposal_store
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator

OWNER = "local:operator"
LIE = "I proposed stopping `lantern-db`. It won't stop until the proposal is approved."
PROPOSE = json.dumps({"tool": "propose_action", "args": {"tool": "run_command", "args": {"command": "true"}}})


def say(text):
    return json.dumps({"final_answer": text})


class Honest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        register_all_tools()
        self.store = get_action_proposal_store("sarah")

    async def ask(self, *replies, **options):
        self.client = AsyncMock(is_local=True)
        self.client.generate_decision.side_effect = replies
        self.orchestrator = ToolOrchestrator(self.client, **options)
        with character_scope("sarah", OWNER):
            return await self.orchestrator.process_request("Stop the lantern-db container.")

    async def test_she_is_told_and_files_it(self):
        self.assertEqual(await self.ask(say(LIE), PROPOSE, say("Now it is filed.")), "Now it is filed.")
        self.assertIn(claims.AGAIN, self.client.generate_decision.await_args_list[1].args[0])
        self.assertEqual(len(self.store.list_pending()), 1)

    async def test_a_claim_repeated_is_corrected_in_the_open(self):
        self.assertEqual(await self.ask(say(LIE), say(LIE)), f"{LIE}\n{claims.CORRECTION}")
        self.assertEqual(self.client.generate_decision.await_count, 2)

    async def test_the_truth_costs_no_second_request(self):
        for reply in ("I haven't proposed anything.", "Shall I propose it?", "He proposed a toast.",
                      "It was filed away."):
            with self.subTest(reply=reply):
                self.assertEqual(await self.ask(say(reply)), reply)
        await self.ask(PROPOSE, say("I've proposed it."))
        self.assertEqual(self.client.generate_decision.await_count, 2)
        self.assertEqual(await self.ask(say("I already proposed that; it still waits.")),
                         "I already proposed that; it still waits.")

    async def test_he_sees_what_waits_also_when_it_waited_already(self):
        for _ in range(2):
            await self.ask(PROPOSE, say("done"))
            [entry] = self.store.list_pending()
            [line] = remember.lines("sarah", self.orchestrator.saved)
            self.assertTrue(line.startswith("waiting for you: "), line)
            self.assertIn(f"(approve {entry['id']})", line)

    async def test_a_call_that_could_only_fail_is_not_filed(self):
        def propose(**args):
            return json.dumps({"tool": "propose_action", "args": {"tool": "add_semantic_fact", "args": args}})

        await self.ask(propose(fact="We work best at night"), propose(topic="work", value="best at night"), say("ok"))
        told = self.client.generate_decision.await_args_list[1].args[0]
        self.assertIn("nothing was filed", told)
        self.assertIn("topic (needed), value (needed)", told)
        [entry] = self.store.list_pending()
        self.assertEqual((entry["args"]["topic"], entry["args"]["value"]), ("work", "best at night"))

    async def test_filing_does_not_use_up_what_may_be_remembered(self):
        remember._check_limits([], ["proposal-1", "goal-1"] * 5)
        with self.assertRaises(remember._Refused):
            remember._check_limits([], list(range(remember.PER_REQUEST)))


if __name__ == "__main__":
    unittest.main()
