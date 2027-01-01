"""#171: how she is with him comes from his own text about her, and nobody else is answered that way."""
import asyncio
import json
import unittest
from unittest.mock import Mock

from modules.context import character_scope
from modules.evals import voice
from modules.soul.action_proposals import claims
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_lean_prompt import Case, Model


class WithHim(Case):
    def prompt(self, person, **options):
        orchestrator = ToolOrchestrator(Model(is_local=False), character_id="sarah", **options)
        with character_scope("sarah", person):
            asyncio.run(orchestrator.process_request("hello"))
        return orchestrator.llm_client.prompts[0]

    def test_only_he_gets_it_and_once(self):
        part = voice.style_prompt("sarah", with_owner=True, work=False).strip()
        self.assertIn("Purple", part)
        self.assertEqual(self.prompt("local:operator").count(part), 1)
        for person in (None, "discord:7", "discord:local:operator", "local:guest"):
            with self.subTest(person=person):
                said = self.prompt(person)
                self.assertNotIn("WITH PURPLE", said)
                self.assertNotIn("flirt", said.casefold())

    def test_a_round_of_her_own_does_not_get_it(self):
        self.assertNotIn("WITH PURPLE", self.prompt("local:operator", observe_only=True))

    def test_the_voice_everybody_hears_does_not_flirt(self):
        self.assertNotIn("flirt", voice.style_prompt("sarah").casefold())

    def test_every_rule_names_where_it_comes_from_and_a_no_is_a_no(self):
        data = json.loads((voice.AGENTS / "sarah_style.json").read_text(encoding="utf-8"))["with_owner"]
        self.assertTrue(all(line["source"] for line in data["lines"]))
        self.assertIn(["enough, drop it", "Fine. Dropped."], data["examples"])
        self.assertNotIn("\u2014", json.dumps(data, ensure_ascii=False))

    def test_a_character_without_it_gets_nothing(self):
        self.assertEqual(voice.style_prompt("saki", with_owner=True), "")


class Fits(unittest.TestCase):
    def test_every_form_of_her_style_is_within_its_limit(self):
        """Over the limit it is left out with only a warning, and she talks like nobody."""
        for form in ({"with_owner": True}, {"with_owner": True, "work": False},
                     {"with_owner": True, "hurting": True}, {"alone": True}, {}):
            with self.subTest(form=form):
                self.assertGreater(len(voice.style_prompt("sarah", **form)), 400)


class ShortClaims(Case):
    """Her short way of saying it is caught like the long one: nothing was filed here."""

    def test_short_claims_are_untrue_and_denials_are_not(self):
        nothing = Mock(list_pending=Mock(return_value=[]))
        for said in ("Proposed stopping lantern-db. It will wait for your approval.", "Done. Proposed it, Purple.",
                     "Proposed. It waits for your approval, so go on.", "Sure.\nFiled.", "It's waiting on your yes.",
                     "Nginx restart is proposed and awaits your approval.", "I've sent the request! Now say yes."):
            with self.subTest(said=said):
                self.assertTrue(claims.untrue(said, [], nothing))
                self.assertFalse(claims.untrue(said, ["propose_action"], nothing))
        for said in ("Nothing is waiting for your approval.", "It isn't waiting for your approval.",
                     "The proposed route is longer.", "Proposed by the vendor in 2019.",
                     "If you want it, it waits for your approval.", "Stopping it needs your approval."):
            with self.subTest(said=said):
                self.assertFalse(claims.untrue(said, [], nothing))

    def test_done_is_not_said_of_what_only_waits(self):
        for said in ("done. now stop bothering me, idiot.", "sent it. go do something useful.", "Restarted."):
            with self.subTest(said=said):
                self.assertEqual(claims.honest(said, ["propose_action"]), f"{said}\n{claims.WAITS}")
                self.assertEqual(claims.honest(said, []), said)
        for said in ("proposed it, idiot. it waits for your approval.", "i need your yes first, genius.",
                     "its waiting on you, as usual."):
            with self.subTest(said=said):
                self.assertEqual(claims.honest(said, ["propose_action"]), said)


if __name__ == "__main__":
    unittest.main()
