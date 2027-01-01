"""Her answer to a goal of his (#184)."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.goals import commitment, controls, word
from modules.soul.goals.goals import get_goal_store, _clear_goal_store_cache
from modules.soul.identity_state.identity_state import get_identity_state, _clear_identity_state_cache

NOW = datetime.now()


class Case(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(folder), "SARAH_STATE_DIR": str(folder / ".sarah")}))
        _clear_goal_store_cache()
        _clear_identity_state_cache()
        self.store = get_goal_store("sarah")
        self.mind = word.mind_of("sarah")
        self.feel(0.0, 0.0)

    def feel(self, effort, stress):
        self.mind.drives.effort, self.mind.drives.stress = effort, stress

    def give(self, title="Sort the receipts"):
        return self.store.create_goal(title, source="user", status="active", person_id="local:operator")

    def choose(self, hours=0):
        decision = commitment.choose_goal("sarah", mind=self.mind, drives=self.mind.drives,
                                          now=NOW + timedelta(hours=hours))
        return (decision.get("selected") or {}).get("goal_id")

    def said(self, gid):
        return self.store.get_goal(gid)["word"]["said"]

    def listed(self):
        return "\n".join(controls.listing("sarah"))


class AnswerTests(Case):
    def test_worn_out_or_angry_she_says_later_and_takes_it_up_when_rested(self):
        for effort, stress in ((1.0, 0.0), (0.0, 1.0)):
            with self.subTest(effort=effort, stress=stress):
                self.feel(effort, stress)
                gid = self.give(f"Job {effort}")
                self.assertIsNone(self.choose())
                self.assertEqual(self.said(gid), "later")
                self.assertIn("her answer: not now", self.listed())
                self.feel(0.0, 0.0)
                self.assertEqual(self.choose(1), gid)
                self.assertEqual(self.said(gid), "yes")
                self.store.complete_goal(gid)

    def test_a_disliked_subject_is_refused_with_the_reason_and_shown(self):
        get_identity_state("sarah").add_dislike("spreadsheets")
        gid = self.give("Tidy the spreadsheets")
        self.assertIsNone(self.choose())
        self.assertEqual(self.said(gid), "no")
        self.assertIn("her answer: no: she cannot stand spreadsheets", self.listed())
        self.assertIsNone(self.choose(24))
        self.assertEqual(self.said(gid), "no")

    def test_focus_is_his_order_and_counts_as_yes(self):
        get_identity_state("sarah").add_dislike("spreadsheets")
        gid = self.give("Tidy the spreadsheets")
        self.choose()
        controls.apply("sarah", "focus", gid)
        self.assertEqual(self.choose(1), gid)

    def test_a_promise_outlasts_her_mood(self):
        gid = self.give()
        self.assertEqual(self.choose(), gid)
        self.feel(0.9, 0.9)
        self.assertEqual(self.choose(1), gid)
        self.assertEqual(self.said(gid), "yes")

    def test_she_promises_only_so_much(self):
        goals = [self.give(f"Job number {n}") for n in range(8)]
        self.choose()
        self.assertEqual([self.said(g) for g in goals].count("yes"), word.RULES["promises"]["most"])


if __name__ == "__main__":
    unittest.main()
