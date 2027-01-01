"""Her own questions, chosen by the bits she expects to learn per round (#159)."""
import contextlib
import io
import math
import os
import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import sarah_ctl
from modules.memory import provenance
from modules.soul.goals import commitment, controls, get_goal_store, own_goals, roots, rounds, worth

try:
    from modules.soul.goals import answers
except ImportError:  # the old code: each test below then fails on its own
    answers = None

NOW = datetime(2027, 1, 4, 9, 0)
EAGER = {"purpose": 1.0, "explore": 1.0, "social_need": 1.0, "recreation": 1.0, "rest": 1.0}
NO_FAILURES = "0 loaded units listed."
FAILED = "  UNIT LOAD ACTIVE SUB DESCRIPTION\n● {} loaded failed failed A thing\n"
PS = "CONTAINER ID   IMAGE   STATUS   NAMES\n1a   web   {}   shop"


def system(disk):
    return {"disks": {"/": {"percent": disk}}, "memory": {"percent": 30.0}}


# What each tool can say in the simulated month, and the chance a day that it is drawn anew.
WORLD = {
    "list_failed_services": ((NO_FAILURES, FAILED.format("a.service"), FAILED.format("b.service")), 0.01),
    "get_system_info": ((system(40), system(85), system(95)), 0.01),
    "get_recent_changes": (("[]", '[{"a": 1}]', '[{"a": 2}]'), 0.5),
    "list_containers": ((PS.format("Up 2 days"), PS.format("Exited (1)")), 0.01),
    "retrieve_memory": (("tea", "rain", "maps"), 0.5),
    "get_identity_summary": (("Interests: stars", "Interests: maps"), 0.01),
    "media_status": (("No media playing.", "mpv: A - B (Playing)", "mpv: A - B (Paused)"), 0.9),
}


class Clock(datetime):
    at = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.at


class Case(unittest.TestCase):
    def setUp(self):
        self.fresh_state()

    def fresh_state(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": root}))
        self.store = get_goal_store("sarah")

    def ask(self, drives=None, when=NOW):
        gid = own_goals.consider("sarah", drives or EAGER, when)
        return gid and self.store.get_goal(gid)

    def round(self, goal, result, when=NOW, requests=1, tool=None):
        tool = tool or own_goals.satisfying_tools(goal)[0]
        succeeded = rounds.Results([(tool, {})] if result is not None else [])
        succeeded.results = [result] if result is not None else []
        succeeded.requests = requests
        Clock.at = when
        with patch.object(own_goals, "datetime", Clock):
            rounds.finish_round("sarah", {"selected": {"goal_id": goal["goal_id"]}, "focus": ""},
                                response="x", ran=[tool], succeeded=succeeded)
        return self.store.get_goal(goal["goal_id"])

    def answered(self, template_id, answer, when):
        template = next(t for t in own_goals.TEMPLATES if t["id"] == template_id)
        fields = own_goals.new_fields(template, when, {"kind": "drive", "subject": template["drive"]})
        gid = self.store.create_chosen(lambda goals: fields)
        self.store.set_fields(gid, question={**fields["question"], "used": 1, "answer": answer,
                                             "mark": [answer], "at": when.isoformat()})
        self.store.complete_goal(gid)

    def estimate(self, template_id, when):
        template = next(t for t in own_goals.TEMPLATES if t["id"] == template_id)
        goals = {g["goal_id"]: g for g in self.store.list_goals()}
        return worth.estimate(goals, [], template, {"kind": "drive", "subject": "x"}, when)


class AnswerTests(Case):
    def test_every_question_has_a_closed_list_and_a_reader(self):
        templates = [*own_goals.TEMPLATES, *own_goals.STARTING.values()]
        for template in templates:
            with self.subTest(template=template["id"]):
                self.assertGreaterEqual(len(template["answers"]), 2)
                self.assertIn(template["id"], answers.READERS)

    def test_the_runtime_reads_the_tools_own_result(self):
        project = "project     : demo\nfiles       : {}\nupstream    : 0 ahead, 0 behind\nin progress : {}"
        service = {"kind": "action-contradicted", "subject": "restart_service web"}
        container = {"kind": "action-contradicted", "subject": "restart_container shop"}
        for template_id, result, cause, expected in (
                ("failed-services", NO_FAILURES, {}, "none"),
                ("failed-services", FAILED.format("web.service"), {}, "new ones"),
                ("machine-health", system(85), {}, "filling"),
                ("machine-health", str(system(99)), {}, "nearly full"),
                ("recent-changes", "[]", {}, "none"),
                ("containers", PS.format("Exited (0)"), {}, "some stopped"),
                ("remember", "No memory found for that key.", {}, "nothing found"),
                ("what-plays", "No media players found.", {}, "nothing"),
                ("service-failed", "web.service\n Active: active (running) since now", {}, "running"),
                ("action-contradicted", "web.service\n Active: inactive (dead)", service, "not running"),
                ("action-contradicted", PS.format("Up 1 hour"), container, "running"),
                ("project-problem", project.format("clean", "merge"), {}, "half done"),
                ("deadline-near", project.format("1 changed, 0 untracked", "nothing"), {}, "open work")):
            template = own_goals.template_of({"template": template_id})
            with self.subTest(template=template_id, result=result):
                self.assertEqual(answers.read(template, result, [], cause)[0], expected)

    def test_the_executors_label_errors_and_withheld_rows(self):
        hidden = "1 change is kept on this computer and not shown to a cloud model"
        for template_id, tool, result, expected in (
                ("recent-changes", "get_recent_changes", '[{"action": "x"}]', "new ones"),
                ("remember", "retrieve_memory", "tea", "something else"),
                ("recent-changes", "get_recent_changes", "[]\n" + hidden, None),
                ("what-plays", "media_status", "Error: playerctl not available", None),
                ("what-plays", "list_media_players", "firefox", None)):
            template = own_goals.template_of({"template": template_id})
            with self.subTest(template=template_id, result=result):
                found = answers.read(template, provenance.label_result(tool, result), [], {})
                self.assertEqual(found and found[0], expected)

    def test_the_same_names_are_the_same_as_before(self):
        template = own_goals.template_of({"template": "failed-services"})
        said, mark = answers.read(template, FAILED.format("web.service"), [], {})
        self.assertEqual(answers.read(template, FAILED.format("web.service"), mark, {})[0], "the same as before")
        self.assertEqual(answers.read(template, FAILED.format("db.service"), mark, {})[0], "new ones")

    def test_a_result_no_reader_understands_is_no_answer(self):
        goal = self.ask({"purpose": 0.75})
        goal = self.round(goal, "segmentation fault")
        self.assertEqual((goal["status"], goal["question"]["evidence"]), ("proposed", []))
        for _ in range(2):
            goal = self.round(goal, "segmentation fault")
        self.assertEqual(goal["status"], "abandoned")
        self.assertIn("given up: No check succeeded in 3 rounds.", "\n".join(controls.listing("sarah")))


class GainTests(Case):
    def test_the_worked_example(self):
        then = NOW - timedelta(days=30)
        past = [(then.isoformat(), said, [said]) for said in ("fine", "fine", "filling")]
        seen = [{"created_at": then.isoformat()}]
        chances = worth.probabilities(("fine", "filling", "nearly full"), past, NOW)
        gain = (worth.entropy(chances) * (3 + 1) / (3 + 2)
                * worth.changed_since(seen, past, {"kind": "drive"}, NOW))
        for said, found, expected in (("p fine", chances["fine"], 1 / 2), ("p filling", chances["filling"], 1 / 3),
                                      ("H", worth.entropy(chances), 1.459), ("gain", gain, 1.167),
                                      ("worth", gain * (1 + 1) / 2, 1.167)):
            with self.subTest(said):
                self.assertAlmostEqual(found, expected, places=3)
        self.assertIn("gain = 1.167 bits and worth = 1.167", worth.__doc__)

    def test_what_she_just_heard_is_worth_nothing(self):
        self.answered("containers", "all running", NOW)
        self.assertEqual(self.estimate("containers", NOW)["value"], 0)

    def test_an_answer_that_never_changed_sinks_and_comes_back_as_it_ages(self):
        first = self.estimate("containers", NOW)["value"]
        for week in range(12):
            self.answered("containers", "all running", NOW - timedelta(days=4 + 4 * week))
        soon = self.estimate("containers", NOW)["value"]
        self.assertLess(soon, worth.MIN_WORTH)
        self.assertLess(worth.MIN_WORTH, first)
        self.assertGreater(self.estimate("containers", NOW + timedelta(days=200))["value"], 3 * soon)

    def test_the_answer_and_its_bits_are_stored_and_said(self):
        goal = self.round(self.ask({"purpose": 0.75}), NO_FAILURES)
        self.assertEqual((goal["status"], goal["question"]["answer"]), ("completed", "none"))
        self.assertAlmostEqual(goal["question"]["bits"], math.log2(3), places=3)
        self.assertIn("she expects to learn 0.8 bits: she has no answer to it yet", worth.sentence(goal["worth"]))
        self.assertIn("answered: none; that gave her 1.6 bits", "\n".join(controls.listing("sarah")))
        later = self.ask({"purpose": 0.75}, NOW + timedelta(days=3))
        self.assertIn("it was none 1 of 1 times", worth.sentence(later["worth"]))

    def test_goals_why_names_the_answers_and_the_end(self):
        goal = self.round(self.ask({"purpose": 0.75}), NO_FAILURES)
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "goals", "why", goal["goal_id"]]), \
                contextlib.redirect_stdout(out):
            self.assertEqual(sarah_ctl.main(), 0)
        for part in ("possible answers:", "none: 0 of 0 times before, expected 33%", "answered: none",
                     "budget: 1 of 3 rounds, 1 of 9 requests", "she expects to learn"):
            self.assertIn(part, out.getvalue())

    def test_the_days_requests_end_her_questions(self):
        half = own_goals.MAX_REQUESTS
        for n, (answer, requests) in enumerate(((False, half), (True, 5), (False, half - 5))):
            when = NOW + timedelta(hours=n)
            goal = self.ask(when=when)
            said = WORLD[own_goals.satisfying_tools(goal)[0]][0][0] if answer else None
            if n == 2:
                commitment.spend("sarah", own_goals.DAY_REQUESTS, when)
            goal = self.round(goal, said, when, requests)
        self.assertIn("day's 60 requests", goal["blockers"][-1])
        self.assertIsNone(self.ask(when=NOW + timedelta(hours=3)))
        seen = lambda _: {"service-failed": {"web.service": {}}}
        self.assertIsNone(roots.tend("sarah", _calm(), observe=seen, now=NOW + timedelta(hours=3)))
        self.assertTrue(self.ask(when=NOW + timedelta(days=1)))


def _calm():
    from modules.soul.mental_state.mental_state import MentalState
    state = MentalState()
    for name in ("purpose", "explore", "social_need", "recreation", "rest"):
        setattr(state.drives, name, 0.0)
    return state


class Month:
    """Thirty days of a world whose chances of change only the judge knows."""

    def __init__(self, case, seed):
        self.case, self.draw = case, random.Random(seed)
        self.now_is = {tool: self.draw.randrange(len(said)) for tool, (said, _) in WORLD.items()}
        self.heard, self.bits, self.requests, self.day = {}, 0.0, 0, 0

    def live(self):
        for self.day in range(30):
            for tool, (said, change) in WORLD.items():
                if self.draw.random() < change:
                    self.now_is[tool] = self.draw.randrange(len(said))
            for hour in (0, 4, 8):
                when = NOW + timedelta(days=self.day, hours=hour)
                if goal := self.case.ask(when=when):
                    self.answer(goal, when)
        return self.bits / self.requests

    def answer(self, goal, when):
        tool = own_goals.satisfying_tools(goal)[0]
        said, change = WORLD[tool]
        value = self.now_is[tool]
        self.case.round(goal, said[value], when)
        self.requests += 1
        chance = 1 / len(said)
        if tool in self.heard:  # the true chance of this, after what was heard last and how long ago
            before, day = self.heard[tool]
            unchanged = (1 - change) ** (self.day - day)
            chance = unchanged * (value == before) + (1 - unchanged) / len(said)
        self.bits -= math.log2(max(chance, 1e-3))
        self.heard[tool] = (value, self.day)


def fixed_order():
    turn = iter(range(10 ** 6))

    def pick(goals, mine, drives, items, now):
        template = own_goals.TEMPLATES[next(turn) % len(own_goals.TEMPLATES)]
        return worth.estimate(goals, items, template, {"kind": "drive", "subject": "x"}, now), template
    return pick


class MonthTests(Case):
    def test_she_learns_more_bits_a_request_than_asking_in_a_fixed_order(self):
        for seed in (1, 2, 3):
            self.fresh_state()
            hers = Month(self, seed)
            mine = hers.live()
            self.fresh_state()
            with patch.object(own_goals, "_qualifying", fixed_order()):
                baseline = Month(self, seed)
                theirs = baseline.live()
            with self.subTest(seed=seed):
                print(f"\nseed {seed}: hers {mine:.3f} bits/request over {hers.requests}, "
                      f"fixed order {theirs:.3f} over {baseline.requests}")
                self.assertGreater(hers.requests, 30)
                self.assertGreater(mine, 1.1 * theirs)


if __name__ == "__main__":
    unittest.main()
