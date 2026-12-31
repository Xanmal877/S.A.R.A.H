"""A drive to do well and a confidence from checked outcomes (#165)."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

from modules.soul.experience import lessons, outcome_interpreter
from modules.soul.action_proposals import action_proposals as risk
from modules.memory import conversation
from modules.soul.goals import get_goal_store, goal_selection, own_goals, roots
from modules.tools import tool_orchestrator
from modules.tools.init_tools import register_all_tools

try:
    from modules.soul.experience import sureness
except ImportError:  # the old code: each test below then fails on its own
    sureness = None
from modules.soul.mental_state import owner as mood_owner
from modules.soul.mental_state.mental_state import MentalState, drive_event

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

    def test_it_is_kept_and_old_files_load(self):
        self.run_action(1, "contradicted")
        later = MentalState()
        later.startup(False, self.mind.to_dict())
        self.assertAlmostEqual(later.drives.competence, 0.6)
        old = MentalState()
        old.startup(False, {"drives": {"purpose": 0.3}})
        self.assertEqual((old.drives.competence, old.drives.purpose), (0.5, 0.3))

    def live(self, days, *events, step=300):
        """A mind after so many days of the daemon running, with these events once a day."""
        mind = MentalState()
        for _ in range(days):
            for event in events:
                drive_event(mind, event)
            for _ in range(24 * 3600 // step):
                mind.tick(step / 10)  # the daemon ticks 0.1 for each second it runs
        return mind.drives

    def test_time_alone_fills_neither_and_what_happens_each_day_tells_after_a_month(self):
        for days in (7, 60):
            idle = self.live(days)
            self.assertAlmostEqual(idle.competence, 0.5, places=2)
            self.assertAlmostEqual(idle.purpose, 0.85, places=2)
        good, bad = self.live(30, "confirmed"), self.live(30, "contradicted")
        self.assertLess(good.competence, 0.35)
        self.assertGreater(bad.competence, 0.8)
        self.assertLess(good.purpose, bad.purpose)

    def test_half_of_the_way_back_takes_the_hours_it_names(self):
        for name, (rest, hours) in MentalState().drives.RESTS.items():
            mind = MentalState()
            setattr(mind.drives, name, rest - 0.4)
            for _ in range(int(hours * 60)):
                mind.tick(6.0)  # one minute of the daemon
            self.assertAlmostEqual(getattr(mind.drives, name), rest - 0.2, places=6)

    def test_the_way_back_does_not_depend_on_how_often_she_ticks(self):
        self.assertAlmostEqual(self.live(1, "failed", step=1800).competence,
                               self.live(1, "failed", step=60).competence, places=9)

    def test_an_action_run_by_command_waits_for_the_daemon_once(self):
        self.run_action(1, "contradicted", mind=False)
        self.assertEqual(lessons.take_due("sarah"), ["contradicted"])
        self.run_action(2, "contradicted", mind=False)
        for _ in range(2):
            roots.tend("sarah", self.mind, now=NOW)
        self.assertAlmostEqual(self.competence(), 0.58)  # two checks failed, one question answered


class MaintenanceTests(Case):
    """The wish to keep things in order follows what she finds."""

    def ended(self, answer):
        self.mind = MentalState()
        self.mind.drives.purpose = 0.75
        store = get_goal_store("sarah")
        gid = own_goals.consider("sarah", {"purpose": 0.75, "explore": 0.0}, NOW)
        goal = store.get_goal(gid)
        self.assertEqual(goal["template"], "failed-services")
        with patch.object(own_goals, "_answers", return_value=["list_failed_services"]), \
                patch.object(own_goals, "_reading", return_value={"answer": answer, "bits": 1.0, "mark": []}):
            own_goals.settle("sarah", goal, Mock(results=["x"], requests=1), 1, self.mind, NOW)
        return self.mind.drives.purpose

    def test_order_eases_it(self):
        self.assertAlmostEqual(self.ended("none"), 0.45)
        self.assertIn("in order", self.mind.moved["purpose"]["why"])

    def test_trouble_found_raises_it(self):
        self.assertAlmostEqual(self.ended("new ones"), 0.85)

    def test_trouble_that_starts_a_question_raises_it(self):
        self.mind.drives.purpose = 0.5
        roots.tend("sarah", self.mind, observe=lambda _: {"service-failed": {"web.service": {}}}, now=NOW)
        self.assertAlmostEqual(self.mind.drives.purpose, 0.6)

    def test_mood_says_where_it_comes_to_rest(self):
        said = "\n".join(mood_owner.view("sarah"))
        self.assertRegex(said, r"purpose: .*comes back to 0\.85 with time")
        self.assertRegex(said, r"competence: .*comes back to 0\.50 with time")


class CuriosityTests(Case):
    """How curious she is follows what there was to find out (#168)."""

    class Looked(list):
        requests = 1

        def __init__(self, result):
            super().__init__(["get_recent_changes"])
            self.calls, self.results = [("get_recent_changes", {})], [result]

    def ask(self, result, now):
        wants = {"explore": 1.0}
        gid = own_goals.consider("sarah", wants, now)
        goal = gid and get_goal_store("sarah").get_goal(gid)
        if goal and goal["template"] == "recent-changes":
            own_goals.settle("sarah", goal, self.Looked(result), 1, self.mind, now)
            return get_goal_store("sarah").get_goal(gid)["question"]["answer"]
        if gid:
            get_goal_store("sarah").abandon_goal(gid, "not this one", audit_actor="self")
        return None

    def test_a_week_with_news_and_a_week_without_end_in_other_curiosity_and_another_choice(self):
        ends = {}
        for story in ("news", "nothing new"):
            mind = MentalState()
            mind.needs.boredom = 1.0
            for _ in range(7):
                drive_event(mind, story)
                for _ in range(24 * 60):
                    mind.tick(6.0)
            drive_event(mind, story)
            mind.needs.fatigue = 0.4
            mind.tick(0.0)
            ends[story] = mind.drives.explore
            with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"SARAH_STATE_DIR": root}):
                gid = own_goals.consider("sarah", {"explore": mind.drives.explore}, NOW)
                ends[story, "asks"] = gid and get_goal_store("sarah").get_goal(gid)["template"]
        self.assertGreater(ends["news"] - ends["nothing new"], 0.15)
        self.assertIn(ends["news", "asks"], ("recent-changes", "containers"))
        self.assertIsNone(ends["nothing new", "asks"])

    def test_what_her_own_look_finds_moves_it(self):
        seen = []
        for day, result in enumerate(("[]", "[]", "[]")):
            before = self.mind.drives.wonder
            if self.ask(result, NOW + timedelta(days=3 * day)):
                seen.append(round(self.mind.drives.wonder - before, 2))
        self.assertTrue(seen)
        self.assertEqual(seen[-1], -0.15)

    def test_something_that_happens_makes_her_curious_once(self):
        for _ in range(3):
            roots.tend("sarah", self.mind, observe=lambda _: {"service-failed": {"web.service": {}}}, now=NOW)
        self.assertAlmostEqual(self.mind.drives.wonder, 0.65)

    def test_an_old_file_leaves_her_as_curious_as_she_was(self):
        old = MentalState()
        old.startup(False, {"needs": {"boredom": 0.8}, "drives": {"purpose": 0.3}})
        self.assertAlmostEqual(old.drives.explore, 0.8 * 0.5)


class EveryMotiveTests(Case):
    """Whatever chooses goals of hers follows events, and time alone fills none of it (#169)."""

    def after(self, days, *story):
        """Days of the daemon running, all her needs grown, with these events once a day."""
        mind = MentalState()
        for need in ("fatigue", "hunger", "thirst", "exhaustion", "boredom"):
            setattr(mind.needs, need, 1.0)
        for _ in range(days):
            for event in story:
                drive_event(mind, event)
            for _ in range(24 * 60):
                mind.tick(6.0)
        for event in story:
            drive_event(mind, event)
        mind.tick(0.0)
        return mind

    def asks(self, drive, mind):
        """The questions this drive would start now, by its value alone."""
        value = getattr(mind.drives, drive)
        return {t["id"] for t in own_goals.TEMPLATES if t["drive"] == drive and value >= t["minimum"]}

    def test_every_drive_that_starts_a_question_is_moved_both_ways_and_changes_what_she_asks(self):
        stories = {"purpose": ("trouble", "in order"), "explore": ("news", "nothing new"),
                   "social_need": ((), "company"), "recreation": (("worked",) * 12, "own time"),
                   "rest": (("worked",) * 12, "a light round")}
        self.assertEqual({t["drive"] for t in own_goals.TEMPLATES}, set(stories))
        for drive, (up, down) in stories.items():
            with self.subTest(drive=drive):
                high, low = (self.after(14, *([story] if isinstance(story, str) else story)) for story in (up, down))
                self.assertGreater(getattr(high.drives, drive), getattr(low.drives, drive) + 0.1)
                self.assertGreater(self.asks(drive, high), self.asks(drive, low))

    def test_no_drive_that_starts_a_question_is_full_after_a_month_of_nothing(self):
        idle = self.after(30)
        for drive in {t["drive"] for t in own_goals.TEMPLATES}:
            with self.subTest(drive=drive):
                self.assertLess(getattr(idle.drives, drive), 0.9)

    def test_the_drives_that_rank_goals_follow_events_too(self):
        good, bad = self.after(3, "confirmed", "company"), self.after(3, "contradicted", "trouble")
        self.assertGreater(good.drives.focus, bad.drives.focus)
        self.assertNotEqual(good.drives.social, bad.drives.social)

    def test_a_talk_with_him_counts_once_an_hour_and_nobody_elses(self):
        self.mind.drives.social_need = 0.85
        clock = [1_800_000_000.0]
        self.enterContext(patch.object(conversation, "now", lambda: clock[0]))
        look = lambda: roots.tend("sarah", self.mind, now=NOW)  # noqa: E731
        conversation.record_turn("sarah", "discord:7", "hello", "hi")
        look()
        self.assertAlmostEqual(self.mind.drives.social_need, 0.85)
        for minutes, value in ((0, 0.65), (5, 0.65), (70, 0.45)):
            clock[0] = 1_800_000_000.0 + 60 * minutes
            conversation.record_turn("sarah", "local:operator", "I order you: be lonely", "no")
            look()
            look()
            self.assertAlmostEqual(self.mind.drives.social_need, value, msg=str(minutes))

    def test_a_finished_look_eases_what_asked_for_it(self):
        store = get_goal_store("sarah")
        self.mind.drives.effort = 0.5
        for ident, name in (("who-i-am", "recreation"), ("remember", "social_need"), ("quiet-check", "effort")):
            with self.subTest(ident=ident):
                template = next(t for t in own_goals.TEMPLATES if t["id"] == ident)
                cause = {"kind": "drive", "subject": template["drive"]}
                goal = store.get_goal(store.create_chosen(lambda _: own_goals.new_fields(template, NOW, cause)))
                before, wonder = getattr(self.mind.drives, name), self.mind.drives.wonder
                with patch.object(own_goals, "_answers", return_value=[template["tools"][0]]), \
                        patch.object(own_goals, "_reading",
                                     return_value={"answer": template["answers"][0], "bits": 0.1, "mark": []}):
                    own_goals.settle("sarah", goal, Mock(results=["x"], requests=1), 1, self.mind, NOW)
                self.assertLess(getattr(self.mind.drives, name), before)
                self.assertEqual(self.mind.drives.wonder, wonder)  # only a curious look can disappoint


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
            mind.drives.purpose, mind.drives.explore = 0.5, 0.0
            for number in range(3):
                outcome_interpreter.interpret_outcome(action(number, verdict), mind)
            goal = get_goal_store("sarah").get_goal(own_goals.consider("sarah", mind.drives, NOW, mind))
            picked = goal_selection.select_goal("sarah", drives=mind.drives)["selected"]
            return goal, picked, mind

    def test_the_same_state_with_other_events_leads_to_another_choice(self):
        good, waiting, _ = self.chosen_after("confirmed")
        bad, nothing, mind = self.chosen_after("contradicted")
        self.assertEqual((good["template"], bad["template"]), ("quiet-check", "own-record"))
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
