"""SOUL-09: the operator can read what Sarah holds about each person and where
each entry came from (`sarah_ctl.py profiles`), without changing anything."""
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
from modules.soul.person_profiles import get_person_profile_store


class ProfilesCommand(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue(), err.getvalue()

    def test_an_empty_state_says_so_and_creates_nothing(self):
        self.assertEqual(self.ctl("profiles")[:2], (0, "No person profiles stored.\n"))
        self.assertEqual(self.ctl("profiles", "--person", "local:operator")[0], 1)
        self.assertFalse(self.root.exists())

    def test_every_entry_shows_its_source(self):
        store = get_person_profile_store("sarah")
        store.upsert_profile("local:operator", display_name="Xan", source="cli", source_kind="user_stated")
        store.add_relationship_note("local:operator", "likes late-night builds", source="chat",
                                    confidence=0.7, source_kind="user_stated")
        store.set_preference("local:operator", "tea", "green", source="chat", source_kind="inferred")
        store.set_consent_boundary("local:operator", "screen", "ask first", source="cli",
                                   source_kind="user_stated")
        store.upsert_profile("discord:42", display_name="Guest", source="discord-author")
        path = Path(store.storage_path)
        before = path.read_bytes()
        code, out, err = self.ctl("profiles")
        self.assertEqual(code, 0, err)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("Xan  [local:operator]", out)
        self.assertRegex(out, r"note: likes late-night builds  \(\d{4}-\d\d-\d\dT[\d:]{8}, from chat, user said, confidence 0.7\)")
        self.assertIn("preference tea: green  (", out)
        self.assertIn("from chat, I inferred, confidence 0.5)", out)
        self.assertIn("consent screen: ask first  (", out)
        self.assertIn("Guest  [discord:42]", out)
        only = self.ctl("profiles", "--person", "discord:42")[1]
        self.assertIn("Guest", only)
        self.assertNotIn("Xan", only)

    def test_a_legacy_entry_reads_as_source_unknown(self):
        path = self.root / "state" / "sarah" / "person_profiles.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 1, "people": {"local:operator": {
            "person_id": "local:operator", "display_name": "",
            "relationship_notes": [{"note": "old note", "source": "chat", "confidence": 0.5}],
            "preferences": {}, "consent_boundaries": {}, "provenance": []}}}))
        out = self.ctl("profiles")[1]
        self.assertIn("(no display name)  [local:operator]", out)
        self.assertIn("note: old note  (?, from chat, source unknown, confidence 0.5)", out)


if __name__ == "__main__":
    unittest.main()
