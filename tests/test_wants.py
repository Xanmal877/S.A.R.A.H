"""One weighing of everything she could do (#184)."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.goals import commitment, wants, word
from modules.soul.goals.goals import get_goal_store, _clear_goal_store_cache

NOW = datetime.now()


class RowTests(unittest.TestCase):
    def test_swapping_whose_two_equal_goals_are_changes_nothing(self):
        goal = {"goal_id": "a", "title": "Read the log", "status": "active", "priority": 3}
        for origin in ("self", "user"):
            with self.subTest(first=origin):
                other = "user" if origin == "self" else "self"
                rows = [wants.goal({**goal, "origin": o}, fit=0.5) for o in (origin, other)]
                self.assertEqual(rows[0]["pull"], rows[1]["pull"])
                self.assertEqual(rows[0]["parts"], rows[1]["parts"])

    def test_below_the_threshold_nothing_happens(self):
        self.assertIsNone(wants.best([wants.row("free", "free", "x", {"low": 0.1})]))

    def test_a_pull_stays_between_nothing_and_one(self):
        self.assertEqual(wants.row("due", "d", "x", {"a": 2.0})["pull"], 1.0)
        self.assertEqual(wants.row("due", "d", "x", {"a": -2.0})["pull"], 0.0)


class Case(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(folder), "SARAH_STATE_DIR": str(folder / ".sarah")}))
        _clear_goal_store_cache()
        self.store = get_goal_store("sarah")
        self.mind = word.mind_of("sarah")

    def choose(self, now=NOW):
        return (commitment.choose_goal("sarah", mind=self.mind, drives=self.mind.drives, now=now)
                .get("selected") or {}).get("goal_id")

    def add(self, title, **kwargs):
        return self.store.create_goal(title, status="active", **kwargs)


class WeighingTests(Case):
    def test_a_promise_nobody_touched_for_two_days_wins_a_round(self):
        promise = self.add("Sort the receipts", priority=1)
        hers = self.add("Study the moon", priority=4, origin="self")
        self.assertEqual(self.choose(), hers)
        with commitment.edit_state("sarah") as state:
            state["done"] = {hers: (NOW + timedelta(days=2)).isoformat()}
        self.assertEqual(self.choose(NOW + timedelta(days=2)), promise)

    def test_a_promise_is_kept_while_she_is_annoyed(self):
        promise = self.add("Sort the receipts")
        self.assertEqual(self.choose(), promise)
        self.mind.feelings = [{"feeling": "annoyed", "v": 1.0, "at": NOW.timestamp(), "times": 1}]
        self.assertEqual(self.choose(), promise)

    def test_her_soul_decides_between_a_promise_and_a_question(self):
        promise = self.add("Sort the receipts")
        question = self.add("Study the moon", origin="self")
        self.store.set_fields(question, question={"unknown": "why", "rounds": 3, "requests": 9})
        self.assertEqual(self.choose(), question)
        self.mind.enneagram.values = {**self.mind.enneagram.values, "loyalist": 1.0, "reformer": 1.0,
                                      "helper": 1.0, "investigator": 0.0, "enthusiast": 0.0}
        self.mind.mbti.nature, self.mind.mbti.mind, self.mind.mbti.identity = 95, 10, 20
        self.assertEqual(self.choose(NOW + timedelta(hours=1)), promise)

    def test_what_she_just_looked_at_does_not_call_again_at_once(self):
        gid = self.add("Sort the receipts")
        with commitment.edit_state("sarah") as state:
            state["done"] = {gid: NOW.isoformat()}

        def pull(hours):
            at = NOW + timedelta(hours=hours)
            found = commitment.choose_goal("sarah", mind=self.mind, drives=self.mind.drives, now=at)
            return found["candidates"][0]["pull"]
        self.assertLess(pull(0.1), wants.RULES["threshold"])
        self.assertGreater(pull(16), wants.RULES["threshold"])

    def test_the_day_has_one_pot_of_requests(self):
        gid = self.add("Sort the receipts")
        self.assertEqual(self.choose(), gid)
        commitment.spend("sarah", wants.RULES["pot"])
        self.assertTrue(commitment.pot_empty("sarah"))
        self.assertFalse(commitment.pot_empty("sarah", NOW + timedelta(days=1)))
        self.assertEqual([self.choose() for _ in range(8)], [None] * 8)
        self.assertEqual(commitment.read_state("sarah")["rounds"], 1, "a round that cannot run was counted")

    def test_after_everything_rested_the_one_that_waited_gets_its_round(self):
        first, second = self.add("Sort the receipts", priority=5), self.add("Plan the shed", priority=4)
        seen = [self.choose(NOW + timedelta(minutes=n)) for n in range(40)]
        self.assertEqual(set(seen), {first, second})
        woke = self.choose(NOW + timedelta(hours=7))
        self.assertNotIn(woke, commitment.read_state("sarah")["resting"])

    def test_a_pull_opens_no_gate(self):
        """A stopped or paused goal gets no round however hard it pulls."""
        gid = self.add("Sort the receipts", priority=5, deadline=NOW.isoformat())
        self.store.set_fields(gid, paused=True)
        self.assertIsNone(self.choose())


if __name__ == "__main__":
    unittest.main()
