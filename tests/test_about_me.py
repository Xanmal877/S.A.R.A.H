"""Why names and preferences changed, his own entries, visible guesses, revisions and `me` (#156)."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.inbox import store as inbox
from modules.memory import conversation
from modules.memory.person_profile_tools import set_person_preference
from modules.memory.provenance import caller_words
from modules.panel import actions, sections
from modules.soul.goals.goals import get_goal_store, _clear_goal_store_cache
from modules.soul.identity_state.identity_state import active_person_id, get_identity_state
from modules.soul.person_profiles import _clear_person_profile_store_cache, get_person_profile_store

ME = "local:operator"
ROOT = Path(__file__).resolve().parents[1]


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_person_profile_store_cache, _clear_goal_store_cache):
            clear()
            self.addCleanup(clear)
        self.people = get_person_profile_store("sarah")

    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            try:
                code = sarah_ctl.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def set(self, *words, person=ME):
        return self.ctl("profiles", "set", "--person", person, *words)

    def profile(self, person=ME):
        return self.people.get_profile(person)

    def change_ids(self):
        return [row["id"] for row in self.profile()["changes"]]

    def guess(self, value, person=ME):
        self.people.set_preference(person, "drink", value)


class Why(Case):
    def test_old_new_who_why_and_his_command(self):
        self.set("preference", "drink", "tea", "--reason", "I like it")
        self.set("preference", "drink", "coffee")
        first, second = self.profile()["changes"]
        self.assertEqual((first["old"], first["new"], first["who"], first["why"]), (None, "tea", "you", "I like it"))
        self.assertEqual((second["old"], second["new"], second["why"]), ("tea", "coffee", "not recorded"))
        self.assertTrue(second["at"])
        code, said = self.ctl("profiles", "source", second["id"])
        self.assertEqual(code, 0)
        self.assertIn("sarah_ctl.py profiles set", said)

    def test_a_talk_is_the_source_until_it_is_gone(self):
        words = "my drink is mate"
        for var, value in ((caller_words, (words,)), (active_person_id, ME)):
            self.addCleanup(var.reset, var.set(value))
        set_person_preference(ME, "drink", "mate", source_kind="user_stated")
        row = self.profile()["changes"][-1]
        self.assertEqual((row["why"], row["event"]["kind"]), ("he said so in a talk", "talk"))
        self.assertEqual(self.ctl("profiles", "source", row["id"])[0], 1)
        conversation.record_turn("sarah", ME, words, "noted")
        code, said = self.ctl("profiles", "source", row["id"])
        self.assertEqual(code, 0)
        self.assertIn(words, said)

    def test_her_reason_is_marked_as_hers(self):
        set_person_preference(ME, "drink", "tea", why="you ordered it twice")
        self.assertEqual(self.profile()["changes"][-1]["why"], "her reason: you ordered it twice")

    def test_an_old_entry_says_not_recorded(self):
        path = Path(self.people.storage_path)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 1, "people": {ME: {
            "person_id": ME, "display_name": "", "relationship_notes": [], "consent_boundaries": {},
            "preferences": {"drink": {"value": "tea", "source": "chat"}}, "provenance": []}}}))
        self.assertIn("why: not recorded", self.ctl("me")[1])

    def test_an_opinion_names_what_it_rests_on(self):
        get_identity_state("sarah").add_interest("maps", dated=True, why="they are useful", basis="fact:99")
        code, said = self.ctl("profiles", "source", "interest:maps")
        self.assertEqual((code, "gone" in said), (1, True))

    def test_forgetting_reaches_the_change_rows(self):
        self.set("preference", "drink", "absinthe", "--reason", "a green evening")
        self.set("preference", "drink", "tea")
        self.people.erase_where(lambda text: "absinthe" in str(text) or "green" in str(text))
        self.assertNotIn("absinthe", Path(self.people.storage_path).read_text())


class Owner(Case):
    def test_set_and_unset_are_his_and_in_force(self):
        self.assertEqual(self.set("name", "Max")[0], 0)
        self.assertEqual(self.set("boundary", "photos", "no")[0], 0)
        profile = self.profile()
        self.assertEqual((profile["display_name"], profile["consent_boundaries"]["photos"]["by"]), ("Max", "owner"))
        self.assertEqual(self.ctl("profiles", "unset", "--person", ME, "name", "--reason", "private")[0], 0)
        self.assertEqual(self.profile()["display_name"], "")
        last = self.profile()["changes"][-1]
        self.assertEqual((last["old"], last["new"], last["who"], last["why"]), ("Max", None, "you", "private"))
        self.assertEqual(self.ctl("profiles", "unset", "--person", ME, "preference", "none")[0], 1)

    def test_the_panel_changes_and_removes_and_refuses_an_old_view(self):
        self.set("preference", "drink", "tea")
        shown = sections.about_you(sarah_ctl, "sarah")["items"][0]
        change, remove = (next(a["args"] for a in shown["actions"] if a["do"] == f"profile.{verb}")
                          for verb in ("change", "remove"))
        done, said = actions.ACTIONS["profile.change"](sarah_ctl, "sarah", {**change, "reason": "water"})
        self.assertTrue(done, said)
        done, said = actions.ACTIONS["profile.remove"](sarah_ctl, "sarah", remove)
        self.assertEqual((done, "tea" in said, "water" in said), (False, True, True))
        self.assertEqual(self.profile()["preferences"]["drink"]["value"], "water")


class Guesses(Case):
    def test_both_stay_visible_until_he_settles(self):
        self.guess("tea")
        self.guess("coffee")
        self.guess("coffee")
        row = self.profile()["preferences"]["drink"]
        self.assertEqual((row["value"], row["unsure"], row["rivals"]), ("coffee", True, ["tea"]))
        for command in (("profiles",), ("me",)):
            self.assertIn("she guessed tea, then coffee", self.ctl(*command)[1])
        self.assertIn("coffee (unsure)", self.people.summary(ME))
        self.set("preference", "drink", "coffee")
        self.assertNotIn("unsure", self.profile()["preferences"]["drink"])

    def test_two_guessed_names_stay_visible(self):
        self.people.upsert_profile(ME, "Max")
        self.people.upsert_profile(ME, "Maks")
        self.assertIn("she guessed Max, then Maks", self.ctl("me")[1])


class Revisions(Case):
    def both(self, *commands):
        """Run two real processes at once."""
        env = dict(os.environ, SARAH_STATE_DIR=str(self.root), HOME=str(self.root.parent))
        running = [subprocess.Popen([sys.executable, "-B", str(ROOT / "sarah_ctl.py"), *command], env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                   for command in commands]
        return [(process.communicate(timeout=60)[0], process.returncode) for process in running]

    def test_two_processes_editing_one_entry_keep_one(self):
        self.set("preference", "drink", "tea")
        done = self.both(*(("profiles", "set", "--person", ME, "preference", "drink", value, "--if-revision", "0")
                           for value in ("water", "juice")))
        self.assertEqual(sorted(code for _, code in done), [0, 1], done)
        refused = next(said for said, code in done if code)
        self.assertIn("water", refused)
        self.assertIn("juice", refused)

    def test_two_processes_editing_different_fields_both_survive(self):
        inbox.add("sarah", ME, "call the bank", source="operator")
        done = self.both(("inbox", "edit", "1", "--priority", "high", "--if-revision", "0"),
                         ("inbox", "edit", "1", "--next", "find the number", "--if-revision", "0"))
        self.assertEqual([code for _, code in done], [0, 0], done)
        item = inbox.get("sarah", ME, 1)
        self.assertEqual((item["priority"], item["next_step"], item["revision"]), ("high", "find the number", 2))

    def test_a_stale_inbox_edit_shows_both_values(self):
        inbox.add("sarah", ME, "call the bank", source="operator")
        self.ctl("inbox", "edit", "1", "--text", "call the post")
        code, said = self.ctl("inbox", "edit", "1", "--text", "call mum", "--if-revision", "0")
        self.assertEqual(code, 1)
        for words in ("call the bank", "call the post", "call mum"):
            self.assertIn(words, said)

    def test_a_stale_goal_action_is_refused_and_an_unrelated_change_is_not(self):
        store = get_goal_store("sarah")
        goal = store.create_goal("tidy the desk", source="operator", status="active")
        store.update_goal(goal, next_action="start left")
        self.assertEqual(self.ctl("goals", "pause", goal, "--if-revision", "0")[0], 0)
        code, said = self.ctl("goals", "resume", goal, "--if-revision", "0")
        self.assertEqual((code, "paused" in said), (1, True), said)
        self.assertTrue(store.get_goal(goal)["paused"])

    def test_a_stale_note_edit_shows_both_values(self):
        self.people.add_relationship_note(ME, "likes coffee")
        number = self.profile()["relationship_notes"][0]["id"]
        self.assertEqual(self.ctl("profiles", "note", number, "--text", "likes tea", "--if-revision", "0")[0], 0)
        code, said = self.ctl("profiles", "note", number, "--remove", "--if-revision", "0")
        self.assertEqual((code, "likes tea" in said, "remove it" in said), (1, True, True))


class Page(Case):
    def test_one_page_without_other_people(self):
        self.set("preference", "drink", "tea", "--reason", "warm")
        self.set("preference", "drink", "cola", person="discord:7")
        page = self.ctl("me")[1]
        for words in ("Who she is", "needs:", "set by you; why: warm; since "):
            self.assertIn(words, page)
        self.assertNotIn("cola", page + self.ctl("me", "--changes")[1])

    def test_the_last_thirty_changes(self):
        for number in range(35):
            self.set("preference", "drink", f"v{number}")
        lines = self.ctl("me", "--changes")[1].splitlines()
        self.assertEqual(len(lines), 30)
        self.assertTrue(re.search(r"v33 -> v34 .*by you", lines[0]), lines[0])


if __name__ == "__main__":
    unittest.main()
