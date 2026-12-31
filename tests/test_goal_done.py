"""#150: he can mark a goal done, and is told when only that is left."""
import contextlib
from datetime import datetime
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import sarah_ctl
from modules import briefing, digest
from modules.context import character_scope
from modules.memory import forget_left, remember
from modules.memory.semantic_memory import get_semantic_store
from modules.panel import views
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import controls, get_goal_store, step_edits
from modules.soul.goals.commitment import read_state

ME = "local:operator"


class Done(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        self.store = get_goal_store("sarah")

    def ctl(self, *words):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl.py", *words]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            try:
                code = sarah_ctl.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue() + err.getvalue()

    def goal(self, title="Check the clock", person=ME, **more):
        return self.store.create_goal(title, status="active", person_id=person, **more)

    def with_step(self, **more):
        gid = self.goal(**more)
        step_edits.apply("sarah", "add", gid, text="look at it")
        return gid

    def told(self):
        day = datetime.now()
        return ("\n".join(controls.listing("sarah")), "\n".join(digest._blocked("sarah", None)[1]),
                "\n".join(briefing._finished_goals("sarah", day)))

    def test_he_marks_it_done(self):
        gid = self.goal()
        controls.apply("sarah", "focus", gid)
        code, said = self.ctl("goals", "done", gid)
        goal = self.store.get_goal(gid)
        self.assertEqual((code, goal["status"], read_state("sarah")["focus"]), (0, "completed", ""), said)
        self.assertEqual(self.ctl("goals", "done", gid)[0], 1)

    def test_actions_waiting_for_it_are_rejected(self):
        gid = self.goal()
        proposals = get_action_proposal_store("sarah")
        with character_scope("sarah", ME):
            proposals.propose("run_command", {"command": "true"}, goal_id=gid)
        self.assertIn("1 waiting action(s)", controls.apply("sarah", "done", gid))
        self.assertEqual(proposals.list_pending(limit=None), [])

    def test_a_goal_with_open_goals_under_it_is_not_done(self):
        parent, child = self.goal("Move house"), self.goal("Book a van")
        controls.apply("sarah", "under", child, parent=parent)
        self.assertEqual(self.ctl("goals", "done", parent)[0], 1)
        self.assertEqual(self.store.get_goal(parent)["status"], "active")

    def test_he_is_told_once_every_step_is_finished_and_not_before(self):
        gid = self.with_step()
        for text in self.told():
            self.assertNotIn("goals done", text)
        step_edits.apply("sarah", "tick", gid, number=1)
        for text in self.told():
            self.assertIn(f"goals done {gid}", text)
        controls.apply("sarah", "done", gid)
        for text in self.told():
            self.assertNotIn(gid, text)

    def test_nobody_elses_goal_reaches_his_briefing_or_digest(self):
        gid = self.with_step(person="discord:7", title="Buy the secret present")
        step_edits.apply("sarah", "tick", gid, number=1)
        for text in self.told()[1:]:
            self.assertEqual(text, "")

    def test_the_panel_offers_it(self):
        labels = [action["label"] for action in views._goal_actions(self.store.get_goal(self.goal()), "")]
        self.assertIn("Done", labels)

    def test_the_command_shown_with_a_new_goal_works_as_it_is(self):
        gid = self.goal()
        [line] = remember.lines("sarah", [gid])
        code, said = self.ctl(*line[line.rindex("(") + 1:-1].split())
        self.assertEqual((code, self.store.get_goal(gid)["status"]), (0, "abandoned"), said)

    def test_the_panel_reads_his_work_once_for_all_facts(self):
        facts = get_semantic_store("sarah")
        for n in range(6):
            facts.add_fact(f"thing {n}", f"My number {n} thing is a lantern.", person_id=ME,
                           source_kind="user_stated", source_note=remember.MARK)
        self.goal("Polish it. My number 3 thing is a lantern.")
        with patch.object(forget_left, "his_work", wraps=forget_left.his_work) as read:
            items = views._memory(sarah_ctl, "sarah")["items"]
        self.assertEqual(read.call_count, 1)
        self.assertEqual(json.dumps(items).count('"Forget everywhere"'), 1)


if __name__ == "__main__":
    unittest.main()
