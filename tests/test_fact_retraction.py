import asyncio
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.memory.semantic_memory import (
    SemanticMemoryStore,
    _clear_semantic_store_cache,
    get_semantic_store,
    render_facts,
)
from modules.memory.semantic_tools import retract_semantic_fact
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.tools import init_tools  # noqa: F401 - registers the real tools
from modules.tools.tool_orchestrator import ToolOrchestrator


class _StubLLM:
    def __init__(self, decisions):
        self._decisions = [json.dumps(d) for d in decisions]

    async def generate_decision(self, prompt):
        return self._decisions.pop(0)


class _StateCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, SARAH_STATE_DIR=tmp.name)
        env.start()
        self.addCleanup(env.stop)
        _clear_semantic_store_cache()
        self.addCleanup(_clear_semantic_store_cache)
        for var, value in ((active_character_id, "sarah"), (active_person_id, None)):
            self.addCleanup(var.reset, var.set(value))
        self.store = get_semantic_store("sarah")


class StoreRetractionTests(_StateCase):
    def test_retracted_fact_leaves_recall_and_render(self):
        fact_id = self.store.add_fact("pet", "has a dog")
        fact = self.store.retract_fact(fact_id, "never had one", "operator")
        self.assertEqual(fact["status"], "retracted")
        self.assertEqual(self.store.retrieve(), [])
        self.assertEqual(self.store.summary(), "")
        self.assertEqual(render_facts("sarah", [fact]), "")

    def test_history_keeps_the_row_reason_and_metadata(self):
        fact_id = self.store.add_fact("pet", "has a dog", metadata={"seen": 2})
        self.store.retract_fact(fact_id, "never had one", "operator")
        fact = self.store.get_fact(fact_id)
        self.assertEqual(self.store.retrieve(active_only=False), [fact])
        self.assertEqual(fact["value"], "has a dog")
        self.assertEqual(fact["metadata"]["seen"], 2)
        self.assertEqual(fact["metadata"]["retraction"], {
            "reason": "never had one", "by": "operator", "at": fact["superseded_at"]})

    def test_non_object_metadata_is_kept(self):
        fact_id = self.store.add_fact("pet", "has a dog", metadata=[1, 2])
        fact = self.store.retract_fact(fact_id, "wrong", "operator")
        self.assertEqual(fact["metadata"]["raw"], [1, 2])

    def test_second_retraction_changes_nothing(self):
        fact_id = self.store.add_fact("pet", "has a dog")
        first = self.store.retract_fact(fact_id, "wrong", "operator")
        self.assertIsNone(self.store.retract_fact(fact_id, "again", "operator"))
        self.assertIn("not active", retract_semantic_fact(fact_id, "again"))
        self.assertEqual(self.store.get_fact(fact_id), first)

    def test_superseded_and_missing_facts_are_not_retractable(self):
        old = self.store.add_fact("pet", "has a dog")
        self.store.add_fact("pet", "has a cat")
        self.assertIsNone(self.store.retract_fact(old, "wrong", "operator"))
        self.assertIsNone(self.store.retract_fact(999, "wrong", "operator"))
        self.assertEqual(self.store.get_fact(old)["status"], "superseded")

    def test_empty_reason_writes_nothing(self):
        fact_id = self.store.add_fact("pet", "has a dog")
        before = self.store.get_fact(fact_id)
        for reason in ("", "   ", None):
            with self.subTest(reason=reason), self.assertRaises(ValueError):
                self.store.retract_fact(fact_id, reason, "operator")
        self.assertIn("needs a reason", retract_semantic_fact(fact_id, " "))
        self.assertEqual(self.store.get_fact(fact_id), before)

    def test_another_characters_fact_is_untouched(self):
        other = SemanticMemoryStore("other", self.store.storage_path)
        fact_id = other.add_fact("pet", "has a dog")
        self.assertIsNone(self.store.retract_fact(fact_id, "wrong", "operator"))
        self.assertIn("not found", retract_semantic_fact(fact_id, "wrong"))
        self.assertEqual(other.get_fact(fact_id)["status"], "active")

    def test_new_assertion_after_retraction_is_a_fresh_fact(self):
        old = self.store.add_fact("pet", "has a dog")
        self.store.retract_fact(old, "wrong", "operator")
        fact_id, already_known = self.store.assert_fact("pet", "has a dog")
        self.assertFalse(already_known)
        self.assertNotEqual(fact_id, old)
        self.assertEqual([f["fact_id"] for f in self.store.retrieve()], [fact_id])
        self.assertEqual(self.store.get_fact(old)["status"], "retracted")


class ToolRetractionTests(_StateCase):
    def test_bound_caller_retracts_only_own_and_general_facts(self):
        own = self.store.add_fact("pet", "has a dog", person_id="alice")
        theirs = self.store.add_fact("pet", "has a cat", person_id="bob")
        general = self.store.add_fact("home", "has a garden")
        active_person_id.set("alice")
        self.assertIn("another person", retract_semantic_fact(theirs, "wrong"))
        self.assertEqual(self.store.get_fact(theirs)["status"], "active")
        for fact_id in (own, general):
            self.assertEqual(retract_semantic_fact(fact_id, "wrong"), f"Retracted fact #{fact_id}.")
            self.assertEqual(self.store.get_fact(fact_id)["metadata"]["retraction"]["by"], "sarah (model) for alice")

    def test_unbound_retraction_is_hers_not_the_operators(self):
        # Owner, Dec 24: she must not manufacture operator corrections; the tool is her retraction (#79).
        fact_id = self.store.add_fact("pet", "has a dog", person_id="bob")
        retract_semantic_fact(fact_id, "wrong")
        self.assertEqual(self.store.get_fact(fact_id)["metadata"]["retraction"]["by"], "sarah (model)")

    def test_call_without_a_proposal_does_not_retract(self):
        fact_id = self.store.add_fact("pet", "has a dog")
        llm = _StubLLM([
            {"tool": "retract_semantic_fact", "args": {"fact_id": fact_id, "reason": "wrong"}},
            {"final_answer": "done"},
        ])
        orchestrator = ToolOrchestrator(llm, character_id="sarah")
        with patch.object(orchestrator, "_approval_required_message",
                          wraps=orchestrator._approval_required_message) as refusal:
            asyncio.run(orchestrator.process_request("forget that"))
        refusal.assert_called_once_with("retract_semantic_fact")
        self.assertEqual(self.store.get_fact(fact_id)["status"], "active")


if __name__ == "__main__":
    unittest.main()
