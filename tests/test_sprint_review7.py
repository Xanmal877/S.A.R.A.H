"""The independent look at AUTO-05 (#168)."""
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from modules.soul.goals import get_goal_store, own_goals, roots
from modules.soul.mental_state.mental_state import MentalState

NOW = datetime(2027, 1, 4, 9, 0)


class Answered(list):
    """What a round hands over when one tool answered."""

    def __init__(self, tool, args, result):
        super().__init__([tool])
        self.calls, self.results, self.requests = [(tool, args)], [result], 1


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.mind = MentalState()
        self.mind.drives.purpose = 0.5

    def purpose(self):
        return self.mind.drives.purpose


class Trouble(Case):
    def look(self, seen):
        gid = roots.tend("sarah", self.mind, observe=lambda _: seen, now=NOW)
        return gid and get_goal_store("sarah").get_goal(gid)

    def test_one_failed_service_counts_once_when_the_check_agrees(self):
        goal = self.look({"service-failed": {"web.service": {}}})
        done = Answered("service_status", {"service": "web.service"}, "Active: failed (Result: exit-code)")
        own_goals.settle("sarah", goal, done, 1, self.mind, NOW)
        self.assertAlmostEqual(self.purpose(), 0.6)

    def test_it_counts_while_his_own_goal_leaves_no_room_for_a_question(self):
        get_goal_store("sarah").create_goal("Ship the game")
        seen = {"service-failed": {"web.service": {}}}
        for _ in range(3):
            self.assertIsNone(self.look(seen))
        self.assertAlmostEqual(self.purpose(), 0.6)

    def test_each_thing_that_broke_counts_and_again_after_it_was_back(self):
        broken = {"service-failed": {"a.service": {}, "b.service": {}, "c.service": {}}}
        self.look(broken)
        self.assertAlmostEqual(self.purpose(), 0.8)
        self.mind.drives.purpose = 0.5
        with patch.object(roots.events, "running", return_value=True):
            self.look({"service-failed": {}})
        self.look({"service-failed": {"a.service": {}}})
        self.assertAlmostEqual(self.purpose(), 0.6)

    def test_a_healthy_machine_does_not_put_a_failed_backup_in_order(self):
        goal = self.look({"backup-failed": {"the automatic backup": {}}})
        fine = "{'memory': {'percent': 40}, 'disks': {'/': {'percent': 40}}}"
        own_goals.settle("sarah", goal, Answered("get_system_info", {}, fine), 1, self.mind, NOW)
        self.assertEqual(get_goal_store("sarah").get_goal(goal["goal_id"])["status"], "completed")
        self.assertAlmostEqual(self.purpose(), 0.6)


class DamagedDrive(Case):
    def loaded(self, value):
        mind = MentalState()
        mind.startup(False, {"drives": {"competence": value, "purpose": value}})
        return mind.drives.competence, mind.drives.purpose

    def test_a_saved_drive_outside_its_range_is_held_to_it(self):
        self.assertEqual(self.loaded(7.5), (1.0, 1.0))
        self.assertEqual(self.loaded(-3), (0.0, 0.0))
        self.assertEqual(self.loaded(1e300), (1.0, 1.0))

    def test_a_number_too_large_for_the_machine_does_not_stop_her_starting(self):
        self.assertEqual(self.loaded(10 ** 400), (0.5, 0.5))


if __name__ == "__main__":
    unittest.main()
