import os
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.goals import steps
from modules.soul.goals.goals import get_goal_store, _clear_goal_store_cache


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": home.name, "HOME": home.name})
        env.start()
        self.addCleanup(env.stop)
        _clear_goal_store_cache()
        self.addCleanup(_clear_goal_store_cache)
        self.store = get_goal_store("sarah")


class StepData(Base):
    def test_circle_unknown_and_too_many_are_refused(self):
        with self.assertRaisesRegex(ValueError, "circle"):
            steps.validate([steps.new_step(1, "a", [2]), steps.new_step(2, "b", [1])])
        with self.assertRaisesRegex(ValueError, "no step 9"):
            steps.validate([steps.new_step(1, "a", [9])])
        with self.assertRaisesRegex(ValueError, "at most 12"):
            steps.validate([steps.new_step(n, "a") for n in range(1, 14)])

    def test_a_check_may_only_read(self):
        with self.assertRaisesRegex(ValueError, "read-only"):
            steps.new_step(1, "a", check={"tool": "run_command", "value": "x"})

    def test_first_workable_step_waits_for_nothing(self):
        rows = [steps.new_step(1, "a", [2]), steps.new_step(2, "b")]
        self.assertEqual(steps.workable(rows)["id"], 2)
        rows[1]["state"] = "skipped"
        self.assertEqual(steps.workable(rows)["id"], 1)

    def test_judge_reads_the_structured_result(self):
        check = steps.new_step(1, "a", check={"tool": "get_system_info", "path": "memory.percent",
                                              "want": "below", "value": 90})["check"]
        self.assertTrue(steps.judge(check, {"memory": {"percent": 40}})[0])
        self.assertFalse(steps.judge(check, {"memory": {"percent": 95}})[0])
        self.assertFalse(steps.judge(check, {})[0])
        lacks = dict(check, path="", want="lacks", value="nginx")
        self.assertFalse(steps.judge(lacks, "Error (code 1): no")[0])

    def test_old_goal_loads_without_steps(self):
        goal_id = self.store.create_goal("old one")
        self.assertNotIn("steps", self.store.get_goal(goal_id))


if __name__ == "__main__":
    unittest.main()
