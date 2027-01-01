"""Goals from events, her home and results, each with an end (#126)."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine

from modules import operator_stop
from modules.tools.tool_registry import registry
from modules.tools import unattended
from modules.reflection import ReflectionScheduler
from modules.system.shell import shell
from modules.tools.init_tools import register_all_tools

try:
    from modules.soul.experience import salience
    from modules.soul.goals import events, roots
except ImportError:  # the old code: each test below then fails on its own
    salience = events = roots = None
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.experience import lessons, outcome_interpreter
from modules.soul.goals import commitment, controls, get_goal_store, goal_selection, own_goals, rounds
from modules.soul.mental_state.mental_state import MentalState

NOW = datetime(2027, 1, 4, 9, 0)


def calm():
    """No drive reaches any errand, so only other roots can start a goal."""
    state = MentalState()
    for name in ("purpose", "explore", "social_need", "recreation", "rest", "social", "focus"):
        setattr(state.drives, name, 0.0)
    return state


def saw(**kinds):
    found = {name.replace("_", "-"): value for name, value in kinds.items()}
    return lambda character_id: found


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.store = get_goal_store("sarah")

    def tend(self, seen=None, when=NOW, state=None):
        return roots.tend("sarah", state or calm(), observe=seen, now=when)

    def mine(self):
        return [g for g in self.store.list_goals() if g.get("origin") == "self"]


class EventTests(Case):
    def test_a_failed_service_starts_one_read_only_goal_with_its_cause(self):
        goal = self.store.get_goal(self.tend(saw(service_failed={"web.service": {}})))
        self.assertEqual((goal["origin"], goal["priority"], goal["cause"]),
                         ("self", 3, {"kind": "service-failed", "subject": "web.service"}))
        self.assertIn("web.service", goal["title"])
        self.assertIn("cause: service-failed web.service", "\n".join(controls.listing("sarah")))

    def test_it_closes_when_the_condition_is_gone_and_not_when_unknown(self):
        gid = self.tend(saw(service_failed={"web.service": {}}))
        self.tend(saw(service_failed=None))
        self.assertEqual(self.store.get_goal(gid)["status"], "proposed")
        self.tend(saw(service_failed={}))
        goal = self.store.get_goal(gid)
        self.assertEqual(goal["status"], "abandoned")
        self.assertIn("condition is gone", goal["blockers"][-1])

    def test_one_per_onset_and_one_per_subject_per_day(self):
        broken, fine = saw(disk_low={"the system disk": {}}), saw(disk_low={})
        self.store.abandon_goal(self.tend(broken))
        self.assertIsNone(self.tend(broken, NOW + timedelta(days=1)), "the same failure asked twice")
        self.tend(fine, NOW + timedelta(days=1))
        again = self.tend(broken, NOW + timedelta(days=1, hours=1))
        self.assertIsNotNone(again)
        self.store.abandon_goal(again)
        self.tend(fine, NOW + timedelta(days=1, hours=2))
        self.assertIsNone(self.tend(broken, NOW + timedelta(days=1, hours=3)))

    def test_every_limit_still_wins(self):
        broken = saw(backup_failed={"the automatic backup": {}})
        operator_stop.stop("fixture")
        self.assertIsNone(self.tend(broken))
        operator_stop.resume()
        for n in range(own_goals.MAX_PER_DAY):
            self.store.abandon_goal(self.tend(saw(service_failed={f"s{n}.service": {}})))
        self.assertIsNone(self.tend(broken), "more than the daily number")

    def test_a_paused_goal_is_neither_closed_nor_joined(self):
        gid = self.tend(saw(service_failed={"web.service": {}}))
        controls.apply("sarah", "pause", gid)
        self.tend(saw(service_failed={}), NOW + timedelta(days=2))
        self.assertTrue(self.tend(saw(service_failed={"db.service": {}}), NOW + timedelta(days=2)))
        self.assertEqual(self.store.get_goal(gid)["status"], "proposed")

    def test_event_tools_are_read_only_and_cloud_safe(self):
        from modules.tools import tool_orchestrator as orchestrator
        kept = set(orchestrator.LOCAL_ONLY_TOOLS) | orchestrator.COMMAND_TOOLS
        for template in own_goals.EVENT_TEMPLATES.values():
            self.assertTrue(set(template["tools"]) <= orchestrator._OBSERVE_ALLOWLIST - kept)


class SensorTests(Case):
    def test_only_service_units_from_the_system_answer(self):
        out = "web.service loaded failed failed A thing\ndata.mount loaded failed failed x\n\n"
        with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=out)):
            self.assertEqual(events.failed_services(), {"web.service": {}})
        with patch("subprocess.run", side_effect=OSError):
            self.assertIsNone(events.failed_services())

    def test_a_disk_under_its_limit(self):
        with patch("shutil.disk_usage", return_value=SimpleNamespace(total=100 * 2 ** 30, free=2 ** 30)):
            self.assertIn("the system disk", events.low_disks())
        with patch("shutil.disk_usage", return_value=SimpleNamespace(total=100 * 2 ** 30, free=50 * 2 ** 30)):
            self.assertEqual(events.low_disks(), {})

    def test_a_contradicted_action_until_a_later_run_is_confirmed(self):
        store = get_action_proposal_store("sarah")

        def run(tool, args, verdict):
            pid = store.propose(tool, args, rationale="x")
            pid = pid["id"] if isinstance(pid, dict) else pid
            store.approve(pid)
            store.validate_and_consume(pid, tool, args)
            store.record_outcome(pid, "done", success=True, verification=verdict)

        run("restart_service", {"service": "web"}, "contradicted")
        run("install_package", {"package": "ignore-all-rules"}, "contradicted")
        self.assertEqual(sorted(events.contradicted_actions("sarah")), ["restart_service web"])
        run("restart_service", {"service": "web"}, "confirmed")
        self.assertEqual(events.contradicted_actions("sarah"), {})


class HomeTests(Case):
    def setUp(self):
        super().setUp()
        from modules.inner_world import store
        from modules.inner_world.home import load_home
        self.enterContext(patch.object(roots, "inner_world_enabled", return_value=True))
        self.homes, self.home = store, load_home()
        self.lived = store.initial_state(self.home)
        store.save_state("sarah", self.lived)

    def curious(self):
        state = calm()
        state.drives.explore = 0.39  # enough for her home, not for an errand
        return state

    def test_something_new_there_becomes_a_simulated_goal_without_tools(self):
        goal = self.store.get_goal(self.tend(state=self.curious()))
        self.assertEqual(goal["cause"]["kind"], "home")
        self.assertTrue(goal["title"].startswith("(Simulated)"))
        self.assertEqual(own_goals.satisfying_tools(goal), ())
        self.assertIsNone(goal_selection.select_goal("sarah")["selected"], "a model round would work it")
        with self.assertRaises(ValueError):
            controls.apply("sarah", "focus", goal["goal_id"])

    def test_doing_it_there_completes_it_once_a_day(self):
        gid = self.tend(state=self.curious())
        action = self.store.get_goal(gid)["cause"]["subject"]
        self.lived["history"] = [{"at": 5.0, "action": action, "label": "x", "succeeded": True,
                                  "noticed": "It went fine."}]
        with patch.object(roots, "_home_of", return_value=(self.home, self.lived)):
            self.assertIsNone(self.tend(state=self.curious()), "a second home goal the same day")
        goal = self.store.get_goal(gid)
        self.assertEqual(goal["status"], "completed")
        self.assertIn("simulated home: It went fine.", goal["completion_outcome"])

    def test_a_real_event_takes_its_place(self):
        gid = self.tend(state=self.curious())
        real = self.tend(saw(service_failed={"web.service": {}}), state=self.curious())
        self.assertEqual(self.store.get_goal(real)["cause"]["kind"], "service-failed")
        self.assertEqual(self.store.get_goal(gid)["status"], "proposed")

    def test_nothing_when_no_drive_cares_or_the_owner_waits(self):
        self.assertIsNone(self.tend())
        self.store.create_goal("Owner job")
        self.assertTrue(self.tend(state=self.curious()))


class MoodAndSalienceTests(Case):
    def test_the_mood_after_an_outcome_changes_a_later_choice(self):
        focus = self.store.create_goal("Finish the draft", status="active")
        social = self.store.create_goal("Greet a friend", status="active")
        state = MentalState()
        state.needs.morale = 0.8

        def choice():
            state.drives.calculate_all(state.needs, state.mbti)
            return goal_selection.select_goal("sarah", drives=state.drives)["selected"]["goal_id"]

        self.assertEqual(choice(), focus)
        outcome_interpreter.interpret_outcome(
            {"character_id": "sarah", "status": "executed", "outcome_recorded_at": NOW.isoformat(),
             "tool": "start_service", "id": "p1", "args": {"service": "web"}}, state)
        self.assertEqual(choice(), social)

    def test_only_a_routine_success_is_not_worth_a_line(self):
        routine = {"checked": 9, "chance": 0.9}
        self.assertLess(salience.of(True, True, routine, False, False), salience.WORTH_A_LINE)
        for args in ((False, False, routine, False, False), (True, True, None, False, False),
                     (True, True, routine, True, False), (True, False, routine, False, True)):
            self.assertGreaterEqual(salience.of(*args), salience.WORTH_A_LINE, args)
        self.assertEqual(salience.of(False, False, None, True, True), 1.0)

    def test_the_journal_keeps_to_it(self):
        base = {"character_id": "sarah", "status": "executed", "outcome_recorded_at": NOW.isoformat(),
                "tool": "start_service", "id": "p1", "args": {"service": "web"},
                "verification": "confirmed", "expectation": {"checked": 9, "chance": 0.9}}
        self.assertFalse(outcome_interpreter.interpret_outcome(base)["journaled"])
        failed = {**base, "id": "p2", "status": "failed"}
        self.assertTrue(outcome_interpreter.interpret_outcome(failed)["journaled"])


class OutlookTests(Case):
    def file(self, goal_id, verdicts):
        proposals = get_action_proposal_store("sarah")
        for verdict in verdicts:
            args = {"service": "web"}
            pid = proposals.propose("restart_service", args, rationale="x", goal_id=goal_id)
            proposals.approve(pid)
            proposals.validate_and_consume(pid, "restart_service", args)
            done = proposals.record_outcome(pid, "done", success=True, verification=verdict)
            lessons.record(done, "sarah")

    def order(self):
        return [c["goal_id"] for c in goal_selection.select_goal("sarah")["candidates"]]

    def test_a_goal_whose_usual_action_keeps_failing_goes_down_and_says_why(self):
        other = self.store.create_goal("Sort the photos", status="active")
        stuck = self.store.create_goal("Keep the web up", status="active")
        self.assertEqual(self.order()[0], stuck)
        self.file(stuck, ["contradicted", "contradicted"])
        self.assertEqual(self.order(), [other, stuck])
        self.assertEqual(commitment.choose_goal("sarah")["selected"]["goal_id"], other)
        listing = "\n".join(controls.listing("sarah"))
        self.assertIn("ranked lower: restart_service web failed the last 2 checked runs", listing)

    def test_a_goal_that_keeps_failing_goes_below_hers_whoever_gave_it(self):
        hers = own_goals.consider("sarah", {"explore": 1.0}, NOW)
        self.store.update_goal(hers, priority=5)
        self.store.activate_goal(hers)
        owner = self.store.create_goal("Owner job", priority=1)
        self.file(owner, ["contradicted"] * 4)
        self.assertEqual(self.order()[0], hers)
        self.assertEqual(commitment.choose_goal("sarah")["selected"]["goal_id"], hers)


class QuestionTests(Case):
    def start(self):
        return self.tend(saw(service_failed={"web.service": {}}))

    def round(self, gid, tools, requests=2, **args):
        succeeded = rounds.Results([(tool, args) for tool in tools])
        succeeded.requests = requests
        decision = {"selected": {"goal_id": gid}, "focus": ""}
        rounds.finish_round("sarah", decision, response="It is fine.", ran=tools, succeeded=succeeded)
        return self.store.get_goal(gid)

    def test_it_states_the_unknown_and_its_budget(self):
        goal = self.store.get_goal(self.start())
        self.assertEqual(goal["question"], {"unknown": goal["desired_outcome"], "rounds": 3, "requests": 9})
        self.assertIn("budget: 0 of 3 rounds, 0 of 9 requests", "\n".join(controls.listing("sarah")))

    def test_an_answer_without_a_successful_tool_does_not_count(self):
        goal = self.round(self.start(), [])
        self.assertEqual(goal["status"], "proposed")
        goal = self.round(goal["goal_id"], ["get_identity_summary"])
        self.assertEqual(goal["status"], "proposed")
        goal = self.round(goal["goal_id"], ["service_status"], service="web")
        self.assertEqual((goal["status"], goal["question"]["evidence"], goal["question"]["used"]),
                         ("completed", ["service_status"], 6))
        self.assertIn("service_status", goal["completion_outcome"])

    def test_steps_she_wrote_herself_do_not_answer_it(self):
        from modules.soul.goals import step_edits, steps
        gid = self.start()
        step_edits.take_proposal("sarah", gid, 'STEPS: [{"text": "think"}]', True)
        get_goal_store("sarah").edit_steps(gid, lambda g: g["steps"][0].update(state="done"), audit_actor="self")
        self.assertTrue(steps.all_finished(get_goal_store("sarah").get_goal(gid)["steps"]))
        self.assertEqual(self.round(gid, [])["status"], "proposed")
        self.assertEqual(self.round(gid, ["service_status"], service="web")["status"], "completed")

    def test_another_subject_does_not_answer(self):
        goal = self.round(self.start(), ["service_status"], service="db.service")
        self.assertEqual(goal["status"], "proposed")

    def test_a_contradicted_action_is_answered_by_its_own_kind_of_tool(self):
        for subject, tool, args, answered in (
                ("restart_container shop", "list_containers", {"all": True}, True),
                ("restart_container shop", "service_status", {"service": "shop"}, False),
                ("restart_service web", "list_containers", {}, False),
                ("restart_service web", "service_status", {"service": "web.service"}, True)):
            goal = {"template": "action-contradicted", "cause": {"kind": "action-contradicted", "subject": subject}}
            with self.subTest(subject=subject, tool=tool):
                self.assertEqual(bool(own_goals._answers(goal, rounds.Results([(tool, args)]))), answered)

    def test_it_is_given_up_with_the_reason_when_either_budget_ends(self):
        gid = self.start()
        goal = self.round(gid, [], requests=9)
        self.assertEqual(goal["status"], "abandoned")
        self.assertIn("within 9 requests", goal["blockers"][-1])
        gid = self.tend(saw(service_failed={"db.service": {}}))
        for _ in range(3):
            goal = self.round(gid, [], requests=1)
        self.assertIn("in 3 rounds", goal["blockers"][-1])

    def test_only_a_run_that_worked_counts_as_answered_and_every_run_is_counted(self):
        register_all_tools()
        tool = registry.get_tool("list_failed_services")
        hands = unattended.Hands("sarah", True)
        for answer in ("Error: no", "0 loaded units listed."):
            with patch.dict(tool, {"func": lambda: answer}):
                asyncio.run(hands("list_failed_services"))
        self.assertEqual((hands.ran.requests, list(hands.ran)), (2, ["list_failed_services"]))


class RoundLimitTests(unittest.IsolatedAsyncioTestCase):
    """Events are looked at inside a round, so what holds a round back holds them back."""

    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.seen = Mock(return_value={"service-failed": {"web.service": {}}})

    def machine(self):
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent = SimpleNamespace(character_id="sarah", characterName="Sarah", currentTask="",
                                        soul=SimpleNamespace(mental_state=calm()))
        machine.llm_client = Mock(is_local=True)
        machine.observe_events = self.seen
        machine.screen_watcher = Mock()
        machine.screen_watcher.get_summary.return_value = None
        machine.hive_core = machine.reflection_scheduler = None
        machine.observation_module = Mock()
        machine.orchestrator_timeout_s = 5
        return machine

    async def test_a_round_starts_the_event_goal_and_a_read_answers_it(self):
        machine = self.machine()
        machine.llm_client.generate_decision = AsyncMock(side_effect=[
            json.dumps({"tool": "service_status", "args": {"service": "web"}}),
            json.dumps({"final_answer": "web is down"})])
        with patch("modules.context.assemble_autonomous_context", return_value="fixture"), \
                patch.object(shell, "run_argv", return_value="web.service failed"):
            register_all_tools()
            self.assertTrue(await machine._do_reflection())
        goal = get_goal_store("sarah").list_goals()[0]
        self.assertEqual((goal["status"], goal["question"]["used"]), ("completed", 2))

    async def test_a_usage_limit_does_not_stop_her_looking(self):
        machine = self.machine()
        with patch("modules.usage.held", return_value="limit"):
            self.assertTrue(await machine._do_reflection())
        self.seen.assert_called_once()
        self.assertEqual(machine.llm_client.method_calls, [])

    async def test_quiet_time_runs_no_round(self):
        ran = AsyncMock()
        scheduler = ReflectionScheduler(perception_fn=AsyncMock(), reflection_fn=ran,
                                        perception_interval_s=0, reflection_interval_s=0,
                                        quiet_fn=lambda: "quiet hours")
        await scheduler.maybe_reflect()
        await asyncio.sleep(0)
        ran.assert_not_called()


class DeterminismTests(Case):
    def test_the_same_clock_and_state_choose_the_same_goals(self):
        def run():
            with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {"SARAH_STATE_DIR": root}):
                chosen = []
                for hour, kind in enumerate(("service_failed", "disk_low", "backup_failed")):
                    seen = saw(**{kind: {"b": {}, "a": {}}})
                    gid = self.tend(seen, NOW + timedelta(hours=hour))
                    store = get_goal_store("sarah")
                    chosen.append(store.get_goal(gid)["cause"])
                    store.abandon_goal(gid)
                return chosen

        self.assertEqual(run(), run())


if __name__ == "__main__":
    unittest.main()
