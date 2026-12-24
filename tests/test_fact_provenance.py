import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import (
    SOURCE_KINDS,
    SemanticMemoryStore,
    _clear_semantic_store_cache,
    get_semantic_store,
    render_facts,
)
from modules.memory.semantic_tools import add_semantic_fact, consolidate_episode
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.tools.tool_registry import argument_schema, validate_arguments

_LEGACY_SCHEMA = """
CREATE TABLE facts (
    fact_id INTEGER PRIMARY KEY AUTOINCREMENT, character_id TEXT NOT NULL,
    person_id TEXT, topic TEXT NOT NULL, value TEXT NOT NULL,
    source_episode_id INTEGER, source_note TEXT,
    confidence REAL NOT NULL DEFAULT 0.5, salience REAL NOT NULL DEFAULT 0.5,
    status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL,
    superseded_at TEXT, metadata_json TEXT
);
INSERT INTO facts (character_id, topic, value, created_at)
VALUES ('sarah', 'home', 'has a garden', '2026-01-01T00:00:00');
"""


class _StateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, SARAH_STATE_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        _clear_semantic_store_cache()
        _clear_episodic_store_cache()
        active_character_id.set("sarah")
        active_person_id.set(None)
        self.store = get_semantic_store("sarah")


class SourceKindTests(_StateCase):
    def _legacy(self):
        os.makedirs(os.path.dirname(self.store.storage_path))
        conn = sqlite3.connect(self.store.storage_path)
        conn.executescript(_LEGACY_SCHEMA)
        conn.close()

    def test_legacy_rows_read_as_unknown_without_a_write(self):
        self._legacy()
        with open(self.store.storage_path, "rb") as stream:
            before = stream.read()
        self.assertEqual(self.store.retrieve(strict=True)[0]["source_kind"], "unknown")
        self.assertEqual(self.store.get_fact(1)["source_kind"], "unknown")
        with open(self.store.storage_path, "rb") as stream:
            self.assertEqual(stream.read(), before)

    def test_migration_keeps_rows_and_is_idempotent(self):
        self._legacy()
        self.store.add_fact("pet", "likes cats", source_kind="user_stated")
        self.store.add_fact("food", "likes tea")
        kinds = {f["topic"]: f["source_kind"] for f in self.store.retrieve()}
        self.assertEqual(kinds, {"home": "unknown", "pet": "user_stated", "food": "inferred"})
        self.assertEqual(self.store.get_fact(1)["value"], "has a garden")

    def test_invalid_kind_writes_nothing(self):
        for kind in ("unknown", "rumor", "", None):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                self.store.add_fact("home", "has a garden", source_kind=kind)
        self.assertFalse(os.path.exists(self.store.storage_path))

    def test_tools_store_and_validate_the_kind(self):
        episode = get_episodic_store("sarah").record("conversation", "talked", source="cli")
        add_semantic_fact("pet", "likes cats", source_kind="user_stated")
        consolidate_episode(episode, "food", "likes tea", source_kind="tool_evidence")
        kinds = {f["topic"]: f["source_kind"] for f in self.store.retrieve()}
        self.assertEqual(kinds, {"pet": "user_stated", "food": "tool_evidence"})
        for call in (lambda: add_semantic_fact("a", "b", source_kind="rumor"),
                     lambda: consolidate_episode(episode, "a", "b", source_kind="rumor")):
            with self.assertRaises(ValueError):
                call()
        self.assertEqual(self.store.count(), 2)

    def test_tool_args_schema_types_source_kind(self):
        for func, args in ((add_semantic_fact, {"topic": "a", "value": "b"}),
                           (consolidate_episode, {"episode_id": 1, "topic": "a", "value": "b"})):
            with self.subTest(tool=func.__name__):
                info = {"func": func, "args_schema": argument_schema(func), "description": ""}
                self.assertEqual(info["args_schema"]["properties"]["source_kind"],
                                 {"type": "string"})
                validate_arguments(info, {**args, "source_kind": "generated"})
                for bad in (None, 3):
                    with self.assertRaises(TypeError):
                        validate_arguments(info, {**args, "source_kind": bad})

    def test_render_distinguishes_kinds(self):
        for kind in SOURCE_KINDS:
            self.store.add_fact(kind, "x", source_kind=kind, confidence=0.8)
        lines = render_facts("sarah", self.store.retrieve()).splitlines()
        self.assertEqual(sorted(lines), sorted([
            "- [user_stated] x - user said - confidence 0.80",
            "- [inferred] x - I inferred - confidence 0.80",
            "- [tool_evidence] x - tool evidence - confidence 0.80",
            "- [generated] x - generated - confidence 0.80",
        ]))


class ReassertionTests(_StateCase):
    def test_identical_reassertion_returns_the_same_fact(self):
        for person in (None, "alice"):
            with self.subTest(person=person):
                first = self.store.add_fact("home", "has a garden", person_id=person,
                                            confidence=0.4)
                before = self.store.count()
                again = self.store.add_fact("home", "has a garden", person_id=person,
                                            confidence=0.9)
                self.assertEqual(again, first)
                self.assertEqual(self.store.count(), before)
                self.assertEqual(self.store.get_fact(first)["confidence"], 0.4)
                self.assertEqual(self.store.get_fact(first)["status"], "active")

    def test_changed_value_or_kind_supersedes(self):
        first = self.store.add_fact("home", "has a garden")
        for value, kind in (("has a garden", "user_stated"), ("has a yard", "user_stated"),
                            ("has a garden", "inferred")):
            with self.subTest(value=value, kind=kind):
                before = self.store.count()
                new = self.store.add_fact("home", value, source_kind=kind)
                self.assertEqual(self.store.count(), before + 1)
                self.assertEqual([f["fact_id"] for f in self.store.retrieve()], [new])
        self.assertEqual(self.store.get_fact(first)["status"], "superseded")

    def test_empty_person_id_is_the_general_scope(self):
        first = self.store.add_fact("home", "has a garden", person_id="")
        self.assertEqual(self.store.add_fact("home", "has a garden"), first)
        self.store.add_fact("home", "has a yard", person_id="")
        self.assertEqual([f["value"] for f in self.store.retrieve()], ["has a yard"])

    def test_tools_say_when_a_fact_was_already_known(self):
        episode = get_episodic_store("sarah").record("conversation", "talked", source="cli")
        self.assertEqual(add_semantic_fact("pet", "likes cats"), "Added fact #1.")
        for result in (add_semantic_fact("pet", "likes cats"),
                       consolidate_episode(episode, "pet", "likes cats")):
            self.assertEqual(result, "Already known as fact #1; nothing added.")
        self.assertEqual(self.store.count(), 1)


if __name__ == "__main__":
    unittest.main()
