"""#191: her likes and opinions come from her soul and experience by rule, never from a model."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agents.baseAgent import _home_outcome
from agents.sarah import SarahAgent
from modules.inner_world import store
from modules.inner_world.home import load_home
from modules.memory import local_mark
from modules.mind import taste
from modules.soul.identity_state import her_say, owner
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store

ROOT = Path(__file__).resolve().parents[1]
MODEL_CLIENTS = {"modules.llmClient", "modules.llm_server", "ollama", "openai", "anthropic", "httpx",
                 "aiohttp", "requests"}
FORTY = ("horror", "romance", "puzzles", "science fiction", "jokes", "poetry", "books", "films", "art", "metal",
         "jazz", "singing", "video games", "competitions", "football", "parties", "being ignored",
         "being looked at", "rules", "paperwork", "woodwork", "gardening", "cooking", "chocolate", "lemons",
         "chili", "salad", "coffee", "cats", "dogs", "mornings", "naps", "rain", "hiking", "computers",
         "other AIs", "gossip", "laundry", "surprises", "routines")


def sarah():
    return SarahAgent().soul.mental_state


def kind_helper():
    mind = sarah()
    mind.mbti.nature, mind.mbti.identity, mind.mbti.energy = 90, 20, 30
    mind.mbti.mind, mind.mbti.tactics = 35, 80
    mind.enneagram.values = {**mind.enneagram.values, "helper": 0.95, "challenger": 0.1, "enthusiast": 0.3,
                             "peacemaker": 0.9, "loyalist": 0.8, "achiever": 0.3, "investigator": 0.3}
    return mind


def side(like):
    return (like > 0.15) - (like < -0.15)


ALONE = """
import sys
sys.modules.update(dict.fromkeys(%r))
from types import SimpleNamespace
from modules.inner_world import store
from modules.inner_world.home import load_home
from modules.mind import taste
mind = SimpleNamespace(enneagram=SimpleNamespace(values={}), mbti=SimpleNamespace(
    nature=15, identity=95, tactics=25, energy=80, mind=85), drives=SimpleNamespace(effort=0.0, stress=0.0))
for topic in ("cats", "quargle", "my boss"):
    taste.of("sarah", topic, mind)
taste.compare("sarah", ["red", "blue"], mind)
store.save_state("sarah", {**store.initial_state(load_home()), "tries": {"make_tea": [True] * 3}})
taste.happened("sarah", "make_tea")
from modules.soul.identity_state.identity_state import get_identity_state
print(sorted(get_identity_state("sarah").opinions))
"""


class Case(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": folder, "SARAH_STATE_DIR": folder}))

    def state(self):
        return get_identity_state("sarah").to_dict()

    def live(self, action, tries, now=None):
        life = store.initial_state(load_home())
        life["tries"][action] = tries
        store.save_state("sarah", life)
        taste.happened("sarah", action, now)


class FromHerDays(Case):
    def test_what_happens_at_home_reaches_her_taste(self):
        """The running daemon hands every outcome over, a failed one too."""
        life = store.initial_state(load_home())
        life["tries"]["make_tea"] = [True] * 3
        store.save_state("sarah", life)
        agent, tea = SimpleNamespace(character_id="sarah"), {"id": "make_tea", "label": "make tea"}
        for worked in (True, False):
            _home_outcome(agent, tea, {"succeeded": worked})
        self.assertIn("tea", self.state()["opinions"])


class FromHerSoul(Case):
    def test_the_same_soul_has_the_same_taste(self):
        topics = (*FORTY, "quargle", "red")
        first = [taste.of("sarah", topic, sarah()) for topic in topics]
        self.assertEqual(first, [taste.of("tama", topic, sarah()) for topic in topics])

    def test_another_soul_differs_on_many_things(self):
        differ = [topic for topic in FORTY
                  if side(taste.of("sarah", topic, sarah()).like) != side(taste.of("tama", topic, kind_helper()).like)]
        self.assertGreaterEqual(len(differ), 15, differ)

    def test_mood_does_not_change_what_she_likes(self):
        mind = sarah()
        before = taste.of("sarah", "parties", mind)
        mind.drives.stress, mind.drives.effort = 0.9, 0.9
        self.assertEqual(taste.of("tama", "parties", mind), before)

    def test_what_she_does_not_know_she_does_not_pretend_to(self):
        found = taste.of("sarah", "quargle", sarah())
        self.assertFalse(found.known)
        self.assertLessEqual(abs(found.like), taste.UNKNOWN_LEAN)
        self.assertIn(found.why, taste.RULES["says"]["no_idea"])
        self.assertEqual(self.state()["opinions"], {})

    def test_the_why_is_a_line_from_data(self):
        self.assertEqual(taste.of("sarah", "lemons", sarah()).why, "sour things fight back")
        self.assertEqual(taste.of("sarah", "detective stories", sarah()).why,
                         "she reads the ending first and is always right")

    def test_the_longer_phrase_names_the_kind(self):
        self.assertGreater(taste.of("sarah", "loud music", sarah()).like, 0)
        self.assertLess(taste.of("sarah", "quiet music", sarah()).like, 0)

    def test_she_prefers_one_of_two_and_says_why(self):
        found = taste.compare("sarah", ["blue", "red"], sarah())
        self.assertEqual(found.topic, "red")
        self.assertEqual(found.why, taste.of("sarah", "red", sarah()).why)
        unknown = taste.compare("sarah", ["quargle", "blorp"], sarah())
        self.assertEqual(unknown, taste.compare("sarah", ["blorp", "quargle"], sarah()))
        self.assertEqual(unknown.why, taste.RULES["says"]["even"])


class NoModel(Case):
    def test_it_works_where_no_model_client_can_be_imported_and_no_socket_opens(self):
        code = "import socket\nsocket.socket.connect = socket.socket.connect_ex = None\n" + ALONE % sorted(MODEL_CLIENTS)
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "['blue', 'cats', 'red', 'tea']")


class HersToKeep(Case):
    def test_asked_once_it_is_her_opinion_with_its_basis_and_date(self):
        found = taste.of("sarah", "The Lemons?", sarah())
        row = self.state()["opinions"]["lemons"]
        self.assertEqual((row["basis"], row["kind"], row["reasoning"]), ("her own", "taste", found.why))
        datetime.fromisoformat(row["updated_at"])
        self.assertEqual(taste.of("sarah", "lemon", sarah()), found)
        self.assertEqual(list(self.state()["opinions"]), ["lemons"])

    def test_what_she_already_holds_comes_first(self):
        get_identity_state("sarah").add_dislike("lemons")
        get_identity_state("sarah").add_interest("salad", dated=True, why="it is green")
        self.assertLess(taste.of("sarah", "lemons", sarah()).like, 0)
        self.assertEqual(taste.of("sarah", "salad", sarah())[1:], ("it is green", True))
        self.assertGreater(taste.of("sarah", "salad", sarah()).like, 0)

    def test_an_old_opinion_stays_as_it_was_stored(self):
        get_identity_state("sarah").form_opinion("lemons", "I hate them", "too loud")
        before = self.state()["opinions"]["lemons"]
        found = taste.of("sarah", "lemons", sarah())
        self.assertLess(found.like, 0)
        self.assertEqual(found.why, "too loud")
        self.assertEqual(self.state()["opinions"]["lemons"], before)

    def test_he_corrects_her_and_it_stays_corrected(self):
        taste.of("sarah", "lemons", sarah())
        done, said = owner.change("sarah", "correct", "lemons", text="You hate them.", reason="you said so")
        self.assertTrue(done, said)
        self.assertLess(taste.of("sarah", "lemons", sarah()).like, 0)
        for _ in range(3):
            self.live("pick_apple", [True] * 3)
        self.assertEqual(self.state()["opinions"]["lemons"]["opinion"], "You hate them.")

    def test_she_keeps_both_when_she_would_change_her_mind(self):
        self.live("make_tea", [True] * 3)
        owner.change("sarah", "correct", "tea", text="You hate it.", reason="no")
        for _ in range(3):
            self.live("make_tea", [True] * 5)
        state = self.state()
        self.assertEqual(state["opinions"]["tea"]["opinion"], "You hate it.")
        self.assertEqual([(row["topic"], row["basis"]) for row in state["waiting"]], [("tea", "her own")])

    def test_what_he_removed_does_not_come_back(self):
        taste.of("sarah", "lemons", sarah())
        owner.change("sarah", "remove", "lemons", reason="no")
        taste.of("sarah", "lemons", sarah())
        self.assertNotIn("lemons", self.state()["opinions"])

    def test_her_say_speaks_from_the_same_store(self):
        taste.of("sarah", "lemons", sarah())
        view = her_say.choose("sarah", "local:operator", "bring me lemons")
        self.assertIn("sour things fight back", view.line)

    def test_a_local_record_is_not_told_to_a_cloud_model(self):
        get_identity_state("sarah").form_opinion("lemons", "private", "kept at home")
        with get_identity_state("sarah")._edit() as state:
            state["opinions"]["lemons"][local_mark.FIELD] = True
        before = self.state()
        with patch.object(local_mark, "cloud", return_value=True):
            self.assertNotEqual(taste.of("sarah", "lemons", sarah()).why, "kept at home")
        self.assertEqual(self.state(), before)

    def test_how_many_and_how_long_are_limited(self):
        with patch.dict(taste.RULES, {"stored_topics": 2}):
            for topic in ("lemons", "cats", "dogs"):
                taste.of("sarah", topic, sarah())
        taste.of("sarah", "a cat that sits on the warm old server all night", sarah())
        self.assertEqual(list(self.state()["opinions"]), ["lemons", "cats"])

    def test_nothing_about_a_person_becomes_her_opinion(self):
        get_person_profile_store("sarah").upsert_profile("local:pat", "Pat")
        for topic in ("my boss", "Pat's cats", "your mother", "xanmal", "his cooking"):
            with self.subTest(topic):
                found = taste.of("sarah", topic, sarah())
                self.assertEqual((found.like, found.known), (0.0, False))
        self.assertEqual(self.state()["opinions"], {})


class WhatSheLives(Case):
    def test_what_she_lived_counts_before_the_kind_of_thing(self):
        home = load_home()
        life = store.initial_state(home)
        life["tries"]["stargaze"] = [False, False, False]
        store.save_state("sarah", life)
        found = taste.of("sarah", "stargazing", sarah())
        self.assertLess(found.like, 0)
        self.assertEqual(found.why, taste.RULES["says"]["lived_badly"])

    def test_the_third_time_makes_it_an_opinion(self):
        self.live("make_tea", [True, True])
        self.assertEqual(self.state()["opinions"], {})
        self.live("make_tea", [True, True, True])
        self.assertGreater(self.state()["opinions"]["tea"]["like"], 0)

    def test_it_shifts_a_little_within_the_limits(self):
        start = datetime(2027, 1, 1, 12)
        self.live("make_tea", [True] * 3, start)
        first = self.state()["opinions"]["tea"]["like"]
        for _ in range(20):
            self.live("make_tea", [False] * 3, start)
        day = self.state()["opinions"]["tea"]["like"]
        self.assertAlmostEqual(first - day, taste.RULES["day_limit"])
        for number in range(1, 30):
            for _ in range(10):
                self.live("make_tea", [False] * 3, start + timedelta(days=number))
        self.assertAlmostEqual(first - self.state()["opinions"]["tea"]["like"], taste.RULES["total_limit"])

    def test_every_home_action_in_the_rules_exists(self):
        self.assertEqual(set(taste.RULES["home"]), set(load_home()["actions"]))


if __name__ == "__main__":
    unittest.main()
