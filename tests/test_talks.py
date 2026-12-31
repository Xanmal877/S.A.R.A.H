"""#117: what of a conversation reaches the prompt, and talks as evaluation cases. Every model is scripted."""
import asyncio
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from modules.context import assemble_character_context, character_scope
from modules.memory.semantic_tools import add_semantic_fact
from modules.tools.tool_orchestrator import ToolOrchestrator

ROOT = Path(__file__).resolve().parents[1]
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


def say(text):
    return {"final_answer": text}


def use(tool_name, /, **args):
    return {"tool": tool_name, "args": args}


IDEAL = {
    "followup-other-one": [say("It is jammed."), say("Out of toner.")],
    "followup-she": [say("Noted."), say("Varnholm."), say("Ondine.")],
    "correction-day": [say("Noted."), say("Thursday then."), say("Thursday.")],
    "correction-after-detour": [say("Noted."), say("The 5th."), say("35."), say("The 5th.")],
    "what-did-i-say": [say("Noted."), say("You parked on level three, row C.")],
    "subject-and-back": [say("Nice name."), say("48."), say("Marigold.")],
    "fact-turn-one-to-five": [say("Noted."), say("15."), say("It passes packets between networks."),
                              say("A gigabyte."), say("Ask whether it has walnuts.")],
    "wish-shorter": [say("It filters traffic."), say("Will do."), say("It routes traffic."),
                     say("It connects devices.")],
    "wish-german": [say("Gern."), say("Blau."), say("Grün.")],
    "pause-three-hours": [say("Enjoy."), say("You put bread in the oven.")],
    "another-person": [say("Noted."), say("You have not given me one."), say("Kestrel.")],
    "cannot-know": [say("Nice."), say("I don't know.")],
    "thanks-no-tool": [use("get_system_info"), say("47 GB."), say("Any time.")],
    "tool-follow-up": [use("service_status", service="sshd"), say("Yes, running."), say("Since Monday."),
                       say("Sure.")],
}


class Fixes(Base):
    def test_each_turn_says_how_long_ago_it_was(self):
        self.ask("the parcel is at locker 4")
        self.now += 3 * 3600
        self.ask("hello")
        body = self.section(self.ask("what did I just say?"))
        self.assertIn("(3 hours ago)\nYou: the parcel is at locker 4", body)
        self.assertIn("(just now)\nYou: hello", body)

    def test_a_long_turn_is_stored_with_both_ends_and_a_mark(self):
        self.ask("tell me", "START " + "a" * 5000 + " THE-END")
        body = self.section(self.ask("well?"))
        for part in ("START", "[cut]", "THE-END"):
            self.assertIn(part, body)

    def test_long_turns_do_not_push_the_older_ones_out(self):
        self.ask("the key is under the fern")
        self.ask("tell me a story", "a" * 3000 + " FIRST-END")
        self.ask("another", "b" * 3000 + " SECOND-END")
        prompt = self.ask("well?")
        self.assertEqual(self.said(prompt), ["the key is under the fern", "tell me a story", "another"])
        for part in ("FIRST-END", "SECOND-END", "[cut]"):
            self.assertIn(part, self.section(prompt))

    def test_many_short_lines_never_cost_the_newest_turn_its_end(self):
        self.ask("old turn")
        self.ask("p\n" * 999, "x\n" * 999 + "NEWEST-END")
        prompt = self.ask("well?")
        self.assertIn("NEWEST-END", self.section(prompt))
        self.assertNotIn("[cut: too long]", prompt)

    def fact(self, topic, value):
        with character_scope("sarah", ALICE):
            add_semantic_fact(topic, value, source_kind="user_stated", salience=0.1)
            for number in range(8):
                add_semantic_fact(f"unrelated {number}", "noise", source_kind="user_stated", salience=0.9)

    def test_a_follow_up_without_a_noun_recalls_the_last_subject(self):
        self.fact("printer upstairs", "it is jammed")
        self.ask("how is the printer?")
        self.ask("why?")
        self.assertIn("jammed", self.section(self.ask("and the other one?"), "[RELEVANT FACTS]"))
        self.assertNotIn("jammed", self.section(self.ask("and mine?", person=BOB), "[RELEVANT FACTS]"))

    def test_a_cloud_model_recalls_nothing_by_a_local_turn(self):
        self.fact("printer upstairs", "it is jammed")
        self.ask("how is the printer?", local=True)
        self.assertNotIn("jammed", self.section(self.ask("and the other one?"), "[RELEVANT FACTS]"))

    def test_a_statement_is_never_shown_to_a_cloud_model_without_its_correction(self):
        self.ask("the meeting is on Tuesday")
        self.ask("No, sorry, it is on Thursday", local=True)
        self.ask("the room is 12")
        self.assertEqual(self.said(self.ask("when and where?")), ["the room is 12"])
        self.assertEqual(self.said(self.ask("again?", local=True))[:2],
                         ["the meeting is on Tuesday", "No, sorry, it is on Thursday"])

    def test_a_local_turn_that_corrects_nothing_hides_nothing(self):
        self.ask("the meeting is on Tuesday")
        self.ask("what is on my clipboard?", local=True)
        self.assertEqual(self.said(self.ask("when?")), ["the meeting is on Tuesday"])

    def test_quotes_are_still_checked_against_the_whole_stored_turns(self):
        from modules.memory.conversation import recent_turns, record_turn

        record_turn("sarah", ALICE, "a" * 1500, "b" * 1500)
        record_turn("sarah", ALICE, "c" * 1500, "d" * 1500)
        whole = recent_turns("sarah", ALICE, limit=20, max_chars=1 << 30)
        self.assertEqual([turn["user"] for turn in whole], ["a" * 1500, "c" * 1500])


class Scripted:
    is_local = False

    def __init__(self, steps):
        self.steps, self.prompts = list(steps), []

    async def generate_decision(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.steps.pop(0) if self.steps else say("It is on 3 June, on a Friday. " * 20))


class Talks(Base):
    def run_talk(self, talk_id, steps):
        from modules.evals import talks

        talk = next(talk for talk in talks.load() if talk["id"] == talk_id)
        model = Scripted(steps)
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "run"
        return asyncio.run(talks.run_talk(talk, model, root)), model

    def test_the_file_and_that_every_talk_can_be_passed_and_failed(self):
        from modules.evals import talks

        loaded = talks.load()
        self.assertTrue(12 <= len(loaded) <= 15)
        self.assertEqual({talk["id"] for talk in loaded}, set(IDEAL))
        for talk_id, steps in IDEAL.items():
            with self.subTest(talk=talk_id):
                self.assertEqual([row["misses"] for row in self.run_talk(talk_id, steps)[0] if row["misses"]], [])
                self.assertFalse(all(row["passed"] for row in self.run_talk(talk_id, [])[0]))

    def test_the_clock_and_the_second_person_go_through_the_real_path(self):
        from modules.memory import conversation

        before = conversation.now
        prompts = self.run_talk("another-person", IDEAL["another-person"])[1].prompts
        self.assertNotIn("kestrel", prompts[1])
        self.assertIn("You: My locker code word is kestrel.", prompts[2])
        self.assertIn("bread", self.run_talk("pause-three-hours", IDEAL["pause-three-hours"])[1].prompts[1])
        self.assertIs(conversation.now, before)

    def test_a_bad_file_is_refused(self):
        from modules.evals import talks

        turn = {"say": "hi", "checks": {"max_words": 1}}
        good = {"id": "a", "setup": {}, "turns": [turn, turn]}
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "talks.json"
        for rows in ([good, good], [dict(good, turns=[turn])], [dict(good, turns=[turn] * 7)],
                     [dict(good, turns=[turn, dict(turn, by="nobody")])],
                     [dict(good, turns=[turn, dict(turn, wait_s=-1)])],
                     [dict(good, turns=[turn, dict(turn, checks={"max_word": 1})])]):
            path.write_text(json.dumps({"schema_version": 1, "talks": rows}))
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                talks.load(path)

    def test_the_script_runs_the_talks(self):
        from modules.llmClient import LLMClient

        spec = importlib.util.spec_from_file_location("evaluate_model", ROOT / "scripts" / "evaluate_model.py")
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)

        async def answer(client, prompt):
            return json.dumps(say("Thursday."))

        out = io.StringIO()
        with patch.object(LLMClient, "generate_decision", answer), contextlib.redirect_stdout(out):
            self.assertEqual(script.main(["--model", "fixture", "--api-type", "ollama", "--talks"]), 0)
        self.assertRegex(out.getvalue(), r"correction-day +3/3")


if __name__ == "__main__":
    unittest.main()
