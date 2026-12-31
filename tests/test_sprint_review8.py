"""The second independent look at AUTO-05 (#169)."""
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from modules.soul.goals import get_goal_store, own_goals, roots
from modules.soul.mental_state.mental_state import MentalState

NOW = datetime(2027, 1, 4, 9, 0)
SEEN = {"service-failed": {"web.service": {}}}


class Answered(list):
    """What a round hands over when one tool answered."""

    def __init__(self, tool, args, result):
        super().__init__([tool])
        self.calls, self.results, self.requests = [(tool, args)], [result], 1


class CountedOnce(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": root}))
        self.mind = MentalState()

    def seen(self):
        gid = roots.tend("sarah", self.mind, observe=lambda _: SEEN, now=NOW)
        return get_goal_store("sarah").get_goal(gid)

    def status(self, goal, said):
        done = Answered("service_status", {"service": "web.service"}, f"Active: {said}")
        own_goals.settle("sarah", goal, done, 1, self.mind, NOW)

    def listed(self, *units):
        """Her routine question about failed services, answered with these."""
        template = next(t for t in own_goals.TEMPLATES if t["id"] == "failed-services")
        cause = {"kind": "drive", "subject": "purpose"}
        store = get_goal_store("sarah")
        gid = store.create_chosen(lambda _: own_goals.new_fields(template, NOW, cause))
        rows = "\n".join(f"{unit} loaded failed failed" for unit in units)
        own_goals.settle("sarah", store.get_goal(gid), Answered("list_failed_services", {}, rows), 1,
                         self.mind, NOW)

    def test_finding_it_still_failed_is_not_a_second_piece_of_news(self):
        self.status(self.seen(), "failed (Result: exit-code)")
        self.assertAlmostEqual(self.mind.drives.wonder, 0.65)

    def test_finding_it_running_again_is_news(self):
        self.status(self.seen(), "active (running)")
        self.assertAlmostEqual(self.mind.drives.wonder, 0.8)

    def test_the_list_naming_only_what_she_saw_fail_counts_nothing_again(self):
        store = get_goal_store("sarah")
        store.abandon_goal(self.seen()["goal_id"], "later", audit_actor=own_goals.SELF)
        before = self.mind.drives.wonder, self.mind.drives.purpose
        self.listed("web.service")
        self.assertEqual((self.mind.drives.wonder, self.mind.drives.purpose), before)

    def test_the_list_naming_one_she_had_not_seen_counts(self):
        store = get_goal_store("sarah")
        store.abandon_goal(self.seen()["goal_id"], "later", audit_actor=own_goals.SELF)
        before = self.mind.drives.wonder
        self.listed("web.service", "db.service")
        self.assertAlmostEqual(self.mind.drives.wonder, before + 0.15)


if __name__ == "__main__":
    unittest.main()
