"""#142: parent and child goals."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import sarah_ctl
from modules import digest
from modules.memory.forget_quotes import quoting
from modules.panel import views
from modules.snapshot import actions, install
from modules.soul.goals import controls, goal_selection, own_goals, step_rounds
from modules.soul.goals.goals import active_goals_summary, get_goal_store


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": self.root, "SARAH_STATE_DIR": self.root}))
        self.store = get_goal_store("sarah")

    def make(self, title, **extra):
        return self.store.create_goal(title, **extra)

    def ctl(self, *arguments):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "goals", *arguments]), redirect_stdout(out), redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue().strip()

    def family(self, count=2, **extra):
        parent = self.make("Move house", **extra)
        children = [self.make(f"Part {n}") for n in range(count)]
        for child in children:
            controls.apply("sarah", "under", child, parent=parent)
        return parent, children

    def goal(self, goal_id):
        return self.store.get_goal(goal_id)

    def selectable(self):
        return {row["goal_id"] for row in goal_selection.select_goal("sarah")["candidates"]}


class Linking(Case):
    def test_under_and_out_from_the_command_line(self):
        parent, child = self.make("Move house"), self.make("Book a van")
        self.assertEqual(self.ctl("under", child, parent), (0, f"Put {child} under {parent}."))
        self.assertEqual(self.goal(child)["parent"], parent)
        self.assertIn("0 of 1 goals done", self.ctl("list")[1])
        self.assertEqual(self.ctl("out", child), (0, f"Took {child} out of {parent}."))
        self.assertNotIn("parent", self.goal(child))
        self.assertNotIn("parts", self.goal(parent))
        self.assertEqual(self.ctl("out", child)[0], 1)

    def test_a_wrong_one_is_refused_with_a_plain_line(self):
        parent, (child, other) = self.family()
        spare, theirs = self.make("Spare"), self.make("Theirs", person_id="discord:9")
        ended = self.make("Old")
        self.store.abandon_goal(ended, "no")
        for arguments, said in (
                ((parent, parent), "cannot be under itself"), ((theirs, parent), "different people"),
                ((child, spare), "already under"), ((child, parent), "already under"),
                ((parent, child), "circle"), ((spare, child), "two levels"),
                ((parent, spare), "two levels"), ((ended, parent), "No open goal"),
                ((spare, "goal-nothing"), "No open goal")):
            with self.subTest(said=said, arguments=arguments):
                code, out = self.ctl("under", *arguments)
                self.assertEqual((code, len(out.splitlines())), (1, 1), out)
                self.assertIn(said, out)
        self.assertNotIn("parent", self.goal(spare))

    def test_twenty_children_at_most(self):
        parent, _ = self.family(20)
        code, out = self.ctl("under", self.make("One more"), parent)
        self.assertEqual(code, 1)
        self.assertIn("already has 20", out)

    def test_old_goals_load_unchanged(self):
        old = self.make("Water the plants")
        with open(self.store.storage_path, encoding="utf-8") as stream:
            before = stream.read()
        self.assertEqual(self.goal(old), json.loads(before)["goals"][old])
        controls.listing("sarah")
        with open(self.store.storage_path, encoding="utf-8") as stream:
            self.assertEqual(stream.read(), before)


class Working(Case):
    def test_a_parent_is_worked_on_through_its_children(self):
        parent, (first, second) = self.family()
        self.assertEqual(self.selectable(), {first, second})
        self.store.complete_goal(first)
        self.assertIn("1 of 2 goals done", active_goals_summary("sarah"))
        self.assertIsNone(self.store.complete_goal(parent))
        with self.assertRaisesRegex(ValueError, "through the goals under it"):
            controls.apply("sarah", "focus", parent)

    def test_his_waits_for_him_when_everything_under_it_ended(self):
        parent, (first, second) = self.family()
        self.store.complete_goal(first)
        self.store.abandon_goal(second, "no")
        self.assertEqual(self.goal(parent)["status"], "proposed")
        self.assertEqual(self.selectable(), set())
        self.assertIn("  1 of 2 goals done; all under it ended, waits for you", controls.listing("sarah"))
        self.assertIn("waits for him", active_goals_summary("sarah"))
        self.assertIn("waits for you", digest.build("sarah", lambda character: []))
        self.assertIsNotNone(self.store.complete_goal(parent, "he said so"))

    def test_hers_closes_by_itself(self):
        for finish, status in (("complete_goal", "completed"), ("abandon_goal", "abandoned")):
            with self.subTest(status):
                parent, (child,) = self.family(1, origin=own_goals.SELF)
                getattr(self.store, finish)(child, "because")
                self.assertEqual(self.goal(parent)["status"], status)

    def test_hers_closes_when_the_last_open_one_is_taken_out_or_it_is_resumed(self):
        parent, (first, second) = self.family(origin=own_goals.SELF)
        self.store.complete_goal(first)
        controls.apply("sarah", "out", second)
        self.assertEqual(self.goal(parent)["status"], "completed")
        parent, (child,) = self.family(1, origin=own_goals.SELF)
        controls.apply("sarah", "pause", parent)
        self.store.complete_goal(child)
        self.assertEqual(self.goal(parent)["status"], "proposed")
        controls.apply("sarah", "resume", parent)
        self.assertEqual(self.goal(parent)["status"], "completed")

    def test_her_parent_with_children_does_not_expire(self):
        parent, _ = self.family(origin=own_goals.SELF)
        from datetime import datetime, timedelta
        own_goals.expire("sarah", datetime.now() + timedelta(days=3))
        self.assertEqual(self.goal(parent)["status"], "proposed")


class Pausing(Case):
    def test_pausing_a_parent_pauses_its_children_in_effect_only(self):
        parent, (child, other) = self.family()
        self.store.edit_steps(child, lambda g: g.update(steps=[{
            "id": 1, "text": "ring", "state": "open", "after": [], "check": "owner", "failures": 0,
            "reason": ""}]), audit_actor="operator")
        controls.apply("sarah", "pause", parent)
        self.assertTrue(self.goal(child)["paused"])
        self.assertEqual(self.selectable(), set())
        self.assertIsNone(step_rounds.begin("sarah", child))
        self.assertIn(f"PAUSED with {parent}", "\n".join(controls.listing("sarah")))
        self.assertIn(f"while {parent} is paused", controls.apply("sarah", "resume", child))
        with open(self.store.storage_path, encoding="utf-8") as stream:
            self.assertFalse(json.load(stream)["goals"][child].get("paused"))
        controls.apply("sarah", "resume", parent)
        self.assertFalse(self.goal(child).get("paused"))


class Dropping(Case):
    def test_children_go_free_or_with_it(self):
        parent, (first, second) = self.family()
        code, out = self.ctl("drop", parent, "--reason", "not now")
        self.assertEqual(code, 0, out)
        self.assertIn("2 goal(s) under it go on by themselves", out)
        for child in (first, second):
            self.assertEqual((self.goal(child)["status"], self.goal(child).get("parent")), ("proposed", None))
        parent, children = self.family(origin=own_goals.SELF)
        out = self.ctl("drop", parent, "--reason", "not now", "--with-children")[1]
        self.assertIn("Dropped the 2 goal(s) under it too.", out)
        self.assertEqual({self.goal(g)["status"] for g in [parent, *children]}, {"abandoned"})

    def test_a_parent_the_model_gives_up_lets_them_go_too(self):
        parent, (child, _) = self.family()
        self.store.abandon_goal(parent, "no", audit_actor="sarah (model)")
        self.assertNotIn("parent", self.goal(child))


class Kept(Case):
    def test_snapshot_and_forgetting_reach_a_family(self):
        parent, (child, _) = self.family()
        self.store.update_goal(child, next_action="call Ada about the piano")
        self.store.set_fields(child, checkpoint={"rounds": 1, "inference": "call Ada about the piano"})
        self.assertGreater(self.store.erase_checkpoints(quoting(["call Ada about the piano"])), 0)
        self.assertEqual(self.goal(child)["parent"], parent)
        path = os.path.join(self.root, "carried.snapshot")
        manifest = actions.export(path, sarah_ctl.growth_store())
        self.assertEqual([row["name"] for row in manifest["left_out"] if "old field" in row["why"]], [])
        with patch.dict(os.environ, {"SARAH_STATE_DIR": os.path.join(self.root, "target")}):
            install.install(path, sarah_ctl.growth_store())
            self.assertEqual(get_goal_store("sarah").get_goal(child)["parent"], parent)

    def test_the_panel_offers_focus_for_his_goals_and_not_for_a_parent_or_another_person(self):
        parent, (child, _) = self.family()
        his = self.make("Check the clock", person_id="local:operator")
        other = self.make("Water the ferns", person_id="discord:7")
        offered = {number: "Focus" in [a["label"] for a in views._goal_actions(self.goal(number), "")]
                   for number in (parent, child, his, other)}
        self.assertEqual(offered, {parent: False, child: True, his: True, other: False})


if __name__ == "__main__":
    unittest.main()
