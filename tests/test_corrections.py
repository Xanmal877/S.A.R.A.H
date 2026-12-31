"""Every record of hers can be corrected, with revisions and no silent overwrite (#166)."""
import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.panel import actions, sections
from modules.soul import persistence
from modules.soul.identity_state.identity_state import _clear_identity_state_cache, get_identity_state
from modules.soul.mental_state import owner as mood_owner
from modules.soul.mental_state.mental_state import MentalState
from modules.soul.person_profiles import _clear_person_profile_store_cache

ROOT = Path(__file__).resolve().parents[1]


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_identity_state_cache, _clear_person_profile_store_cache):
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


if __name__ == "__main__":
    unittest.main()
