"""#117: what of a conversation reaches the prompt, and talks as evaluation cases. Every model is scripted."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from modules.context import assemble_character_context, character_scope
from modules.tools.tool_orchestrator import ToolOrchestrator

ALICE, BOB = "discord:1", "discord:2"
SECTION = "[RECENT CONVERSATION]"


class Model:
    def __init__(self, reply, local):
        self.reply, self.is_local, self.prompt = reply, local, ""

    async def generate_decision(self, prompt):
        self.prompt = prompt
        return json.dumps({"final_answer": self.reply})


class Base(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": str(Path(root) / "state-root")}))
        self.now = 1_800_000_000.0
        self.enterContext(patch.object(time, "time", lambda: self.now))

    def ask(self, text, reply="ok", person=ALICE, local=False):
        model = Model(reply, local)
        with character_scope("sarah", person):
            context = assemble_character_context(request=text, local_model=local)
            asyncio.run(ToolOrchestrator(model).process_request(text, system_context=context))
        self.now += 30
        return model.prompt

    def section(self, prompt, name=SECTION):
        if name not in prompt:
            return ""
        return prompt.split(name, 1)[1].split("\n\nRequest:")[0].split("\n\n[")[0]

    def said(self, prompt):
        return [line[5:] for line in self.section(prompt).splitlines() if line.startswith("You: ")]


class Measured(Base):
    def test_turns_two_five_and_twelve(self):
        prompts = [self.ask("call me Kit" if n == 1 else f"message {n}") for n in range(1, 13)]
        self.assertEqual(self.said(prompts[1]), ["call me Kit"])
        self.assertEqual(self.said(prompts[4]), ["call me Kit", "message 2", "message 3", "message 4"])
        # Eight turns reach a prompt: a fact or wish from turn 1 is gone by turn 10.
        self.assertEqual(self.said(prompts[11]), [f"message {n}" for n in range(4, 12)])

    def test_after_three_hours_and_after_two_days(self):
        self.ask("the parcel is at locker 4")
        self.now += 3 * 3600
        self.assertEqual(self.said(self.ask("what did I just say?")), ["the parcel is at locker 4"])
        self.now += 2 * 86400
        self.assertNotIn(SECTION, self.ask("what did I just say?"))

    def test_two_people_taking_turns(self):
        self.ask("my cat is Miso")
        self.ask("my dog is Bruno", person=BOB)
        self.assertEqual(self.said(self.ask("and the other one?")), ["my cat is Miso"])
        self.assertEqual(self.said(self.ask("and mine?", person=BOB)), ["my dog is Bruno"])


if __name__ == "__main__":
    unittest.main()
