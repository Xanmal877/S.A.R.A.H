import os
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.goals import controls, step_edits, steps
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


class OperatorSteps(Base):
    def setUp(self):
        super().setUp()
        self.goal = self.store.create_goal("tidy the backups", status="active")

    def edit(self, action, **given):
        return step_edits.apply("sarah", action, self.goal, **given)

    def rows(self):
        return self.store.get_goal(self.goal)["steps"]

    def test_add_move_tick_remove_and_listing(self):
        self.edit("add", text="find them")
        self.edit("add", text="sort them", after=[1])
        self.edit("move", number=2, position=1)
        self.assertEqual([s["id"] for s in self.rows()], [2, 1])
        self.edit("tick", number=1)
        self.assertIn("1 of 2 steps done", "\n".join(controls.listing("sarah")))
        self.edit("remove", number=1)
        self.assertEqual(self.rows()[0]["after"], [])
        with self.assertRaises(ValueError):
            self.edit("tick", number=9)

    def test_her_steps_for_his_goal_wait_for_him(self):
        answer = 'Looked.\nSTEPS: [{"text": "count"}, {"text": "report", "after": [1]}]'
        step_edits.take_proposal("sarah", self.goal, answer, True)
        self.assertIsNone(steps.workable(self.rows()))
        self.edit("accept")
        self.assertEqual(steps.workable(self.rows())["id"], 1)

    def test_her_own_goal_takes_them_at_once_and_refuses_writes(self):
        mine = self.store.create_goal("look around", status="active", origin="self")
        step_edits.take_proposal("sarah", mine, 'STEPS: [{"text": "x", "check": '
                                 '{"tool": "run_command", "value": "a"}}]', True)
        self.assertNotIn("steps", self.store.get_goal(mine))
        step_edits.take_proposal("sarah", mine, 'STEPS: [{"text": "look"}]', True)
        self.assertEqual(steps.workable(self.store.get_goal(mine)["steps"])["id"], 1)

    def test_cloud_model_cannot_probe_local_data(self):
        answer = ('STEPS: [{"text": "x", "check": {"tool": "search_files", '
                  '"args": {"query": "q"}, "value": "secret"}}]')
        step_edits.take_proposal("sarah", self.goal, answer, False)
        self.assertNotIn("steps", self.store.get_goal(self.goal))


if __name__ == "__main__":
    unittest.main()
