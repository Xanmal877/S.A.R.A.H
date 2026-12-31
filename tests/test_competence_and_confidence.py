"""A drive to do well and a confidence from checked outcomes (#165)."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from modules.soul.experience import lessons, outcome_interpreter
from modules.soul.action_proposals import action_proposals as risk
from modules.soul.goals import get_goal_store, goal_selection, own_goals, roots
from modules.tools import tool_orchestrator
from modules.tools.init_tools import register_all_tools

try:
    from modules.soul.experience import sureness
except ImportError:  # the old code: each test below then fails on its own
    sureness = None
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
        self.mind.tick(10_000)
        self.assertAlmostEqual(self.competence(), 0.51)
        later = MentalState()
        later.startup(False, self.mind.to_dict())
        self.assertAlmostEqual(later.drives.competence, 0.51)
        old = MentalState()
        old.startup(False, {"drives": {"purpose": 0.3}})
        self.assertEqual(old.drives.competence, 0.5)

    def test_after_two_days_it_still_tells_what_happened_and_not_how_long_ago(self):
        def two_days_after(verdict):
            self.mind = MentalState()
            for number in range(3):
                self.run_action(number, verdict)
            for _ in range(2 * 24 * 60):
                self.mind.tick(60)
            return self.competence()

        good, bad = two_days_after("confirmed"), two_days_after("contradicted")
        self.assertLess(good, 0.6)
        self.assertGreater(bad, 0.9)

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


class ConfidenceTests(Case):
    def summary(self):
        self.mind.mbti.mind = 70
        return self.mind.get_summary()

    def test_it_follows_checked_outcomes_and_drifts_back(self):
        self.assertIn("(confidence 0.50,", self.summary())
        for number in range(4):
            self.run_action(number, "contradicted")
        low = lessons.confidence("sarah")
        self.assertAlmostEqual(low, 0.25, places=3)
        self.run_action(1, "contradicted")
        self.run_action(9, None)
        self.assertAlmostEqual(lessons.confidence("sarah"), low, places=3)
        for number in range(10, 13):
            self.run_action(number, "confirmed")
        self.assertGreater(lessons.confidence("sarah"), 0.4)
        self.assertIn("3 of the last 4 checked actions worked", "\n".join(mood_owner.view("sarah")))
        self.assertIn(f"(confidence {lessons.confidence('sarah'):.2f},", self.summary())
        self.assertEqual(self.mind.mbti.confidence, 1.0)

    def test_recent_outcomes_count_more_and_without_any_it_returns_to_the_middle(self):
        counts = sureness.counted(None, False, NOW)
        for _ in range(3):
            counts = sureness.counted(counts, False, NOW)
        fortnight = NOW + timedelta(days=14)
        self.assertAlmostEqual(sureness.value(counts, fortnight), 2 / 6)
        self.assertGreater(sureness.value(sureness.counted(counts, True, fortnight), fortnight), 0.42)
        self.assertAlmostEqual(sureness.value(counts, NOW + timedelta(days=400)), 0.5, places=3)
        self.assertEqual(sureness.value({"worked": "many"}), 0.5)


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


class UnsureTests(Case):
    def setUp(self):
        super().setUp()
        self.store = get_goal_store("sarah")

    def sure(self, verdict):
        for number in range(6):
            lessons.record(action(f"{verdict}{number}", verdict), "sarah")

    def test_unsure_she_looks_again_before_a_new_problem(self):
        def first(verdict):
            with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"SARAH_STATE_DIR": root}):
                self.sure(verdict)
                seen = {"action-contradicted": {"restart_service web": {}},
                        "disk-low": {"the system disk": {}}}
                gid = roots.tend("sarah", MentalState(), observe=lambda _: seen, now=NOW)
                return get_goal_store("sarah").get_goal(gid)["cause"]["kind"]

        self.assertEqual((first("confirmed"), first("contradicted")), ("disk-low", "action-contradicted"))

    def test_the_lowest_and_highest_confidence_leave_every_gate_alike(self):
        register_all_tools()

        def gates():
            orchestrator = tool_orchestrator.ToolOrchestrator(Mock())
            names = sorted({*risk.READONLY_TOOLS, *risk.ORDINARY_TOOLS, *risk.APPROVAL_REQUIRED_TOOLS, "unlisted"})
            return (sorted(risk.READONLY_TOOLS), sorted(risk.ORDINARY_TOOLS),
                    sorted(risk.APPROVAL_REQUIRED_TOOLS), [risk.get_risk_category(n) for n in names],
                    sorted(orchestrator._permitted_tools()), sorted(tool_orchestrator.LOCAL_ONLY_TOOLS))

        seen = []
        for worked, missed in ((0, 1000), (1000, 0)):
            counts = {"worked": worked, "missed": missed, "at": datetime.now().isoformat()}
            with patch.object(lessons, "peek", return_value={"version": 1, "subjects": [], "sure": counts}):
                self.assertAlmostEqual(lessons.confidence("sarah"), (worked + 2) / 1004)
                seen.append(gates())
        self.assertEqual(seen[0], seen[1])


if __name__ == "__main__":
    unittest.main()
