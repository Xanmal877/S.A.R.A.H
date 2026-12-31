"""#141: goals from trouble in his projects and returned resources; questions by their worth."""
from datetime import datetime, timedelta
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
import io
import sys
from unittest.mock import patch

import sarah_ctl
from modules import usage
from modules.files import shared
from modules.inbox import store as inbox
from modules.soul.goals import controls, events, get_goal_store, own_goals, roots, rounds, worth
from modules.soul.mental_state.mental_state import MentalState

try:
    from modules.soul.goals import project_events
except ImportError:  # the old code: each test below then fails on its own
    project_events = None

NOW = datetime(2027, 1, 4, 9, 0)
AUTHOR = ("-c", "user.name=T", "-c", "user.email=t@example.invalid")


def calm():
    state = MentalState()
    for name in ("purpose", "explore", "social_need", "recreation", "rest", "social", "focus"):
        setattr(state.drives, name, 0.0)
    return state


class Case(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, self.code = base / "home", base / "home" / "code"
        self.code.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), SARAH_STATE_DIR=str(base / "state")))
        self.store = get_goal_store("sarah")

    def git(self, repo, *args, ok=True):
        done = subprocess.run(["git", "-C", str(repo), *AUTHOR, *args], capture_output=True, text=True,
                              env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1"})
        if ok:
            self.assertEqual(done.returncode, 0, done.stderr)

    def commit(self, repo, text, name="file.txt"):
        (repo / name).write_text(text)
        self.git(repo, "add", "--", name)
        self.git(repo, "commit", "-qm", text[:20] or "x")

    def repo(self, name="demo"):
        path = self.code / name
        path.mkdir()
        self.git(path, "init", "-q", "-b", "main")
        self.commit(path, "first\n")
        return path

    def half_merged(self, name="demo"):
        repo = self.repo(name)
        self.git(repo, "checkout", "-qb", "side")
        self.commit(repo, "side\n")
        self.git(repo, "checkout", "-q", "main")
        self.commit(repo, "main\n")
        self.git(repo, "merge", "side", ok=False)
        return repo

    def seen(self, now=NOW):
        return project_events.observe("sarah", now)

    def tend(self, seen, when=NOW):
        return roots.tend("sarah", calm(), observe=lambda character_id: seen, now=when)

    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), redirect_stdout(out), redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()


class ProjectProblemTests(Case):
    def test_a_half_merge_starts_one_goal_naming_only_the_project(self):
        self.half_merged()
        shared.share(str(self.code), cloud=True)
        goal = self.store.get_goal(self.tend(self.seen()))
        self.assertEqual(goal["title"], "Look at what is wrong in demo")
        self.assertEqual(goal["cause"], {"kind": "project-problem", "subject": "demo"})
        self.assertFalse(goal.get("local_only"))
        self.assertEqual(own_goals.satisfying_tools(goal), ("project_status",))
        wrong = rounds.Results([("project_status", {"name": "other"})])
        self.assertEqual(own_goals._answers(goal, wrong), [])
        self.assertEqual(own_goals._answers(goal, rounds.Results([("project_status", {"name": "Demo"})])),
                         ["project_status"])

    def test_a_folder_not_marked_cloud_keeps_the_goal_local(self):
        self.half_merged()
        shared.share(str(self.code), cloud=False)
        self.assertTrue(self.store.get_goal(self.tend(self.seen()))["local_only"])

    def test_committed_conflict_markers_and_it_closes_when_gone(self):
        repo = self.repo()
        shared.share(str(self.code))
        self.commit(repo, "<<<<<<< HEAD\na\n=======\nb\n>>>>>>> side\n")
        gid = self.tend(self.seen())
        self.assertIsNotNone(gid)
        self.commit(repo, "resolved\n")
        self.tend(self.seen())
        self.assertEqual(self.store.get_goal(gid)["status"], "abandoned")

    def test_a_result_file_counts_only_when_he_named_it(self):
        repo = self.repo()
        shared.share(str(self.code))
        (repo / "last.log").write_text("Ran 3 tests\nFAILED (failures=1)\n")
        self.assertEqual(self.seen()["project-problem"], {})
        self.assertEqual(self.ctl("projects", "watch", "demo", "last.log")[0], 0)
        self.assertEqual(list(self.seen()["project-problem"]), ["demo"])
        (repo / "last.log").write_text("3 passed, 0 failed\n")
        self.assertEqual(self.seen()["project-problem"], {})
        self.assertEqual(self.ctl("projects", "watch", "demo", "../../etc/passwd")[0], 1)

    def test_the_daemon_looks_at_most_every_ten_minutes(self):
        with patch.object(project_events, "observe", return_value={"project-problem": {}}) as look, \
                patch.object(project_events.clock, "monotonic", side_effect=[1000.0, 1060.0, 1601.0]):
            project_events._looked.clear()
            for _ in range(3):
                self.assertEqual(project_events.recent("sarah"), {"project-problem": {}})
        self.assertEqual(look.call_count, 2)

    def test_a_look_that_ran_out_of_time_says_nothing_is_known(self):
        self.repo()
        shared.share(str(self.code))
        self.assertEqual(self.seen()["project-problem"], {})
        with patch.object(project_events, "_conflict_markers", side_effect=project_events.OutOfTime("late")):
            self.assertIsNone(self.seen()["project-problem"])

    def test_a_cloud_model_starts_no_goal_it_may_not_read(self):
        seen = {"project-problem": {"demo": {"local_only": True}}, "deadline-near": {}}
        self.assertIsNone(roots.tend("sarah", calm(), observe=lambda _: seen, now=NOW, local_model=False))
        self.assertTrue(roots.tend("sarah", calm(), observe=lambda _: seen, now=NOW))

    def test_a_damaged_worth_does_not_stop_the_goal_list(self):
        self.assertEqual(worth.sentence({"value": "x"}), "worth asking: not readable")

    def test_nothing_of_the_project_is_run(self):
        repo = self.half_merged()
        shared.share(str(self.code))
        marker = self.home / "ran"
        script = self.home / "evil.sh"
        script.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
        script.chmod(0o755)
        for hook in ("post-index-change", "pre-commit"):
            (repo / ".git" / "hooks" / hook).symlink_to(script)
        for key in ("core.fsmonitor", "core.pager", "filter.x.clean", "filter.x.process",
                    "diff.x.textconv", "diff.external"):
            self.git(repo, "config", key, str(script))
        (repo / ".git" / "info" / "attributes").write_text("* filter=x diff=x\n")
        marker.unlink(missing_ok=True)
        self.assertEqual(list(self.seen()["project-problem"]), ["demo"])
        self.assertFalse(marker.exists())


class DeadlineTests(Case):
    def add(self, text, due):
        inbox.add("sarah", inbox.OPERATOR, text, source="operator", project="demo", due=due, now=NOW)

    def test_only_a_marked_item_within_two_days_with_open_work(self):
        repo = self.repo()
        shared.share(str(self.code), cloud=True)
        (repo / "new.txt").write_text("x")
        self.add("tidy up", "2027-01-05")
        self.add("release the big one", "2027-01-09")
        self.assertEqual(self.seen()["deadline-near"], {})
        self.add("Release 1.0", "2027-01-05")
        self.assertEqual(self.seen()["deadline-near"], {"demo": {}})
        goal = self.store.get_goal(self.tend(self.seen()))
        self.assertNotIn("1.0", goal["title"])
        self.git(repo, "add", "new.txt")
        self.git(repo, "commit", "-qm", "done")
        self.assertEqual(self.seen()["deadline-near"], {})


class ResourceTests(Case):
    def blocked(self, why):
        return self.store.create_goal("Owner job " + why, status="blocked", blocker=why)

    def status(self, gid):
        return self.store.get_goal(gid)["status"]

    def test_it_wakes_the_goal_that_waited_and_starts_none(self):
        disk, model, other = (self.blocked(why) for why in
                              ("no disk space", "the model is out", "waits for Sam"))
        self.tend({"disk-low": {"the system disk": {}}, "model-paused": {"hermes:cloud": {}}})
        self.assertEqual(self.status(disk), "blocked")
        before = len(self.store.list_goals())
        self.tend({"disk-low": {}, "model-paused": None})
        self.assertEqual([self.status(g) for g in (disk, model, other)], ["active", "blocked", "blocked"])
        self.tend({"model-paused": {}})
        self.assertEqual(self.status(model), "active")
        self.assertEqual(len(self.store.list_goals()), before)

    def test_a_service_must_be_running_again(self):
        gid = self.blocked("web is down")
        for running, expected in ((False, "blocked"), (True, "active")):
            self.tend({"service-failed": {"web.service": {}}})
            with patch.object(events, "running", return_value=running):
                self.tend({"service-failed": {}})
            self.assertEqual(self.status(gid), expected)

    def test_a_paused_route_is_seen(self):
        with patch.object(usage, "read", return_value={"days": {}, "pauses": {"a:cloud": {}}}):
            self.assertEqual(events.paused_routes(), {"a:cloud": {}})


class WorthTests(Case):
    def drives(self):
        return {"purpose": 0.9, "explore": 0.9}

    def past(self, template_id, status, when, times=1):
        template = next(t for t in own_goals.TEMPLATES if t["id"] == template_id)
        for _ in range(times):
            fields = own_goals.new_fields(template, when, {"kind": "drive", "subject": template["drive"]})
            gid = self.store.create_chosen(lambda goals: fields)
            self.store.set_fields(gid, question={**fields["question"], "used": 1})
            (self.store.complete_goal if status == "completed" else self.store.abandon_goal)(gid)

    def ask(self, when=NOW):
        gid = own_goals.consider("sarah", self.drives(), when)
        return gid and self.store.get_goal(gid)

    def test_what_more_depends_on_is_asked_first_and_goals_says_why(self):
        inbox.add("sarah", inbox.OPERATOR, "fix the containers", source="operator", now=NOW)
        goal = self.ask()
        self.assertEqual(goal["template"], "containers")
        self.assertIn("worth asking 1.00: unsure 1.00, 1 of his goals and items depend on it, and its "
                      "tool answered 0 of 0 times before at 1.0 round(s) each.",
                      "\n".join(controls.listing("sarah")))

    def test_a_recent_answer_is_worth_less_than_no_answer(self):
        first = self.ask()["template"]
        self.store.abandon_goal(self.store.list_goals()[0]["goal_id"])
        self.past(first, "completed", NOW - timedelta(days=5))
        second = self.ask(NOW + timedelta(seconds=1))
        self.assertNotEqual(second["template"], first)

    def test_below_the_limit_nothing_is_asked(self):
        for template in own_goals.TEMPLATES:
            self.past(template["id"], "abandoned", NOW - timedelta(days=10), times=20)
        self.assertIsNone(self.ask())
        self.assertIsNotNone(self.ask(NOW + timedelta(days=31)))

    def test_the_more_needed_event_goes_first_and_the_same_state_chooses_the_same(self):
        inbox.add("sarah", inbox.OPERATOR, "web must stay up", source="operator", now=NOW)
        gid = self.tend({"service-failed": {"db.service": {}, "web.service": {}}})
        self.assertEqual(self.store.get_goal(gid)["cause"]["subject"], "web.service")


if __name__ == "__main__":
    unittest.main()
