"""Opinions have a kind and a source, the owner corrects them, disagreements wait (#127)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.identity_tools import form_opinion
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.identity_state.identity_state import (
    _clear_identity_state_cache, active_person_id, get_identity_state)


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        self.state = get_identity_state("sarah")

    def opinion(self, topic="rust"):
        return self.state.to_dict()["opinions"].get(topic)


class Kinds(Case):
    def test_without_a_kind_it_is_unsure(self):
        form_opinion("rust", "worth learning")
        self.assertEqual((self.opinion()["kind"], self.opinion()["basis"]), ("unsure", ""))
        self.assertIn("rust: worth learning (unsure)", self.state.summary())

    def test_a_fact_needs_a_source_the_runtime_can_find(self):
        for rests_on in ("", "fact:99", "episode:99", "a book", "fact:x"):
            with self.subTest(rests_on=rests_on):
                said = form_opinion("rust", "has no null", kind="fact", rests_on=rests_on)
                self.assertIn("stored as 'view'", said)
                self.assertEqual((self.opinion()["kind"], self.opinion()["basis"]), ("view", ""))
        self.assertIn("(view)", self.state.summary())
        self.assertIn("A view is your own opinion", self.state.summary())

    def test_a_fact_that_rests_on_a_stored_fact_or_episode(self):
        fact = get_semantic_store("sarah").add_fact("rust", "has no null")
        episode = get_episodic_store("sarah").record("observation", "we read about rust")
        for rests_on in (f"fact:{fact}", f"episode:{episode}"):
            with self.subTest(rests_on=rests_on):
                self.state.form_opinion("rust", "has no null", kind="fact", rests_on=rests_on)
                self.assertEqual(self.opinion("rust")["kind"], "fact")

    def test_another_persons_fact_is_not_a_source(self):
        fact = get_semantic_store("sarah").add_fact("rust", "has no null", person_id="discord:1")
        token = active_person_id.set("discord:2")
        self.addCleanup(active_person_id.reset, token)
        said = form_opinion("rust", "has no null", kind="fact", rests_on=f"fact:{fact}")
        self.assertIn("No source like that", said)

    def test_an_unknown_kind_and_an_old_record_are_unsure(self):
        self.assertIn("not a kind", form_opinion("rust", "good", kind="gospel"))
        self.assertEqual(self.opinion()["kind"], "unsure")
        with self.state._edit() as state:
            state["opinions"] = {"tea": {"opinion": "nice", "reasoning": "", "updated_at": "2026-01-01T00:00:00"}}
        self.assertIn("tea: nice (unsure)", self.state.summary())


if __name__ == "__main__":
    unittest.main()
