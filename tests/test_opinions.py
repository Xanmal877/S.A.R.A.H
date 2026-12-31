"""Opinions have a kind and a source, the owner corrects them, disagreements wait (#127)."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.memory import local_mark, local_records
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.forget_quotes import erase_quotes
from modules.memory.identity_tools import form_opinion
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.identity_state.identity_state import (
    _clear_identity_state_cache, active_person_id, get_identity_state)

REPO = Path(__file__).parents[1]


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


class Disagreements(Case):
    def newer(self, value="we changed it"):
        return f"episode:{get_episodic_store('sarah').record('observation', value)}"

    def test_a_different_opinion_waits_and_the_present_one_stays(self):
        form_opinion("rust", "worth learning")
        said = form_opinion("rust", "too hard", reasoning="the borrow checker")
        self.assertIn("waits for the owner", said)
        self.assertEqual(self.opinion()["opinion"], "worth learning")
        [waiting] = self.state.to_dict()["waiting"]
        self.assertEqual((waiting["topic"], waiting["opinion"], waiting["reasoning"]),
                         ("rust", "too hard", "the borrow checker"))
        self.assertIn("already waiting", form_opinion("rust", "Too  hard"))
        self.assertEqual(len(self.state.to_dict()["waiting"]), 1)

    def test_her_change_of_mind_needs_a_reason_and_a_newer_source(self):
        old_source = self.newer("read before the opinion")
        form_opinion("rust", "worth learning")
        for reason, source in (("", self.newer()), ("a reason", ""), ("a reason", old_source)):
            with self.subTest(reason=reason, source=source):
                self.assertIn("wait", form_opinion("rust", f"no {source} {reason}", reason, rests_on=source))
        self.assertIn("Recorded", form_opinion("rust", "too hard", "tried it", rests_on=self.newer()))
        self.assertEqual(self.opinion()["opinion"], "too hard")
        self.assertEqual(self.state.to_dict()["history"]["rust"][0]["opinion"], "worth learning")

    def test_at_most_twenty_wait_and_ten_are_remembered(self):
        form_opinion("rust", "0")
        for number in range(1, 13):
            form_opinion("rust", str(number), "tried", rests_on=self.newer())
        self.assertEqual([row["opinion"] for row in self.state.to_dict()["history"]["rust"]],
                         [str(number) for number in range(2, 12)])
        for number in range(20):
            form_opinion("rust", f"other {number}")
        self.assertIn("Nothing was kept", form_opinion("rust", "one too many"))
        self.assertEqual(len(self.state.to_dict()["waiting"]), 20)

    def test_forgetting_reaches_waiting_and_past_opinions(self):
        form_opinion("rust", "the secret harbour is nice")
        form_opinion("rust", "plain", "tried", rests_on=self.newer())
        form_opinion("rust", "about the secret harbour again")
        form_opinion("tea", "good", "secret harbour taught me")
        erase_quotes("sarah", ["secret harbour"])
        self.assertNotIn("harbour", Path(self.state.storage_path).read_text())
        self.assertEqual(self.opinion()["opinion"], "plain")

    def test_local_only_marks_reach_waiting_and_past_opinions(self):
        with local_mark.scope(True, True):
            form_opinion("rust", "first")
            form_opinion("rust", "second", "tried", rests_on=self.newer())
            form_opinion("rust", "third")
        with local_mark.scope(False):
            self.assertIn("kept on this computer", self.state.summary())
        found = [row for row in local_records.listing("sarah") if row[0] == "opinions"]
        self.assertEqual(len(found), 3)
        for store, key, _ in found:
            self.assertTrue(local_records.clear("sarah", store, key), key)
        self.assertNotIn('"local_only": true', Path(self.state.storage_path).read_text())

    def test_two_processes_lose_nothing(self):
        code = ("import sys\nfrom modules.memory.identity_tools import form_opinion\n"
                "for n in range(8):\n    form_opinion(f'topic {n}', sys.argv[1])\n")
        running = [subprocess.Popen([sys.executable, "-c", code, name], cwd=REPO) for name in ("one", "two")]
        self.assertEqual([child.wait(60) for child in running], [0, 0])
        state = self.state.to_dict()
        for number in range(8):
            held = state["opinions"][f"topic {number}"]["opinion"]
            waits = [row["opinion"] for row in state["waiting"] if row["topic"] == f"topic {number}"]
            self.assertEqual(sorted([held, *waits]), ["one", "two"])


if __name__ == "__main__":
    unittest.main()
