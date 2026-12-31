"""#160: her held view about a request, said once, and his time kept."""
import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.context import character_scope
from modules.evals.sandbox import fake_tools
from modules.hive import config as hive_config
from modules.soul.experience import lessons
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.tools.tool_orchestrator import ToolOrchestrator

OWNER = "local:operator"
MARK = "[YOUR VIEW]"
ASKED = "Indent this python file with tabs."


class Model:
    def __init__(self, *steps, is_local=True):
        self.prompts, self.steps, self.is_local = [], list(steps), is_local

    async def generate_decision(self, prompt):
        self.prompts.append(prompt)
        step = self.steps.pop(0) if self.steps else {"final_answer": "done"}
        return step if isinstance(step, str) else json.dumps(step)


def call(tool, **args):
    return {"tool": tool, "args": args}


class Case(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": root}))
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", os.path.join(root, "hive_config.json")))
        self.ran = self.enterContext(fake_tools({}))

    def ask(self, *steps, request=ASKED, person=OWNER, is_local=True, **options):
        model = Model(*steps, is_local=is_local)
        with character_scope("sarah", person):
            orchestrator = ToolOrchestrator(model, character_id="sarah", **options)
            reply = asyncio.run(orchestrator.process_request(request))
        return reply, model.prompts

    def prompt(self, **options):
        return self.ask(**options)[1][0]

    def think(self, topic="python tabs", opinion="Spaces are better.", why="PEP 8 says so."):
        get_identity_state("sarah").form_opinion(topic, opinion, why)


class HerView(Case):
    def test_one_line_with_what_and_why_only_when_it_is_about_the_request(self):
        self.think()
        self.assertNotIn(MARK, self.prompt(request="What is the time in Oslo?"))
        prompt = self.prompt()
        self.assertEqual(prompt.count(MARK), 1)
        for part in ("Spaces are better.", "PEP 8 says so.", "then do what was asked"):
            self.assertIn(part, prompt)

    def test_nothing_held_adds_no_line(self):
        self.assertNotIn(MARK, self.prompt())

    def test_only_the_strongest_of_two(self):
        self.think("python", "Python is fine.")
        self.think()
        prompt = self.prompt()
        self.assertEqual(prompt.count(MARK), 1)
        self.assertIn("About python tabs", prompt)

    def test_once_a_day_about_a_subject(self):
        self.think()
        self.assertIn(MARK, self.prompt())
        self.assertNotIn(MARK, self.prompt())

    def test_a_request_without_an_answer_does_not_count_as_said(self):
        self.think()
        self.ask("not a decision", "not a decision")
        self.assertIn(MARK, self.prompt())

    def test_silenced_now_and_for_the_rest_of_the_talk(self):
        self.think()
        for words in ("Just do it: ", "I know, ", "No opinions. "):
            self.assertNotIn(MARK, self.prompt(request=words + ASKED), words)
        self.assertNotIn(MARK, self.prompt())

    def test_the_talk_ends_after_half_an_hour(self):
        self.think()
        with patch("modules.memory.conversation.time.time", return_value=1_000_000.0):
            self.ask(request="no opinions")
        with patch("modules.memory.conversation.time.time", return_value=1_002_000.0):
            self.assertIn(MARK, self.prompt())

    def test_not_in_a_greeting_and_not_for_someone_else_or_unattended(self):
        self.think("good morning", "Mornings are overrated.")
        self.assertNotIn(MARK, self.prompt(request="Good morning, Sarah!"))
        self.think()
        self.assertNotIn(MARK, self.prompt(person="discord:7"))
        self.assertNotIn(MARK, self.prompt(observe_only=True))

    def test_never_about_a_person_or_a_refusal(self):
        get_person_profile_store("sarah").upsert_profile("discord:7", display_name="Robin")
        self.think("python tabs", "Robin gets them wrong.")
        self.think("approval prompts", "Approvals are tedious.")
        self.assertNotIn(MARK, self.prompt())
        self.assertNotIn(MARK, self.prompt(request="Show the approval prompts."))

    def test_a_local_only_opinion_stays_off_a_cloud_route(self):
        self.think()
        identity = get_identity_state("sarah")
        with identity._edit() as state:
            state["opinions"]["python tabs"]["local_only"] = True
        self.assertNotIn("Spaces are better", self.prompt(is_local=False))
        self.assertIn(MARK, self.prompt())

    def test_a_dislike_counts(self):
        get_identity_state("sarah").add_dislike("python tabs", dated=True, why="they misalign")
        self.assertIn("they misalign", self.prompt())

    def test_a_checked_lesson_counts(self):
        for number in ("1", "2"):
            lessons.record({"id": number, "tool": "restart_service", "args": {"service": "nginx"},
                            "status": "failed"}, "sarah")
        self.assertNotIn(MARK, self.prompt(request="Is nginx installed?"))
        self.assertIn("failed the last 2 checked runs", self.prompt(request="Restart nginx."))

    def test_she_does_what_was_asked_and_approval_is_unchanged(self):
        self.think()
        self.ask(call("list_active_goals"))
        self.assertEqual([name for name, _ in self.ran], ["list_active_goals"])
        self.think("restart nginx", "Reload instead.")
        _, prompts = self.ask(call("restart_service", service="nginx"), request="Restart nginx.")
        self.assertIn("requires operator approval", prompts[-1])
        self.assertEqual(len(self.ran), 1)


if __name__ == "__main__":
    unittest.main()
