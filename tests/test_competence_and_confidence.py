"""A drive to do well and a confidence from checked outcomes (#165)."""
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from modules.soul.experience import lessons, outcome_interpreter
from modules.soul.goals import get_goal_store, goal_selection, own_goals, roots
from modules.soul.mental_state import owner as mood_owner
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
        self.assertAlmostEqual(self.competence(), 0.58)  # two checks failed, one question answered


class MoodTests(Case):
    def test_mood_names_the_three_motives(self):
        said = "\n".join(mood_owner.view("sarah"))
        for motive, name in (("curiosity", "explore"), ("maintenance", "purpose"), ("competence", "competence")):
            self.assertIn(f"{motive} is her {name} drive", said)


class ChoiceTests(Case):
    def chosen_after(self, verdict):
        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"SARAH_STATE_DIR": root}):
            mind = MentalState()
            mind.drives.purpose, mind.drives.explore = 0.75, 0.0
            for number in range(3):
                outcome_interpreter.interpret_outcome(action(number, verdict), mind)
            goal = get_goal_store("sarah").get_goal(own_goals.consider("sarah", mind.drives, NOW, mind))
            picked = goal_selection.select_goal("sarah", drives=mind.drives)["selected"]
            return goal, picked, mind

    def test_the_same_state_with_other_events_leads_to_another_choice(self):
        good, waiting, _ = self.chosen_after("confirmed")
        bad, nothing, mind = self.chosen_after("contradicted")
        self.assertEqual((good["template"], bad["template"]), ("failed-services", "own-record"))
        self.assertIsNotNone(waiting)
        self.assertIsNone(nothing, "no model round for a question the program answered")
        self.assertEqual(bad["status"], "completed")
        self.assertIn("restart_service failed most: 3 of 3", bad["question"]["end"])
        self.assertAlmostEqual(mind.drives.competence, 0.78)

    def test_what_went_wrong_weighs_more_while_the_drive_is_high(self):
        def first(competence):
            with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"SARAH_STATE_DIR": root}):
                self.mind.drives.competence = competence
                store = get_goal_store("sarah")
                store.mark_blocked(store.create_goal("Ship the game"), "waiting")
                seen = {"deadline-near": {"game": {}}, "service-failed": {"web.service": {}}}
                gid = roots.tend("sarah", self.mind, observe=lambda _: seen, now=NOW)
                return get_goal_store("sarah").get_goal(gid)["cause"]["kind"]

        self.assertEqual((first(0.5), first(0.9)), ("deadline-near", "service-failed"))


if __name__ == "__main__":
    unittest.main()
