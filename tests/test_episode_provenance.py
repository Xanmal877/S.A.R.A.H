import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.episodic_tools import record_episode, retrieve_episodes
from modules.memory.semantic_memory import SOURCE_KINDS, _clear_semantic_store_cache, get_semantic_store
from modules.memory.semantic_tools import consolidate_episode
from modules.backup import create_backup, verify_backup
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.tools.tool_registry import argument_schema, validate_arguments

_LEGACY_SCHEMA = """
CREATE TABLE episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL,
    character_id TEXT NOT NULL, person_id TEXT, kind TEXT NOT NULL,
    content TEXT NOT NULL, source TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0.5, salience REAL NOT NULL DEFAULT 0.5,
    goal_id TEXT, metadata_json TEXT
);
INSERT INTO episodes (recorded_at, character_id, kind, content, source)
VALUES ('2026-01-01T00:00:00', 'sarah', 'task', 'planted a garden', 'cli');
"""


class _StateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, SARAH_STATE_DIR=str(self.root / "state"))
        env.start()
        self.addCleanup(env.stop)
        _clear_semantic_store_cache()
        _clear_episodic_store_cache()
        active_character_id.set("sarah")
        active_person_id.set(None)
        self.store = get_episodic_store("sarah")

    def legacy(self):
        os.makedirs(os.path.dirname(self.store.storage_path))
        conn = sqlite3.connect(self.store.storage_path)
        conn.executescript(_LEGACY_SCHEMA)
        conn.close()

    def columns(self):
        conn = sqlite3.connect(self.store.storage_path)
        try:
            return [row[1] for row in conn.execute("PRAGMA table_info(episodes)")]
        finally:
            conn.close()

    def fact_kind(self, episode_id, **kwargs):
        consolidate_episode(episode_id, f"topic{episode_id}", "value", **kwargs)
        return get_semantic_store("sarah").retrieve(topic=f"topic{episode_id}")[0]["source_kind"]


class EpisodeSourceKindTests(_StateCase):
    def test_kind_is_stored_and_shown(self):
        key = self.store.record("conversation", "likes tea", source="cli", source_kind="user_stated")
        for episode in (self.store.get_by_id(key), self.store.retrieve()[0]):
            self.assertEqual((episode["source_kind"], episode["source"]), ("user_stated", "cli"))
        self.assertIn("likes tea - user said - confidence", self.store.summary())
        self.assertIn("user said", retrieve_episodes())

    def test_default_is_inferred(self):
        key = self.store.record("task", "guessed")
        self.assertEqual(self.store.get_by_id(key)["source_kind"], "inferred")
        self.assertIn("I inferred", self.store.summary())

    def test_invalid_kind_writes_nothing(self):
        for kind in ("unknown", "rumor", "", None):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.store.record("task", "x", source_kind=kind)
        self.assertFalse(os.path.exists(self.store.storage_path))

    def test_legacy_database_reads_as_unknown_without_a_write(self):
        self.legacy()
        before = Path(self.store.storage_path).read_bytes()
        self.assertEqual(self.store.retrieve(strict=True)[0]["source_kind"], "unknown")
        self.assertEqual(self.store.get_by_id(1)["source_kind"], "unknown")
        self.assertIn("source unknown", self.store.summary())
        self.assertEqual(Path(self.store.storage_path).read_bytes(), before)

    def test_first_write_migrates_and_keeps_rows(self):
        self.legacy()
        self.store.record("task", "new", source_kind="generated")
        self.store.record("task", "newer")
        self.assertEqual(self.columns().count("source_kind"), 1)
        kinds = {e["content"]: e["source_kind"] for e in self.store.retrieve()}
        self.assertEqual(kinds, {"planted a garden": "unknown", "new": "generated", "newer": "inferred"})

    def test_forget_migrates_and_the_tombstone_keeps_the_kind(self):
        key = self.store.record("task", "secret", source_kind="tool_evidence")
        self.assertEqual(self.store.forget_episode(key, "wrong"), 1)
        conn = sqlite3.connect(self.store.storage_path)
        row = conn.execute("SELECT content, source_kind FROM episodes WHERE id=?", (key,)).fetchone()
        conn.close()
        self.assertEqual(row, ("", "tool_evidence"))
        self.assertIsNone(self.store.get_by_id(key))

    def test_migrated_database_backs_up_and_verifies(self):
        self.legacy()
        self.store.record("task", "new")
        backup = self.root / "backup"
        create_backup(backup)
        copied = backup / "state" / "sarah" / "episodes.sqlite"
        self.assertTrue(copied.is_file())
        self.assertEqual(verify_backup(backup), [])


class ToolTests(_StateCase):
    def test_record_episode_passes_the_kind_through(self):
        record_episode("conversation", "said so", source_kind="user_stated")
        self.assertEqual(self.store.retrieve()[0]["source_kind"], "user_stated")
        info = {"func": record_episode, "args_schema": argument_schema(record_episode), "description": ""}
        self.assertEqual(info["args_schema"]["properties"]["source_kind"], {"type": "string"})
        validate_arguments(info, {"kind": "task", "content": "c", "source_kind": "generated"})

    def test_consolidation_inherits_every_known_kind(self):
        for kind in SOURCE_KINDS:
            with self.subTest(kind=kind):
                key = self.store.record("task", kind, source_kind=kind)
                self.assertEqual(self.fact_kind(key), kind)

    def test_consolidation_of_a_legacy_episode_is_inferred(self):
        self.legacy()
        self.assertEqual(self.fact_kind(1), "inferred")
        self.assertNotIn("source_kind", self.columns())

    def test_explicit_kind_wins(self):
        key = self.store.record("task", "said", source_kind="user_stated")
        self.assertEqual(self.fact_kind(key, source_kind="generated"), "generated")
        with self.assertRaises(ValueError):
            consolidate_episode(key, "other", "value", source_kind="")


if __name__ == "__main__":
    unittest.main()
