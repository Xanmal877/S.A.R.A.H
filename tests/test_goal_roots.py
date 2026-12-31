"""Goals from events, her home and results, each with an end (#126)."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules import operator_stop
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.goals import controls, events, get_goal_store, own_goals, roots
from modules.soul.mental_state.mental_state import MentalState

NOW = datetime(2027, 1, 4, 9, 0)


def calm():
    """No drive reaches any errand, so only other roots can start a goal."""
    state = MentalState()
    for name in ("purpose", "explore", "social_need", "recreation", "rest"):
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
                         ("self", 1, {"kind": "service-failed", "subject": "web.service"}))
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
        user = self.store.create_goal("Owner job")
        self.assertIsNone(self.tend(broken))
        self.store.abandon_goal(user)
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
        self.assertIsNone(self.tend(saw(service_failed={"db.service": {}}), NOW + timedelta(days=2)))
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
        self.assertEqual(sorted(events.contradicted_actions("sarah")),
                         ["install_package", "restart_service web"])
        run("restart_service", {"service": "web"}, "confirmed")
        self.assertEqual(sorted(events.contradicted_actions("sarah")), ["install_package"])


if __name__ == "__main__":
    unittest.main()
