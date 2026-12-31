"""The sixth independent look: AUTO-05, AUTO-06, SOUL-09, SOUL-10 and SOUL-13 (#167)."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.soul import persistence
from modules.soul.experience import lessons, outcome_interpreter
from modules.soul.mental_state import owner as mood_owner
from modules.soul.mental_state.mental_state import MentalState


def action(number, verdict="contradicted", tool="restart_service"):
    return {"id": f"p{number}", "tool": tool, "args": {"service": "web"}, "status": "executed",
            "verification": verdict, "outcome_recorded_at": "2027-01-04T09:00:00", "character_id": "sarah"}


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))


class DamagedFiles(Case):
    def test_a_lessons_file_with_a_broken_waiting_list_still_counts(self):
        lessons.read("sarah")
        for number, broken in enumerate((None, 5)):
            path = lessons.path_of("sarah")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"version": 1, "subjects": [], "due": broken}))
            self.assertEqual(lessons.confidence("sarah"), 0.5)
            self.assertEqual(lessons.take_due("sarah"), [])
            lessons.record(action(number), "sarah")
            self.assertLess(lessons.confidence("sarah"), 0.5)

    def test_mood_set_works_on_a_file_with_broken_revision_numbers(self):
        path = persistence._state_path("sarah")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as stream:
            json.dump({**MentalState().to_dict(), "revisions": [2]}, stream)
        done, said = mood_owner.set_value("sarah", "morale", 0.9, "cheer up")
        self.assertTrue(done, said)


class Confidence(Case):
    def test_forgetting_lessons_takes_them_out_of_the_confidence(self):
        for number in range(5):
            outcome_interpreter.interpret_outcome(action(number))
        outcome_interpreter.interpret_outcome(action(9, "confirmed", "stop_service"))
        lessons.forget("sarah", "restart_service")
        self.assertGreater(lessons.confidence("sarah"), 0.5)
        lessons.forget("sarah", "stop_service")
        self.assertEqual(lessons.confidence("sarah"), 0.5)

    def test_an_older_file_has_the_confidence_its_results_say(self):
        outcome_interpreter.interpret_outcome(action(1))
        outcome_interpreter.interpret_outcome(action(2))
        path = lessons.path_of("sarah")
        data = json.loads(path.read_text())
        del data["sure"]
        path.write_text(json.dumps(data))
        self.assertLess(lessons.confidence("sarah"), 0.4)
        outcome_interpreter.interpret_outcome(action(3))
        self.assertAlmostEqual(lessons.confidence("sarah"), 2 / 7, places=3)


if __name__ == "__main__":
    unittest.main()
