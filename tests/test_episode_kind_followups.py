import os
import tempfile
import unittest
from unittest.mock import patch

from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.memory.semantic_tools import consolidate_episode
from modules.soul.action_proposals import ActionProposalStore
from modules.soul.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import active_character_id, active_person_id


class _State(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root, HOME=root))
        for clear in (_clear_goal_store_cache, _clear_episodic_store_cache, _clear_semantic_store_cache):
            clear()
            self.addCleanup(clear)
        for var, value in ((active_person_id, None), (active_character_id, "sarah")):
            self.addCleanup(var.reset, var.set(value))


class ActionOutcomeEpisodeKind(_State):
    def test_outcome_episode_is_tool_evidence(self):
        goal_id = get_goal_store("sarah").create_goal("fixture goal")
        store = ActionProposalStore("sarah")
        args = {"interest": "fixture"}
        pid = store.propose("add_interest", args, goal_id=goal_id)
        store.approve(pid)
        self.assertIsNotNone(store.validate_and_consume(pid, "add_interest", args))
        store.record_outcome(pid, "done", success=True)
        _clear_goal_store_cache()
        links = get_goal_store("sarah").get_goal(goal_id)["linked_episode_ids"]
        episode = get_episodic_store("sarah").get_by_id(links[-1])
        self.assertEqual(episode["source"], "action_proposals")
        self.assertEqual(episode["source_kind"], "tool_evidence")


class ConsolidationDefault(_State):
    def consolidate(self, episode_kind, **kwargs):
        episode_id = get_episodic_store("sarah").record("note", "fixture", source_kind=episode_kind)
        reply = consolidate_episode(episode_id, "topic-" + episode_kind, "value", **kwargs)
        self.assertIn("fact #", reply.lower())
        return get_semantic_store("sarah").retrieve(topic="topic-" + episode_kind)[0]["source_kind"]

    def test_omitted_kind_inherits_and_explicit_kind_wins(self):
        self.assertEqual(self.consolidate("tool_evidence"), "tool_evidence")
        self.assertEqual(self.consolidate("generated", source_kind="inferred"), "inferred")


if __name__ == "__main__":
    unittest.main()
