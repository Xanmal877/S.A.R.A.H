import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.memory import memory_tools
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import get_goal_store
from modules.soul.identity_state import active_character_id, get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.soul.reflection_log import get_reflection_log_store


class StorageScopeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.addCleanup(active_character_id.reset, active_character_id.set("scope-probe"))

    def test_root_switch_does_not_reuse_another_profiles_stores(self):
        cid = active_character_id.get()
        get_identity_state(cid).add_interest("private")
        get_episodic_store(cid).record("task", "private")
        get_semantic_store(cid).add_fact("color", "private")
        get_goal_store(cid).create_goal("private")
        get_action_proposal_store(cid).propose("add_interest", {"interest": "private"})
        get_person_profile_store(cid).set_preference("caller", "color", "private")
        get_reflection_log_store(cid).append(kind="autonomous", content="private")
        memory_tools.store_memory("color", "private")
        memory_tools.record_change("private", "example", "done")
        reads = {
            "identity": lambda: get_identity_state(cid).interests,
            "episodes": lambda: get_episodic_store(cid).retrieve(),
            "facts": lambda: get_semantic_store(cid).retrieve(),
            "goals": lambda: get_goal_store(cid).list_goals(),
            "approvals": lambda: get_action_proposal_store(cid).list_pending(),
            "people": lambda: get_person_profile_store(cid).get_profile("caller"),
            "reflections": lambda: get_reflection_log_store(cid).list(),
            "memory": lambda: memory_tools.retrieve_memory("color"),
            "history": memory_tools.get_recent_changes,
        }
        for name, read in reads.items():
            with self.subTest(store=name):
                self.assertIn("private", str(read()))
                with patch.dict(os.environ, SARAH_STATE_DIR=str(self.root / "other")):
                    self.assertNotIn("private", str(read()))
                self.assertIn("private", str(read()))
        with patch.dict(os.environ, SARAH_STATE_DIR=str(self.root / "other")):
            memory_tools.store_memory("color", "other")
            self.assertEqual(memory_tools.retrieve_memory("color"), "other")
        self.assertEqual(memory_tools.retrieve_memory("color"), "private")

    def test_character_alias_cannot_redirect_a_write(self):
        get_identity_state("sarah").add_interest("original")
        (self.root / "state" / "alias").symlink_to("sarah", target_is_directory=True)
        for invalid in ("alias", "tama/../sarah", "../state/sarah", str(self.root / "state/sarah"), "", ".", ".."):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                get_identity_state(invalid).add_interest("redirected")
        self.assertEqual(get_identity_state("sarah").interests, ["original"])
