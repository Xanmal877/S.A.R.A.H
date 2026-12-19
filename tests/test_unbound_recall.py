import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.context import assemble_character_context
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.memory.semantic_tools import add_semantic_fact
from modules.soul.goals import get_goal_store
from modules.soul.goals.goal_selection import select_goal
from modules.soul.identity_state import active_character_id, active_person_id
from modules.soul.person_profiles import get_person_profile_store
from modules.tools.executor import executor
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry


class UnboundRecallTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.addCleanup(active_character_id.reset, active_character_id.set("sarah"))
        self.addCleanup(active_person_id.reset, active_person_id.set(None))
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        register_all_tools()
        for person, label in [(None, "shared"), ("alice", "violet"), ("bob", "topaz")]:
            episode = get_episodic_store().record("task", label + " story", person_id=person)
            get_semantic_store().add_fact("color", label + " fact", person_id=person)
            get_goal_store().create_goal(label + " goal", person_id=person, status="active")
            if person:
                get_person_profile_store().upsert_profile(person, display_name=label)
            if person == "alice":
                self.private_episode = episode

    def test_unattended_context_and_selection_see_only_general_records(self):
        for query in ("violet", "nothing-matches"):
            text = assemble_character_context(goal=query).split("Current goal/task: " + query)[1]
            for item in ("story", "fact", "goal"):
                self.assertIn("shared " + item, text)
            self.assertNotIn("violet", text)
            self.assertNotIn("topaz", text)
        decision = select_goal("sarah")
        self.assertEqual([row["title"] for row in decision["candidates"]], ["shared goal"])

    def test_model_reads_cannot_choose_a_caller(self):
        for person in (None, "bob"):
            active_person_id.set(person)
            for tool in ("retrieve_episodes", "retrieve_facts", "list_active_goals",
                         "get_memory_summary", "get_semantic_fact_summary", "get_person_profile"):
                with self.subTest(person=person, tool=tool):
                    result = asyncio.run(executor.execute(tool))
                    self.assertNotIn("violet", result)
                    if person:
                        self.assertIn("topaz", result)
                    elif tool != "get_person_profile":
                        self.assertIn("shared", result)
                    if tool not in ("get_memory_summary", "get_semantic_fact_summary"):
                        forged = asyncio.run(executor.execute(tool, person_id="alice"))
                        self.assertNotIn("violet", forged)
            self.assertNotIn("list_person_profiles", registry.list_tools())

    def test_private_provenance_cannot_be_relabelled_or_published(self):
        result = add_semantic_fact("derived", "violet", source_episode_id=self.private_episode)
        self.assertIn("Added fact", result)
        self.assertEqual(get_semantic_store().retrieve(topic="derived")[0]["person_id"], "alice")
        conflict = add_semantic_fact("forged", "violet", source_episode_id=self.private_episode,
                                     person_id="bob")
        self.assertIn("Refused", conflict)
        self.assertEqual(get_semantic_store().retrieve(topic="forged"), [])
