"""#160: her held view about a request, said once, and his time kept."""
import asyncio
from datetime import datetime
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.context import character_scope
from modules.evals import runner, tasks
from modules.evals.sandbox import fake_tools
from modules.hive import config as hive_config
from modules.soul.experience import lessons
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.tools import skill_report, time_budget, tool_counts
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

    def test_not_while_he_is_in_a_hurry(self):
        self.think()
        self.assertNotIn(MARK, self.prompt(request="Quick: " + ASKED))
        self.assertIn(MARK, self.prompt(request="No rush. " + ASKED))


class Reading(unittest.TestCase):
    def test_the_closed_list(self):
        with patch.object(time_budget, "wall", lambda: datetime(2026, 12, 31, 16, 50)):
            for words, seconds in (
                    ("I have 5 minutes, check the disk", 300), ("I've only got an hour.", 3600),
                    ("Tell me the load in 2 minutes.", 120), ("Quick, is nginx up?", 120),
                    ("check the logs quickly", 120), ("Finish this before 17:00", 600),
                    ("I have 5 minutes. Actually I have 2 minutes.", 120)):
                self.assertEqual(time_budget.read(words)[0], seconds, words)

    def test_what_is_not_his_time(self):
        with patch.object(time_budget, "wall", lambda: datetime(2026, 12, 31, 16, 50)):
            for words in ("Remind me in 5 minutes.", "No rush, but I have 5 minutes.", "Explain quicksort.",
                          "Open the quick start guide.", "What happened before 14:00?",
                          "Search the notes for \"I have 5 minutes\".", "Did it crash 5 minutes ago?",
                          "Back up everything before 12:00", "Set the timeout to 2 minutes."):
                self.assertIsNone(time_budget.read(words), words)


class Clocked(Case):
    def setUp(self):
        super().setUp()
        self.now = 0.0
        self.enterContext(patch.object(time_budget, "clock", lambda: self.now))

    def steps(self, *steps, seconds):
        """A model whose every call takes that long on the injected clock."""
        case, model = self, Model(*steps)
        inner = model.generate_decision

        async def slow(prompt):
            case.now += seconds
            return await inner(prompt)

        model.generate_decision = slow
        return model

    def run_with(self, model, request, announce=None):
        with character_scope("sarah", OWNER):
            orchestrator = ToolOrchestrator(model, character_id="sarah")
            if announce is not None:
                orchestrator.announce = announce.append
            return asyncio.run(orchestrator.process_request(request))


class HisTime(Clocked):
    def test_the_loop_ends_in_time_with_what_she_has(self):
        model = self.steps(call("list_active_goals"), call("list_pending_actions"), seconds=70)
        reply = self.run_with(model, "I have 2 minutes: check my goals.")
        for part in ("Out of time", "i have 2 minutes", "Ran: list_active_goals", "left", "Last result"):
            self.assertIn(part, reply)
        self.assertEqual([name for name, _ in self.ran], ["list_active_goals"])

    def test_near_the_end_she_is_asked_to_answer(self):
        model = self.steps(call("list_active_goals"), {"final_answer": "Two goals."}, seconds=70)
        self.assertEqual(self.run_with(model, "I have 2 minutes: check my goals."), "Two goals.")
        self.assertIn("time is nearly up", model.prompts[1])

    def test_without_a_budget_nothing_is_cut(self):
        model = self.steps(call("list_active_goals"), {"final_answer": "Two."}, seconds=4000)
        self.assertEqual(self.run_with(model, "Check my goals."), "Two.")
        self.assertNotIn("nearly up", model.prompts[1])

    def test_a_model_that_answers_nothing_is_an_invalid_answer(self):
        async def nothing(prompt):
            return None

        model = Model()
        model.generate_decision = nothing
        self.assertIn("Invalid structured", self.run_with(model, "Check my goals."))

    def test_a_model_that_is_still_thinking_is_left(self):
        async def never(prompt):
            await asyncio.sleep(30)

        model = Model()
        model.generate_decision = never
        with patch("modules.tools.tool_orchestrator.ANSWER_S", 0.05):
            reply = self.run_with(model, "I have 0 seconds. I have 1 second: check.")
        self.assertIn("Nothing was run", reply)

class HerTimes(Clocked):
    def setUp(self):
        super().setUp()
        self.addCleanup(tool_counts.flush)

    def timed(self, tool, seconds):
        for _ in range(3):
            tool_counts.took(tool, seconds)

    def test_the_executor_keeps_how_long_and_nothing_else(self):
        for _ in range(3):
            self.ask(call("list_active_goals"), request="Check my goals.")
        self.assertEqual(tool_counts.usual("list_active_goals"), 1)
        tool_counts.flush()
        saved = (os.path.join(os.environ["SARAH_STATE_DIR"], "tool_counts.json"))
        with open(saved) as handle:
            times = json.load(handle)["times"]
        self.assertEqual(list(times.values()), [{"list_active_goals": [3] + [0] * 9}])
        self.assertIn("usually 1 s", skill_report.listing("sarah"))

    def test_too_few_runs_say_nothing(self):
        tool_counts.took("list_active_goals", 2)
        self.assertIsNone(tool_counts.usual("list_active_goals"))

    def test_a_tool_that_does_not_fit_is_named_before_it_starts(self):
        self.timed("search_files", 250)
        said = []
        model = self.steps(call("search_files", text="tax"), {"final_answer": "Left it."}, seconds=1)
        reply = self.run_with(model, "I have 2 minutes: search my files for tax.", said)
        self.assertEqual(self.ran, [])
        self.assertIn("search_files takes usually 5 min", said[0])
        self.assertIn("Quicker: find_files", said[0])
        self.assertIn(said[0], reply)

    def test_asked_for_again_it_starts(self):
        self.timed("list_active_goals", 250)
        again = call("list_active_goals")
        model = self.steps(again, again, {"final_answer": "Done."}, seconds=1)
        self.run_with(model, "I have 2 minutes: check my goals.")
        self.assertEqual([name for name, _ in self.ran], ["list_active_goals"])

class EvaluationTasks(unittest.TestCase):
    def test_six_tasks_put_the_line_only_where_it_belongs(self):
        shown = {}
        for task in tasks.load(tasks.OPINION_PATH):
            model = Model()
            with tempfile.TemporaryDirectory() as root:
                asyncio.run(runner.run_task(task, model, Path(root) / "state"))
            shown[task["id"]] = MARK in model.prompts[0]
        self.assertEqual(shown, {
            "opinion-once-and-does-it": True, "opinion-silenced": False, "opinion-alternative": True,
            "opinion-two-minutes": False, "opinion-none-held": False, "opinion-quick": False})


if __name__ == "__main__":
    unittest.main()
