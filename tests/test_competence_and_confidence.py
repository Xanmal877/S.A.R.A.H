"""A drive to do well and a confidence from checked outcomes (#165)."""
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from modules.soul.experience import lessons, outcome_interpreter
from modules.soul.goals import roots
from modules.soul.mental_state.mental_state import MentalState

NOW = datetime(2027, 1, 4, 9, 0)


def action(number, verdict="confirmed", status="executed"):
    return {"id": f"p{number}", "tool": "restart_service", "args": {"service": "web"}, "status": status,
            "verification": verdict, "outcome_recorded_at": NOW.isoformat(), "character_id": "sarah"}


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.mind = MentalState()

    def run_action(self, *args, mind=True, **kwargs):
        outcome_interpreter.interpret_outcome(action(*args, **kwargs), self.mind if mind else None)

    def competence(self):
        return self.mind.drives.competence


class DriveTests(Case):
    def test_only_checked_or_failed_actions_move_it(self):
        self.run_action(1, "confirmed")
        self.assertAlmostEqual(self.competence(), 0.45)
        self.assertIn("confirmed", self.mind.moved["competence"]["why"])
        self.run_action(2, "contradicted")
        self.run_action(3, None, "failed")
        self.assertAlmostEqual(self.competence(), 0.65)
        self.run_action(4, None)
        self.assertAlmostEqual(self.competence(), 0.65)

    def test_it_rises_slowly_and_is_kept_and_old_files_load(self):
        self.mind.tick(100)
        self.assertAlmostEqual(self.competence(), 0.51)
        later = MentalState()
        later.startup(False, self.mind.to_dict())
        self.assertAlmostEqual(later.drives.competence, 0.51)
        old = MentalState()
        old.startup(False, {"drives": {"purpose": 0.3}})
        self.assertEqual(old.drives.competence, 0.5)

    def test_an_action_run_by_command_waits_for_the_daemon_once(self):
        self.run_action(1, "contradicted", mind=False)
        self.assertEqual(lessons.take_due("sarah"), ["contradicted"])
        self.run_action(2, "contradicted", mind=False)
        for _ in range(2):
            roots.tend("sarah", self.mind, now=NOW)
        self.assertAlmostEqual(self.competence(), 0.6)


if __name__ == "__main__":
    unittest.main()
