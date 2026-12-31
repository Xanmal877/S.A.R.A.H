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
from modules.soul.identity_state.identity_state import _clear_identity_state_cache, get_identity_state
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


if __name__ == "__main__":
    unittest.main()
