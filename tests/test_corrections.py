"""Every record of hers can be corrected, with revisions and no silent overwrite (#166)."""
import contextlib
import io
import multiprocessing
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.inbox import store as inbox
from modules.memory.person_profile_tools import set_person_preference
from modules.panel import actions, sections
from modules.soul.goals import controls
from modules.soul.goals.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state import owner as identity_owner
from modules.soul import persistence
from modules.soul.identity_state.identity_state import _clear_identity_state_cache, get_identity_state
from modules.soul.mental_state import owner as mood_owner
from modules.soul.mental_state.mental_state import MentalState
from modules.soul.person_profiles import changes
from modules.soul.person_profiles import _clear_person_profile_store_cache, get_person_profile_store
from modules.soul.person_profiles import owner as profile_owner

ME = "local:operator"
ROUNDS = 20
CLEARS = (_clear_identity_state_cache, _clear_person_profile_store_cache, _clear_goal_store_cache)


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in CLEARS:
            clear()
            self.addCleanup(clear)
        self.hers = get_identity_state("sarah")

    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            try:
                code = sarah_ctl.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()


class Notes(Case):
    def number(self, text):
        said = self.ctl("identity")[1]
        return re.search(rf"note: {re.escape(text)}  .*\[note (\w+)\]", said)[1]

    def test_listed_corrected_and_removed_by_id(self):
        self.hers.add_relationship_note("Xan works late")
        number = self.number("Xan works late")
        self.assertIn(f"note {number}: Xan works late", self.ctl("me")[1])
        code, said = self.ctl("identity", "correct", "--field", "note", number, "--text", "Xan works early",
                              "--reason", "new job")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.number("Xan works early"), number)
        old = self.hers.to_dict()["note_history"][number][0]
        self.assertEqual(old["note"], "Xan works late")
        self.assertIn(f"note {number}: Xan works late -> Xan works early", self.ctl("me", "--changes")[1])
        self.assertEqual(self.ctl("identity", "remove", "--field", "note", number, "--reason", "private")[0], 0)
        self.assertEqual(self.hers.relationship_notes, [])
        self.assertEqual(self.hers.to_dict()["note_history"][number][-1]["ended_why"], "private")

    def test_a_removed_or_replaced_note_does_not_come_back(self):
        self.hers.add_relationship_note("likes noise")
        self.ctl("identity", "correct", "--field", "note", self.number("likes noise"), "--text", "likes quiet",
                 "--reason", "wrong")
        self.assertFalse(self.hers.add_relationship_note("likes noise"))
        self.ctl("identity", "remove", "--field", "note", self.number("likes quiet"), "--reason", "wrong")
        self.assertFalse(self.hers.add_relationship_note("likes quiet"))
        self.assertEqual(self.hers.relationship_notes, [])

    def test_forgetting_reaches_the_note_and_its_earlier_wording(self):
        self.hers.add_relationship_note("the safe code is 4711")
        number = self.number("the safe code is 4711")
        self.ctl("identity", "correct", "--field", "note", number, "--text", "the code is 4711 still",
                 "--reason", "shorter")
        self.hers.forget_quoting(lambda text: "4711" in str(text))
        self.assertNotIn("4711", Path(self.hers.storage_path).read_text())

    def test_the_panel(self):
        self.hers.add_relationship_note("Xan works late")
        shown = next(row for row in sections.opinions(sarah_ctl, "sarah")["items"] if row["key"].startswith("note-"))
        correct = next(button for button in shown["actions"] if button["do"] == "opinion.correct")
        done, said = actions.ACTIONS[correct["do"]](sarah_ctl, "sarah", {**correct["args"], "reason": "Xan sleeps"})
        self.assertTrue(done, said)
        self.assertEqual([row["note"] for row in self.hers.relationship_notes], ["Xan sleeps"])


class Revisions(Case):
    def refused(self, *args):
        before = Path(self.hers.storage_path).read_bytes()
        code, said = self.ctl("identity", *args)
        self.assertEqual(code, 1, said)
        self.assertEqual(Path(self.hers.storage_path).read_bytes(), before)
        return said

    def test_a_stale_edit_of_each_kind_is_refused_with_both_values(self):
        self.hers.form_opinion("tea", "good")
        self.hers.add_interest("maps")
        self.hers.add_dislike("noise")
        self.hers.add_relationship_note("works late")
        note = re.search(r"\[note (\w+)\]", self.ctl("identity")[1])[1]
        for field, name, new in (("opinion", "tea", "fine"), ("interest", "maps", "old maps"),
                                 ("dislike", "noise", "loud noise"), ("note", note, "works early")):
            first = ("identity", "correct", "--field", field, name, "--text", new, "--reason", "r",
                     "--if-revision", "0")
            self.assertEqual(self.ctl(*first)[0], 0, field)
            said = self.refused("remove", "--field", field, name, "--reason", "r", "--if-revision", "0")
            self.assertIn("It is now revision 1", said)
            self.assertIn("Yours: remove it", said)
            said = self.refused("correct", "--field", field, name, "--text", "third", "--reason", "r",
                                "--if-revision", "0")
            self.assertIn("Yours: 'third'", said)
            if field in ("opinion", "note"):
                self.assertIn(f"'{new}'", said)
        shown = self.ctl("identity")[1]
        self.assertIn("[revision 1]", shown)

    def test_the_panel_sends_what_it_showed(self):
        self.hers.form_opinion("tea", "good")
        shown = sections.opinions(sarah_ctl, "sarah")["items"][0]
        button = next(b for b in shown["actions"] if b["do"] == "opinion.correct")
        self.assertEqual(button["args"]["revision"], "0")
        self.ctl("identity", "correct", "tea", "fine", "--reason", "r")
        done, said = actions.ACTIONS[button["do"]](sarah_ctl, "sarah", {**button["args"], "reason": "bad"})
        self.assertFalse(done)
        self.assertIn("'fine'", said)
        self.assertIn("'bad'", said)

    def test_the_mood_counts_his_corrections_and_not_her_drift(self):
        mind = MentalState()
        persistence.save_mental_state(mind, "sarah")
        mind.needs.boredom = 0.9
        persistence.save_mental_state(mind, "sarah")
        self.assertEqual(self.ctl("mood", "set", "boredom", "0.2", "--reason", "r", "--if-revision", "0")[0], 0)
        persistence.save_mental_state(mind, "sarah")
        mind.tick(60)
        persistence.save_mental_state(mind, "sarah")
        code, said = self.ctl("mood", "set", "boredom", "0.7", "--reason", "r", "--if-revision", "0")
        self.assertEqual(code, 1, said)
        self.assertIn("It is now revision 1", said)
        self.assertIn("Yours: 0.70", said)
        self.assertIn("[revision 1]", "\n".join(mood_owner.view("sarah")))
        self.assertEqual(self.ctl("mood", "set", "boredom", "0.7", "--reason", "r", "--if-revision", "1")[0], 0)


def _run(words) -> tuple:
    out = io.StringIO()
    with patch.object(sys, "argv", ["sarah_ctl", *words]), contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(out):
        code = sarah_ctl.main()
    return code, out.getvalue()


def _racer(side, commands, start, write, writer, out):
    """One process: every command notes what it sees, then both wait and write."""
    owner, name = writer
    real = getattr(owner, name)

    def at_the_same_moment(*args, **kwargs):
        write.wait(20)
        return real(*args, **kwargs)

    with patch.object(owner, name, at_the_same_moment):
        for number, words in enumerate(commands):
            start.wait(20)
            for clear in CLEARS:
                clear()
            out.put((number, side, *_run(words)))


class TwoAtTheSameMoment(Case):
    def race(self, writer, command) -> list:
        """Per round both results, by side."""
        fork = multiprocessing.get_context("fork")
        start, write, out = fork.Barrier(2), fork.Barrier(2), fork.Queue()
        both = [fork.Process(target=_racer, args=(side, [command(side, n) for n in range(ROUNDS)],
                                                   start, write, writer, out)) for side in "ab"]
        for process in both:
            process.start()
        rows = sorted(out.get(timeout=30) for _ in range(2 * ROUNDS))
        for process in both:
            process.join(10)
        return [{side: (code, said) for number, side, code, said in rows if number == n} for n in range(ROUNDS)]

    def one_wins(self, rounds):
        for number, result in enumerate(rounds):
            codes = sorted(code for code, _ in result.values())
            self.assertEqual(codes, [0, 1], (number, result))
            refused = next(said for code, said in result.values() if code)
            self.assertIn("Nothing was changed", refused)

    def test_profiles_set(self):
        rounds = self.race((profile_owner, "set_entry"), lambda side, n: (
            "profiles", "set", "--person", ME, "preference", "drink", f"{side}{n}"))
        self.one_wins(rounds)
        for number, result in enumerate(rounds):
            won, lost = sorted(result, key=lambda side: result[side][0])
            self.assertIn(f"'{won}{number}'", result[lost][1])
            self.assertIn(f"'{lost}{number}'", result[lost][1])

    def test_identity(self):
        self.hers.form_opinion("tea", "good")
        self.one_wins(self.race((identity_owner, "change"), lambda side, n: (
            "identity", "correct", "tea", f"{side}{n}", "--reason", "r")))

    def test_mood(self):
        self.one_wins(self.race((mood_owner, "set_value"), lambda side, n: (
            "mood", "set", "boredom", "0.2" if side == "a" else "0.8", "--reason", "r")))

    def test_inbox_edit(self):
        item, _ = inbox.add("sarah", ME, "call", source="operator")
        self.one_wins(self.race((inbox, "change"), lambda side, n: (
            "inbox", "edit", str(item["id"]), "--text", f"{side}{n}")))

    def test_profile_note(self):
        people = get_person_profile_store("sarah")
        people.add_relationship_note(ME, "met in May", source="conversation")
        number = re.search(r"\[note (\w+)\]", self.ctl("profiles")[1])[1]
        self.one_wins(self.race((type(people), "change_note"), lambda side, n: (
            "profiles", "note", number, "--text", f"{side}{n}")))

    def test_goal_pause_and_resume(self):
        goal = get_goal_store("sarah").create_goal("Ship it")
        self.one_wins(self.race((controls, "apply"), lambda side, n: (
            "goals", "resume" if n % 2 else "pause", goal)))


class ALaterEdit(Case):
    def test_says_what_it_replaced(self):
        today = f"on {datetime.now():%B} {datetime.now().day}"
        setting = ("profiles", "set", "--person", ME, "preference", "drink")
        self.assertIn("in force", self.ctl(*setting, "oolong")[1])
        self.assertIn(f"Set. It was 'oolong', set by you {today}.", self.ctl(*setting, "mate")[1])
        self.assertIn("It was 'mate'", self.ctl("profiles", "unset", "--person", ME, "preference", "drink")[1])
        self.hers.form_opinion("tea", "good")
        said = self.ctl("identity", "correct", "tea", "fine", "--reason", "r")[1]
        self.assertIn(f"Corrected. It was 'good', set by her {today}.", said)
        self.ctl("mood", "set", "boredom", "0.2", "--reason", "r")
        said = self.ctl("mood", "set", "boredom", "0.8", "--reason", "r")[1]
        self.assertIn(f"It was '0.20', set by you {today}.", said)
        item, _ = inbox.add("sarah", ME, "call", source="operator")
        said = self.ctl("inbox", "edit", str(item["id"]), "--text", "write")[1]
        self.assertIn(f"It was 'call', set by you {today}.", said)
        goal = get_goal_store("sarah").create_goal("Ship it")
        self.ctl("goals", "pause", goal)
        self.assertIn("paused", self.ctl("goals", "resume", goal)[1].split("It was")[1])


class HerWritesAfterHis(Case):
    """What she writes herself never replaces something newer of his."""

    def test_opinion_interest_and_guess(self):
        self.hers.form_opinion("tea", "good")
        self.hers.add_interest("maps")
        self.ctl("identity", "correct", "tea", "fine", "--reason", "r")
        self.ctl("identity", "correct", "maps", "old maps", "--interest", "--reason", "r")
        self.hers.form_opinion("tea", "awful", "I changed my mind", "view")
        self.assertFalse(self.hers.add_interest("maps"))
        self.hers.add_interest("old maps", dated=True, why="mine now")
        self.assertEqual(self.hers.opinions["tea"]["opinion"], "fine")
        self.assertEqual(self.hers.interests, ["old maps"])
        self.assertNotIn("why", self.hers.to_dict()["added"]["interests"]["old maps"])
        people = get_person_profile_store("sarah")
        self.ctl("profiles", "set", "--person", ME, "preference", "drink", "tea")
        set_person_preference(ME, "drink", "coffee")
        self.assertEqual(people.get_preference(ME, "drink")["value"], "tea")



class Wording(unittest.TestCase):
    def test_his_own_page_speaks_to_him(self):
        said = {"source_kind": "user_stated"}
        self.assertEqual(changes.why(said, to_owner=True), "you said so in a talk")
        self.assertEqual(changes.why(said), "he said so in a talk")


if __name__ == "__main__":
    unittest.main()
