"""One note corrected, stated names kept, one boundary under two names, the panel and the snapshot (#145)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.soul.person_profiles import _clear_person_profile_store_cache, get_person_profile_store

ME = "local:operator"


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        _clear_person_profile_store_cache()
        self.addCleanup(_clear_person_profile_store_cache)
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

    def profile(self, person=ME):
        return self.people.get_profile(person)


class Notes(Case):
    def numbers(self):
        out = self.ctl("profiles")[1]
        return [line.rsplit("[note ", 1)[1].rstrip("]") for line in out.splitlines() if "[note " in line]

    def test_one_note_is_corrected_and_one_removed(self):
        self.people.add_relationship_note(ME, "likes coffee")
        self.people.add_relationship_note(ME, "owns a boat")
        numbers = self.numbers()
        self.assertEqual(len(numbers), 2)
        first, second = numbers
        self.assertEqual(self.ctl("profiles", "note", first, "--text", "likes tea")[0], 0)
        self.assertEqual(self.ctl("profiles", "note", second, "--remove")[0], 0)
        notes = self.profile()["relationship_notes"]
        self.assertEqual([(n["note"], n["source"], n["id"]) for n in notes], [("likes tea", "operator", first)])
        self.assertNotIn("coffee", Path(self.people.storage_path).read_text())

    def test_an_old_note_keeps_its_listed_id_and_gets_it_written(self):
        old = {"note": "old note", "source": "chat", "confidence": 0.5}
        path = Path(self.people.storage_path)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 1, "people": {ME: {
            "person_id": ME, "display_name": "", "relationship_notes": [old, dict(old)],
            "preferences": {}, "consent_boundaries": {}, "provenance": []}}}))
        numbers = self.numbers()
        self.assertEqual((len(set(numbers)), self.numbers()), (2, numbers))
        self.assertNotIn('"id"', path.read_text())
        self.assertEqual(self.ctl("profiles", "note", numbers[1], "--text", "new note")[0], 0)
        self.assertEqual([(n["note"], n["id"]) for n in self.profile()["relationship_notes"]],
                         [("old note", numbers[0]), ("new note", numbers[1])])

    def test_an_unknown_id_or_empty_text_changes_nothing(self):
        self.people.add_relationship_note(ME, "likes coffee")
        numbers = self.numbers()
        self.assertEqual(len(numbers), 1)
        for args in (("nothing", "--remove"), (numbers[0], "--text", " ")):
            self.assertEqual(self.ctl("profiles", "note", *args)[0], 1)
        self.assertEqual(self.profile()["relationship_notes"][0]["note"], "likes coffee")


if __name__ == "__main__":
    unittest.main()
