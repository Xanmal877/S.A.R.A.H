"""Reasons and sources for interests, waiting preferences, a mood the owner corrects (#139)."""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.inner_world.experience import feel
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.forget_quotes import erase_quotes
from modules.memory.identity_tools import add_dislike, add_interest
from modules.memory.person_profile_tools import set_person_consent_boundary, set_person_preference
from modules.memory.provenance import caller_words
from modules.snapshot import actions, install
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.identity_state import opinions as rules
from modules.soul.identity_state.identity_state import _clear_identity_state_cache, get_identity_state
from modules.soul.mental_state.mental_state import MentalState
from modules.soul.persistence import load_mental_state, save_mental_state
from modules.soul.reflection_log.reflection_log import _clear_reflection_log_store_cache, get_reflection_log_store
from modules.soul.person_profiles import _clear_person_profile_store_cache, get_person_profile_store

REPO = Path(__file__).parents[1]


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache,
                      _clear_person_profile_store_cache, _clear_reflection_log_store_cache):
            clear()
            self.addCleanup(clear)

    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def processes(self, *scripts):
        env = dict(os.environ, PYTHONPATH=str(REPO))
        running = [subprocess.Popen([sys.executable, "-B", "-c", code], cwd=REPO, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) for code in scripts]
        for process in running:
            out, err = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, err.decode())


class Reasons(Case):
    def known(self, value, field="interests"):
        return rules.provenance_of(get_identity_state("sarah").to_dict(), field, value)

    def test_why_and_a_checked_source_are_kept_and_shown(self):
        fact = get_semantic_store("sarah").add_fact("sky", "has many stars")
        add_interest("astronomy", why="the night was clear", rests_on=f"fact:{fact}")
        add_dislike("loud fans", why="they drown speech", rests_on="a book")
        self.assertEqual((self.known("astronomy")["basis"], self.known("astronomy")["who"]),
                         (f"fact:{fact}", "hers"))
        self.assertEqual(self.known("loud fans", "dislikes")["basis"], "unknown")
        _, out = self.ctl("identity")
        self.assertIn("why: the night was clear", out)
        self.assertIn(f"[hers, source: fact:{fact}]", out)

    def test_what_the_caller_said_rests_on_this_talk(self):
        token = caller_words.set(("I love sourdough",))
        self.addCleanup(caller_words.reset, token)
        add_interest("sourdough")
        self.assertEqual(self.known("sourdough")["basis"], "conversation")

    def test_an_old_entry_reads_unknown(self):
        get_identity_state("sarah").add_interest("tea")
        self.assertEqual(self.known("tea"), {"at": None, "who": "unknown", "why": "unknown", "basis": "unknown"})
        self.assertIn("[unknown, source: unknown]", self.ctl("identity")[1])

    def test_forgetting_reaches_the_reason(self):
        add_interest("boats", why="the harbour in Tromso")
        erase_quotes("sarah", ["the harbour in Tromso"])
        self.assertEqual(self.known("boats")["why"], "unknown")

    def test_two_processes_keep_both_reasons(self):
        code = "from modules.memory.identity_tools import add_interest\nadd_interest('maps', why='{}')"
        self.processes(code.format("first reason"), code.format("second reason"))
        why = self.known("maps")["why"]
        self.assertIn("first reason", why)
        self.assertIn("second reason", why)


class Preferences(Case):
    def say(self, words):
        token = caller_words.set((words,))
        self.addCleanup(caller_words.reset, token)

    def held(self, section="preferences", key="drink"):
        return get_person_profile_store("sarah").get_profile("bob")[section][key]["value"]

    def waits(self):
        return get_person_profile_store("sarah").get_profile("bob").get("waiting", [])

    def test_a_guess_waits_beside_what_was_stated(self):
        self.say("my drink is tea")
        set_person_preference("bob", "drink", "tea", source_kind="user_stated")
        caller_words.set(())
        self.assertIn("waits for the owner", set_person_preference("bob", "drink", "coffee"))
        self.assertIn("already waiting", set_person_preference("bob", "drink", "coffee"))
        set_person_preference("bob", "drink", "Tea")
        set_person_preference("bob", "drink", "juice")
        self.assertEqual((self.held(), [w["value"] for w in self.waits()]), ("tea", ["coffee", "juice"]))
        number = self.waits()[0]["id"]
        self.assertIn(f"waiting {number}, preference drink: coffee", self.ctl("profiles")[1])
        self.assertEqual(self.ctl("profiles", "accept", number), (0, "Accepted.\n"))
        self.assertEqual(self.ctl("profiles", "decline", self.waits()[0]["id"])[0], 0)
        self.assertEqual((self.held(), self.waits()), ("coffee", []))
        self.assertIn("earlier preference drink: tea", self.ctl("profiles")[1])
        self.assertEqual(self.ctl("profiles", "accept", number)[0], 1)

    def test_what_the_person_says_replaces_at_once(self):
        self.say("my drink is tea, no wait, coffee")
        set_person_preference("bob", "drink", "tea", source_kind="user_stated")
        set_person_preference("bob", "drink", "coffee", source_kind="user_stated")
        self.assertEqual((self.held(), self.waits()), ("coffee", []))
        history = get_person_profile_store("sarah").get_profile("bob")["history"]
        self.assertEqual([row["value"] for row in history["preferences:drink"]], ["tea"])

    def test_a_boundary_only_becomes_stricter_by_itself(self):
        self.assertIn("Nothing is allowed yet", set_person_consent_boundary("bob", "photos", "yes"))
        self.assertIsNone(get_person_profile_store("sarah").get_consent_boundary("bob", "photos").get("value"))
        set_person_consent_boundary("bob", "photos", "no")
        self.assertIn("Nothing is allowed yet", set_person_consent_boundary("bob", "pictures", "yes"))
        self.assertEqual(self.held("consent_boundaries", "photos"), "no")
        for looser in ("yes", "no restrictions"):
            self.assertIn("wait", set_person_consent_boundary("bob", "photos", looser))
        self.assertEqual(self.held("consent_boundaries", "photos"), "no")
        self.say("yes, you may use photos")
        set_person_consent_boundary("bob", "photos", "yes", source_kind="user_stated")
        self.assertEqual(self.held("consent_boundaries", "photos"), "yes")

    def test_a_first_limit_waits_but_she_sees_it(self):
        self.say("only photos without my face")
        set_person_consent_boundary("bob", "photos", "only without my face", source_kind="user_stated")
        shown = get_person_profile_store("sarah").summary("bob")
        self.assertIn("nothing allowed yet; waits for the owner: only without my face", shown)

    def test_a_yes_about_something_else_does_not_loosen_a_boundary(self):
        for words in ("Yes, I am sure: never share my photos", "yes, dinner at eight", "Do not say yes to photos",
                      "Is it yes or no for photos?", "Mia said yes to photos"):
            with self.subTest(words=words):
                set_person_consent_boundary("bob", "photos", "no")
                self.say(words)
                self.assertIn("wait", set_person_consent_boundary("bob", "photos", "yes", source_kind="user_stated"))
                self.assertEqual(self.held("consent_boundaries", "photos"), "no")

    def test_forgetting_reaches_a_present_preference_but_never_a_boundary(self):
        secret = "nothing with Uncle Torstein in it"
        self.say(secret)
        set_person_preference("bob", "stories", secret, source_kind="user_stated")
        get_person_profile_store("sarah").set_consent_boundary("bob", "stories", secret, source="operator")
        erase_quotes("sarah", [secret])
        profile = get_person_profile_store("sarah").get_profile("bob")
        self.assertEqual((profile["preferences"], list(profile["consent_boundaries"])), ({}, ["stories"]))

    def test_all_of_it_moves_to_another_computer(self):
        self.say("my drink is tea")
        set_person_preference("bob", "drink", "tea", source_kind="user_stated")
        self.say("make that cocoa")
        set_person_preference("bob", "drink", "cocoa", source_kind="user_stated")
        caller_words.set(())
        set_person_preference("bob", "drink", "coffee")
        add_interest("moths", why="They find the lamp.")
        add_interest("moths", why="They are quiet.")
        self.ctl("mood", "set", "boredom", "0.2", "--reason", "test")
        path = os.path.join(os.environ["SARAH_STATE_DIR"], "she.tar")
        manifest = actions.export(path, sarah_ctl.growth_store())
        self.assertEqual([row["name"] for row in manifest["left_out"] if "old field" in row["why"]], [])
        before = get_person_profile_store("sarah").get_profile("bob")
        with patch.dict(os.environ, SARAH_STATE_DIR=str(self.root.parent / "other")):
            install.install(path, sarah_ctl.growth_store())
            _clear_person_profile_store_cache()
            self.assertEqual(get_person_profile_store("sarah").get_profile("bob"), before)
        _clear_person_profile_store_cache()

    def test_a_waiting_change_for_something_made_up_is_refused(self):
        self.say("my drink is tea")
        set_person_preference("bob", "drink", "tea", source_kind="user_stated")
        caller_words.set(())
        set_person_preference("bob", "drink", "coffee")
        path = self.root / "state/sarah/person_profiles.json"
        path.write_text(path.read_text().replace('"section": "preferences"', '"section": "display_name"'))
        with self.assertRaises(actions.Refused):
            actions.export(self.root / "bad.tar", sarah_ctl.growth_store())

    def test_at_most_twenty_wait(self):
        self.say("tea")
        set_person_preference("bob", "drink", "tea", source_kind="user_stated")
        said = [set_person_preference("bob", "drink", f"other {n}") for n in range(21)]
        self.assertIn("already waiting", said[-1])
        self.assertEqual(len(self.waits()), 20)

    def test_forgetting_reaches_waiting_and_earlier_values(self):
        self.say("tea from Grandmother Oline")
        set_person_preference("bob", "drink", "tea from Grandmother Oline", source_kind="user_stated")
        set_person_preference("bob", "drink", "rum from Uncle Torstein")
        erase_quotes("sarah", ["rum from Uncle Torstein"])
        self.assertEqual(self.waits(), [])

    def test_two_processes_keep_both(self):
        set_person_preference("bob", "drink", "water")
        code = ("from modules.memory.person_profile_tools import set_person_preference\n"
                "set_person_preference('bob', 'drink', '{}')")
        self.processes(code.format("tea"), code.format("coffee"))
        profile = get_person_profile_store("sarah").get_profile("bob")
        past = [row["value"] for row in profile["history"]["preferences:drink"]]
        self.assertEqual({*past, profile["preferences"]["drink"]["value"]}, {"water", "tea", "coffee"})


class Mood(Case):
    def mind(self):
        mind = MentalState()
        mind.startup(False, load_mental_state("sarah"))
        return mind

    def test_it_reads_in_words_with_what_last_moved_it(self):
        mind = self.mind()
        feel(mind, {"label": "make tea", "eases": {"thirst": 0.2}}, True)
        save_mental_state(mind)
        out = self.ctl("mood")[1]
        self.assertIn("thirst: low (0.30), rises with time; last moved by: make tea", out)
        self.assertIn("worked out from needs and personality", out)

    def test_a_correction_survives_the_daemons_next_save(self):
        daemon = self.mind()
        save_mental_state(daemon)
        code, out = self.ctl("mood", "set", "stress", "0.9", "--reason", "a hard week")
        self.assertEqual((code, out), (0, "stress: 0.00 -> 0.90.\n"))
        save_mental_state(daemon)
        self.assertEqual((daemon.drives.stress, self.mind().drives.stress), (0.9, 0.9))
        daemon.tick(100)
        save_mental_state(daemon)
        self.assertAlmostEqual(self.mind().drives.stress, 0.86)
        self.assertNotIn("corrections", load_mental_state("sarah"))
        entry = get_reflection_log_store("sarah").list()[0]
        self.assertIn("stress from 0.00 to 0.90: a hard week", entry["content"])
        self.assertEqual((entry["kind"], entry["source"]), ("correction", "operator"))
        self.assertIn("mood.changed", self.ctl("audit")[1])

    def test_out_of_range_or_derived_or_unexplained_is_refused(self):
        for args in (("stress", "1.5", "x"), ("focus", "0.5", "x"), ("stress", "nan", "x"), ("pain", "0.1", " ")):
            code, _ = self.ctl("mood", "set", args[0], args[1], "--reason", args[2])
            self.assertEqual(code, 1, args)
        self.assertEqual(load_mental_state("sarah"), {})

    def test_two_processes_both_count(self):
        code = ("from modules.soul.mental_state import owner\n"
                "assert owner.set_value('sarah', '{}', 0.8, 'why')[0]")
        self.processes(code.format("pain"), code.format("boredom"))
        mind = self.mind()
        self.assertEqual((mind.needs.pain, mind.needs.boredom), (0.8, 0.8))


if __name__ == "__main__":
    unittest.main()
