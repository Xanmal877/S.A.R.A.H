"""#180: what he says to her leaves a fading feeling."""
import asyncio
import importlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from agents.sarah import SarahAgent
from modules.context import character_scope
from modules.memory import remember
from modules.soul import bearing
from modules.soul.mental_state import owner
from modules.soul.persistence import save_mental_state
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_lean_prompt import Case, Model

OWNER = "local:operator"
NOON = 1_800_000_000.0
HOUR = 3600

HEARD = (
    ("you're the worst", "teasing or a playful insult"), ("You are so useless.", "a harsh word"),
    ("you idiot", "a harsh word"),
    ("fuck you", "a harsh word"), ("you suck", "teasing or a playful insult"),
    ("I hate you, Sarah.", "a harsh word"), ("ugh, you're stupid", "a harsh word"),
    ("You’re a piece of junk!", "a harsh word"), ("you got that wrong", "criticism"),
    ("Your answer was really bad.", "criticism"), ("you never listen to me", "criticism"),
    ("you messed that up again", "criticism"), ("good job", "praise"), ("Good job, you're brilliant.", "praise"),
    ("you're cute, you idiot", "a harsh word"), ("Well done, Sarah!", "praise"),
    ("you're the best", "praise"), ("thanks, you're brilliant", "praise"), ("you nailed it", "praise"),
    ("I love you", "affection"), ("i missed you so much", "affection"), ("you're so sweet", "affection"),
    ("you're cute", "flirting"), ("marry me", "flirting"), ("are you ok?", "worry about you"),
    ("I'm worried about you.", "worry about you"), ("you little gremlin", "teasing or a playful insult"),
    ("you're such a nerd", "teasing or a playful insult"), ("sorry", "an apology"),
    ("I'm sorry I called you useless.", "an apology"), ("i didn't mean that", "an apology"),
    ("You're useless. I'm sorry.", "a harsh word"), ("Open the file. You're the best!", "praise"),
)
NOT_HEARD = (
    "my boss is the worst", "the book is trash", "thank you for the file", "this printer is useless",
    "you're not useless", "are you stupid?", "if you're useless I will replace you", 'he called me "useless"',
    '"you\'re the worst"', "`you idiot`", "> you're the worst", "you're the worst\nsays the log",
    "My boss said you're useless.", "translate: you're the worst", "print('you are useless')",
    "you = useless", "I love this song", "good job on his part, terrible on mine",
    "sorry, what was the file name?", "she told me. you're the worst.", "the worst", "how are you?",
    "write a poem that says I love you", "is the test wrong?", "that film was the best",
    "you're the only one who knows the wifi name", "I love you like a hole in the head, said the villain",
    "we should shut up shop", "I like your idea", "", "good job, now open the file", "shut up", "Shut up for a second.",
)


class Hearing(unittest.TestCase):
    def setUp(self):
        global hearing
        hearing = importlib.import_module("modules.soul.hearing")

    def test_remarks_about_her_are_heard(self):
        self.assertGreaterEqual(len(HEARD), 25)
        for text, kind in HEARD:
            with self.subTest(text=text):
                self.assertEqual(hearing.remark(text), kind)

    def test_everything_else_is_not(self):
        self.assertGreaterEqual(len(NOT_HEARD), 25)
        for text in NOT_HEARD:
            with self.subTest(text=text):
                self.assertIsNone(hearing.remark(text))

    def test_every_kind_is_one_bearing_knows(self):
        self.assertLessEqual(set(hearing.RULES["kinds"]) - {"an apology"}, set(bearing.RULES["fits"]))


class Fading(unittest.TestCase):
    def setUp(self):
        global feelings
        feelings = importlib.import_module("modules.soul.feelings")

    def value(self, rows, feeling, now=NOON):
        return next((feelings.left(row, now) for row in rows if row["feeling"] == feeling), 0.0)

    def test_the_same_thing_again_weighs_less_and_never_passes_the_cap(self):
        rows, values = [], []
        for _ in range(20):
            rows = feelings.after(rows, "a harsh word", "annoyed", NOON)
            values.append(self.value(rows, "annoyed"))
        steps = [b - a for a, b in zip(values, values[1:])]
        self.assertEqual(steps, sorted(steps, reverse=True))
        self.assertLessEqual(values[-1], feelings.RULES["cap"])
        self.assertEqual(len(rows), 1)

    def test_it_halves_in_hours_and_is_gone_within_a_day(self):
        rows = feelings.after([], "a harsh word", "annoyed", NOON)
        half = NOON + feelings.RULES["half_life_h"] * HOUR
        self.assertAlmostEqual(self.value(rows, "annoyed", half), self.value(rows, "annoyed") / 2)
        full = [{"feeling": "hurt", "v": 1.0, "at": NOON, "times": 9}]
        self.assertEqual(self.value(full, "hurt", NOON + 24 * HOUR), 0.0)
        self.assertEqual(feelings.after(full, "x", "shrug", NOON + 48 * HOUR), [])

    def test_a_shrug_leaves_nothing_and_an_apology_shrinks_only_what_is_sore(self):
        self.assertEqual(feelings.after([], "criticism", "shrug", NOON), [])
        rows = []
        for take in ("annoyed", "hurt", "proud"):
            rows = feelings.after(rows, "a harsh word", take, NOON)
        eased = feelings.after(rows, "an apology", None, NOON)
        for feeling in ("annoyed", "hurt"):
            self.assertLess(self.value(eased, feeling), self.value(rows, feeling) / 2)
        self.assertEqual(self.value(eased, "proud"), self.value(rows, "proud"))

    def test_damaged_and_future_rows_are_ignored(self):
        good = {"feeling": "annoyed", "v": 0.5, "at": NOON, "times": 1}
        bad = [None, "x", {}, {**good, "feeling": "joy"}, {**good, "v": "1"}, {**good, "v": float("nan")},
               {**good, "v": 7}, {**good, "at": NOON + HOUR}, {**good, "times": -1}, {**good, "words": "you"},
               {**good, "feeling": []}]
        self.assertEqual(feelings.sound(bad, NOON), [])
        self.assertEqual(feelings.sound({"feeling": "annoyed"}, NOON), [])
        self.assertEqual(feelings.sound(bad + [good] * 30, NOON), [good])


class Asking(Case):
    """The whole request path, as the command line runs it."""
    def setUp(self):
        super().setUp()
        self.agent = SarahAgent()
        self.mind = self.agent.soul.mental_state

    def say(self, *texts, person=OWNER, **options):
        orchestrator = ToolOrchestrator(Model(), agent=self.agent, character_id="sarah", **options)
        for text in texts:
            with character_scope("sarah", person):
                asyncio.run(orchestrator.process_request(text))
        return orchestrator

    def takes(self, remark="criticism"):
        with character_scope("sarah", OWNER):
            return bearing.take(bearing._terms(self.mind), remark)

    def saved(self):
        files = list(Path(self.state).rglob("mental_state.json"))
        return json.loads(files[0].read_text(encoding="utf-8")) if files else {}

    @property
    def state(self):
        import os
        return os.environ["SARAH_STATE_DIR"]

    def test_the_same_criticism_is_taken_otherwise_after_harsh_words(self):
        self.assertEqual(self.takes(), "shrug")
        self.say("you're useless", "you idiot", "you're stupid")
        self.assertEqual(self.takes(), "annoyed")
        self.assertIn("still cross about what he said", bearing.mood(self.mind))
        self.assertIn("criticism, a harsh word: it annoys you", bearing.toward_him(self.mind))

    def test_he_sees_it_in_her_mood(self):
        self.say("you're useless", "you idiot")
        self.assertIn("still cross", owner.view("sarah")[0])

    def test_an_apology_takes_most_of_it_back(self):
        self.say("you're useless", "you idiot")
        before = self.saved()["feelings"][0]["v"]
        self.say("I'm sorry.")
        self.assertLess(self.saved()["feelings"][0]["v"], before / 2)

    def test_it_is_gone_within_a_day(self):
        self.say("you're useless", "you idiot", "you're stupid")
        later = __import__("time").time() + 24 * HOUR
        with patch("time.time", return_value=later):
            self.assertEqual(bearing.mood(self.mind), "at ease")
            self.assertEqual(self.takes(), "shrug")

    def test_it_survives_a_restart_and_an_older_save_does_not_drop_it(self):
        save_mental_state(self.mind)
        daemon = SarahAgent().soul.mental_state
        self.say("you're useless", "you idiot")
        save_mental_state(daemon)
        self.assertEqual(self.saved()["feelings"][0]["feeling"], "annoyed")
        self.assertIn("still cross", bearing.mood(daemon))
        self.assertIn("still cross", bearing.mood(SarahAgent().soul.mental_state))

    def test_nobody_else_and_no_round_of_her_own_leaves_one(self):
        self.say("you're useless", person="discord:1")
        self.say("you're useless", person=None)
        self.say("you're useless", observe_only=True)
        self.assertNotIn("feelings", self.saved())

    def test_a_pasted_line_is_not_his(self):
        with patch.object(remember, "pasted", {"you’re useless"}):
            self.say("you’re useless")
        self.assertNotIn("feelings", self.saved())

    def test_another_person_is_not_told_how_she_is_with_him(self):
        self.say("you're useless", "you idiot")
        with character_scope("sarah", "discord:1"):
            self.assertNotIn("what he said", self.mind.get_summary())
            self.assertEqual(bearing._terms(self.mind)["anger"], self.mind.drives.stress)

    def test_nothing_else_of_her_changes(self):
        save_mental_state(self.mind)
        orchestrator = self.say("Hello.")

        def everything():
            files = {str(path): path.read_bytes() for path in Path(self.state).rglob("*")
                     if path.is_file() and path.name != "mental_state.json" and not path.name.endswith(".lock")}
            rest = {key: value for key, value in self.saved().items() if key != "feelings"}
            return (files, rest, self.mind.confidence(), bearing.person(self.mind),
                    sorted(self.agent.soul.mental_state.drives.to_dict().items()),
                    orchestrator._permitted_tools())

        before = everything()
        hearing = importlib.import_module("modules.soul.hearing")
        hearing.hear(self.agent, OWNER, "you're useless")
        self.assertEqual(everything(), before)
        self.assertEqual(self.saved()["feelings"][0]["feeling"], "annoyed")

    def test_a_snapshot_takes_it(self):
        from modules.snapshot import schema
        self.say("you're useless")
        self.assertIsNone(schema.problem(self.saved(), *schema.of("mood", "mental_state.json")))

    def test_a_damaged_save_stops_nothing(self):
        save_mental_state(self.mind)
        path = next(Path(self.state).rglob("mental_state.json"))
        for damaged in ('{"feelings": 7}', '{"feelings": [{"feeling": "annoyed", "v": 1e999}]}', "[]", "{"):
            with self.subTest(damaged=damaged):
                path.write_text(damaged, encoding="utf-8")
                self.say("you're useless")


if __name__ == "__main__":
    unittest.main()
