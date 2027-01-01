"""#171: how she is with him comes from his own text about her, and nobody else is answered that way."""
import asyncio
import json
import unittest

from modules.context import character_scope
from modules.evals import voice
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_lean_prompt import Case, Model


class WithHim(Case):
    def prompt(self, person, **options):
        orchestrator = ToolOrchestrator(Model(is_local=False), character_id="sarah", **options)
        with character_scope("sarah", person):
            asyncio.run(orchestrator.process_request("hello"))
        return orchestrator.llm_client.prompts[0]

    def test_only_he_gets_it_and_once(self):
        part = voice.style_prompt("sarah", with_owner=True).strip()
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
        self.assertIn(["enough, drop it", "Dropped."], data["examples"])
        self.assertNotIn("\u2014", json.dumps(data, ensure_ascii=False))

    def test_a_character_without_it_gets_nothing(self):
        self.assertEqual(voice.style_prompt("saki", with_owner=True), "")


if __name__ == "__main__":
    unittest.main()
