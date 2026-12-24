import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.llmClient import LLMClient
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.identity_state.identity_state import active_character_id


class DeclaredTextModelRefusesImages(unittest.TestCase):
    def describe(self, model):
        client = LLMClient(model=model, api_type="ollama")
        with patch.object(LLMClient, "_request_local", return_value={"response": "a desk"}) as sent:
            try:
                return asyncio.run(client.describe_image("aW1n", "describe")), sent.call_count
            except RuntimeError as refused:
                return str(refused), sent.call_count

    def test_declared_text_only_model_is_refused_without_a_request(self):
        text, requests = self.describe("ornith-1.5:9b")
        self.assertEqual((text, requests), ("describe_image() refused: model ornith-1.5:9b has no image input.", 0))

    def test_declared_vision_model_is_asked(self):
        self.assertEqual(self.describe("gemma4:e4b"), ("a desk", 1))

    def test_undeclared_model_keeps_todays_behaviour(self):
        self.assertEqual(self.describe("fixture"), ("a desk", 1))


class RecallShowsFactIds(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        _clear_semantic_store_cache()
        self.addCleanup(_clear_semantic_store_cache)
        token = active_character_id.set("sarah")
        self.addCleanup(active_character_id.reset, token)

    def test_retrieve_facts_lists_the_id_a_retraction_needs(self):
        from modules.memory.semantic_tools import retract_semantic_fact, retrieve_facts
        fact_id = get_semantic_store("sarah").add_fact("drink", "likes tea", source_kind="user_stated")
        self.assertEqual(retrieve_facts(topic="drink"),
                         f"- #{fact_id} [drink] likes tea - user said - confidence 0.50")
        retract_semantic_fact(fact_id, "wrong")
        self.assertEqual(retrieve_facts(topic="drink"), "No matching facts found.")


if __name__ == "__main__":
    unittest.main()
