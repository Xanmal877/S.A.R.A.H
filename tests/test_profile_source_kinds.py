import json
import os
import tempfile
import unittest
from unittest import mock

from modules.memory import person_profile_tools as tools
from modules.memory.semantic_memory import SOURCE_KINDS
from modules.soul.identity_state.identity_state import active_character_id
from modules.soul.person_profiles import _clear_person_profile_store_cache
from modules.soul.person_profiles.person_profile import (
    PERSON_PROFILES_VERSION,
    PersonProfileStore,
)

WRITERS = (
    ("upsert_profile", ("pat",)),
    ("add_relationship_note", ("pat", "likes tea")),
    ("set_preference", ("pat", "drink", "tea")),
    ("set_consent_boundary", ("pat", "photos", "declined")),
)
TOOLS = (
    (tools.upsert_person_profile, ("pat",)),
    (tools.add_person_relationship_note, ("pat", "likes tea")),
    (tools.set_person_preference, ("pat", "drink", "tea")),
    (tools.set_person_consent_boundary, ("pat", "photos", "declined")),
)
SECTIONS = {
    "add_relationship_note": lambda p: p["relationship_notes"][-1],
    "set_preference": lambda p: p["preferences"]["drink"],
    "set_consent_boundary": lambda p: p["consent_boundaries"]["photos"],
}


class ProfileSourceKindTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = mock.patch.dict(os.environ, {"SARAH_STATE_DIR": tmp.name})
        env.start()
        self.addCleanup(env.stop)
        _clear_person_profile_store_cache()
        self.addCleanup(_clear_person_profile_store_cache)
        token = active_character_id.set("sarah")
        self.addCleanup(active_character_id.reset, token)
        self.store = PersonProfileStore(character_id="sarah")

    def _kinds(self, writer):
        profile = self.store.get_profile("pat")
        kinds = [profile["provenance"][-1]["source_kind"]]
        if writer in SECTIONS:
            kinds.append(SECTIONS[writer](profile)["source_kind"])
        return set(kinds)

    def test_each_writer_stores_the_given_kind(self):
        for writer, args in WRITERS:
            for kind in SOURCE_KINDS:
                with self.subTest(writer=writer, kind=kind):
                    getattr(self.store, writer)(*args, source_kind=kind)
                    self.assertEqual(self._kinds(writer), {kind})

    def test_default_kind_is_inferred(self):
        for writer, args in WRITERS:
            with self.subTest(writer=writer):
                getattr(self.store, writer)(*args)
                self.assertEqual(self._kinds(writer), {"inferred"})

    def test_bad_kind_writes_nothing(self):
        calls = [getattr(self.store, writer) for writer, _ in WRITERS]
        calls += [tool for tool, _ in TOOLS]
        for call, (_, args) in zip(calls, WRITERS + TOOLS):
            for kind in ("unknown", "rumor", "", None):
                with self.subTest(call=call.__name__, kind=kind):
                    with self.assertRaises(ValueError):
                        call(*args, source_kind=kind)
        self.assertFalse(os.path.exists(self.store.storage_path))

    def test_tools_pass_the_kind_through(self):
        for (writer, _), (tool, args) in zip(WRITERS, TOOLS):
            with self.subTest(tool=tool.__name__):
                tool(*args, source_kind="tool_evidence")
                self.assertEqual(self._kinds(writer), {"tool_evidence"})
                tool(*args)
                self.assertEqual(self._kinds(writer), {"inferred"})

    def test_summary_shows_the_kind(self):
        self.store.add_relationship_note("pat", "likes tea", source="chat",
                                         source_kind="user_stated")
        self.assertIn("from chat, user said)", self.store.summary("pat"))

    def test_legacy_note_reads_as_source_unknown(self):
        note = {"note": "likes tea", "source": "chat", "confidence": 0.5,
                "recorded_at": "2026-01-01T00:00:00"}
        person = {"person_id": "pat", "display_name": "Pat",
                  "relationship_notes": [note], "preferences": {},
                  "consent_boundaries": {}, "provenance": []}
        os.makedirs(os.path.dirname(self.store.storage_path))
        with open(self.store.storage_path, "w", encoding="utf-8") as stream:
            json.dump({"version": PERSON_PROFILES_VERSION,
                       "people": {"pat": person}}, stream)
        self.assertIn("from chat, source unknown)", self.store.summary("pat"))


if __name__ == "__main__":
    unittest.main()
