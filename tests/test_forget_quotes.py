"""Forgetting a fact or episode erases its verbatim copies elsewhere (journal,
recent conversation, action proposals); backups keep theirs by design."""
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
from modules.memory.conversation import record_turn, recent_turns
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.forget_quotes import erase_quotes, quoting
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.action_proposals import _clear_action_proposal_store_cache, get_action_proposal_store
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.soul.reflection_log.reflection_log import (
    ENTRY_AUTONOMOUS, _clear_reflection_log_store_cache, get_reflection_log_store)

SECRET = "my sister Ana lives in Lisbon"


class ForgetQuotes(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=self.root))
        for clear in (_clear_semantic_store_cache, _clear_episodic_store_cache,
                      _clear_action_proposal_store_cache, _clear_reflection_log_store_cache):
            clear()
            self.addCleanup(clear)
        for var, value in ((active_character_id, "sarah"), (active_person_id, None)):
            self.addCleanup(var.reset, var.set(value))
        self.journal = get_reflection_log_store("sarah")
        self.proposals = get_action_proposal_store("sarah")

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue(), err.getvalue()

    def state_text(self):
        return "".join(path.read_text(encoding="utf-8", errors="replace")
                       for path in Path(self.root).rglob("*.json"))

    def copies(self):
        self.journal.append(kind=ENTRY_AUTONOMOUS, content=f"I learned that {SECRET.upper()}.")
        self.journal.append(kind=ENTRY_AUTONOMOUS, content="The weather was fine.")
        record_turn("sarah", "local:operator", f"Remember: {SECRET}", "Noted.")
        record_turn("sarah", "local:operator", "How are you?", "Fine.")
        done = self.proposals.propose("add_semantic_fact", {"topic": "family", "value": SECRET},
                                      rationale="the operator said so")
        self.proposals.approve(done)
        self.proposals.validate_and_consume(done, "add_semantic_fact", {"topic": "family", "value": SECRET})
        self.proposals.record_outcome(done, "stored", success=True)
        pending = self.proposals.propose("add_semantic_fact", {"topic": "family", "value": SECRET})
        unrelated = self.proposals.propose("add_interest", {"interest": "tea"})
        return done, pending, unrelated

    def test_forgetting_a_fact_erases_its_copies_and_cancels_pending_actions(self):
        done, pending, unrelated = self.copies()
        fact_id = get_semantic_store("sarah").add_fact("family", SECRET)
        code, out, err = self.ctl("forget-fact", str(fact_id), "--reason", "private")
        self.assertEqual(code, 0, err)
        self.assertIn("Copies erased: 1 journal entries, 1 conversation turns, 2 action proposals", out)
        self.assertNotIn("lisbon", self.state_text().casefold())
        self.assertEqual([e["content"] for e in self.journal.list()], ["The weather was fine."])
        self.assertEqual([t["user"] for t in recent_turns("sarah", "local:operator")], ["How are you?"])
        self.assertEqual(self.proposals.get(done)["status"], "executed")
        self.assertEqual(self.proposals.get(done)["args"]["value"], "[forgotten]")
        self.assertEqual(self.proposals.get(pending)["status"], "rejected")
        self.assertEqual(self.proposals.get(unrelated)["status"], "proposed")

    def test_forgetting_an_episode_does_the_same(self):
        self.copies()
        episode_id = get_episodic_store("sarah").record("task", SECRET, source="cli")
        code, out, err = self.ctl("forget-episode", str(episode_id), "--reason", "private")
        self.assertEqual(code, 0, err)
        self.assertNotIn("lisbon", self.state_text().casefold())

    def test_short_values_erase_nothing_elsewhere(self):
        self.journal.append(kind=ENTRY_AUTONOMOUS, content="Ana said hello.")
        self.assertIsNone(quoting(["Ana", " ", None]))
        self.assertEqual(erase_quotes("sarah", ["Ana"]), {"journal": 0, "conversation": 0, "proposals": 0})
        self.assertEqual(len(self.journal.list()), 1)

    def test_a_missing_fact_touches_nothing(self):
        self.copies()
        before = self.state_text()
        code, _, _ = self.ctl("forget-fact", "999", "--reason", "private")
        self.assertEqual(code, 1)
        self.assertEqual(self.state_text(), before)

    def test_whole_topic_takes_every_revision(self):
        store = get_semantic_store("sarah")
        store.add_fact("family", "an older revision here")
        fact_id = store.add_fact("family", SECRET)
        self.journal.append(kind=ENTRY_AUTONOMOUS, content="Recalled: an older revision here.")
        code, out, err = self.ctl("forget-fact", str(fact_id), "--reason", "private", "--whole-topic")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.journal.list(), [])
        self.assertNotIn("older revision", json.dumps(self.journal.to_dict()))


if __name__ == "__main__":
    unittest.main()
