"""Projects of outcomes, words for a missing source and counts for every tool (#152)."""
import asyncio
import contextlib
from datetime import date, timedelta
import functools
import io
import json
import os
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules import backup, operator_stop, upgrade
from modules.doctor import files as doctor_files
from modules.files import shared
from modules.snapshot import parts
from modules.tools import tool_counts
from modules.tools.executor import executor
from modules.tools.tool_registry import registry
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.soul.action_proposals import _clear_action_proposal_store_cache, get_action_proposal_store
from modules.soul.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import _clear_identity_state_cache
from modules.tools.init_tools import register_all_tools


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": str(self.root / "state-root"),
                                      "HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        for clear in (_clear_identity_state_cache, _clear_episodic_store_cache,
                      _clear_goal_store_cache, _clear_action_proposal_store_cache):
            clear()
            self.addCleanup(clear)
        register_all_tools()

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()


class OutcomeProject(Case):
    def setUp(self):
        super().setUp()
        self.work = self.root / "work"
        for name in ("lighthouse", "harbor"):
            (self.work / name / ".git").mkdir(parents=True)
        shared.share(str(self.work))

    def finish(self, args, cause=None):
        """One approved, goal-linked action run to its recorded outcome."""
        fields = {"cause": cause} if cause else {}
        goal_id = get_goal_store("sarah").create_chosen(lambda _: {"title": "Fix it", **fields})
        store = get_action_proposal_store("sarah")
        proposal_id = store.propose("run_command", args, goal_id=goal_id)
        store.approve(proposal_id)
        store.validate_and_consume(proposal_id, "run_command", args)
        return store.record_outcome(proposal_id, "done", success=True)

    def episodes(self, project):
        return get_episodic_store("sarah").retrieve(project=project)

    def test_a_path_in_the_arguments_names_the_project(self):
        entry = self.finish({"command": f"make -C {self.work}/lighthouse/src all"})
        self.assertEqual(entry.get("project"), "lighthouse")
        self.assertEqual(len(self.episodes("Lighthouse")), 1)
        self.assertIn("project       : lighthouse", self.ctl("show", entry["id"])[1])
        self.assertIn("[project:", self.ctl("episodes", "--project", "lighthouse")[1])

    def test_a_name_alone_names_it_and_two_or_none_do_not(self):
        self.assertEqual(self.finish({"command": "harbor"}).get("project"), "harbor")
        self.assertNotIn("project", self.finish(
            {"command": f"cp {self.work}/harbor/a {self.work}/lighthouse/b"}))
        self.assertNotIn("project", self.finish({"command": "uptime"}))

    def test_the_goal_comes_before_the_arguments(self):
        entry = self.finish({"command": f"ls {self.work}/harbor"},
                            cause={"kind": "project-problem", "subject": "lighthouse"})
        self.assertEqual(entry.get("project"), "lighthouse")

    def test_a_folder_not_marked_cloud_keeps_the_outcome_local(self):
        self.finish({"command": "harbor"})
        self.assertTrue(self.episodes("harbor")[0].get("local_only"))


class MissingSource(Case):
    def test_an_episode_without_a_source_says_so_and_dates_the_old_ones(self):
        store = get_episodic_store("sarah")
        old = store.record("task", "old pump work", recorded_at="2026-12-29T23:59:59")
        new = store.record("task", "new pump work", recorded_at="2026-12-30T00:00:00")
        listed = self.ctl("episodes")[1].splitlines()
        lines = {line.split()[0]: line for line in listed if line.startswith("#")}
        self.assertIn("source not recorded (from before December 30)", lines[f"#{old}"])
        self.assertIn("[source not recorded]", lines[f"#{new}"])
        self.assertIn("source not recorded (from before December 30)",
                      self.ctl("episodes", "source", str(old))[1])
        said = self.ctl("episodes", "source", str(new))[1]
        self.assertIn("source not recorded", said)
        self.assertNotIn("before December 30", said)


class ToolCounts(Case):
    def setUp(self):
        super().setUp()
        self.state = self.root / "state-root"
        self.state.mkdir()
        self.addCleanup(tool_counts.flush)

        @functools.wraps(registry.get_tool("list_active_goals")["func"])
        def fake(*args, **kwargs):
            return self.answer()

        patcher = patch.dict(registry.get_tool("list_active_goals"), {"func": fake})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.answer = lambda: "fine"

    def run_tool(self, name="list_active_goals"):
        return asyncio.run(executor.execute(name))

    def raising(self):
        raise RuntimeError("SECRET-WORDS")

    def test_runs_and_errors_are_counted_and_nothing_else(self):
        for answer in (lambda: "SECRET-WORDS", self.raising, lambda: "Error: SECRET-WORDS"):
            self.answer = answer
            self.run_tool()
        self.assertFalse((self.state / "tool_counts.json").exists())
        tool_counts.flush()
        saved = (self.state / "tool_counts.json").read_text()
        self.assertEqual(json.loads(saved)["days"], {date.today().isoformat(): {"list_active_goals": [3, 2]}})
        self.assertNotIn("SECRET", saved)

    def test_skills_and_describe_skill_say_how_often_it_worked(self):
        for _ in range(4):
            self.run_tool()
        self.assertIn("too few to tell (4 runs since", self.ctl("skills", "list_active_goals")[1])
        operator_stop.stop("test")
        self.run_tool()
        operator_stop.resume()
        said = f"worked 4 of 5 times since {date.today().isoformat()}"
        self.assertIn(said, self.ctl("skills", "list_active_goals")[1])
        self.assertIn(said, self.ctl("skills")[1])

    def test_approval_tools_and_the_health_probe_are_not_counted(self):
        self.assertFalse(tool_counts.counted("run_command"))
        self.assertFalse(tool_counts.counted("tool_dispatch_check"))
        self.assertFalse(tool_counts.counted("no_such_tool"))

    def test_days_older_than_ninety_are_dropped(self):
        old, edge = (date.today() - timedelta(days=n) for n in (90, 89))
        rows = {day.isoformat(): {"list_active_goals": [1, 0]} for day in (old, edge)}
        (self.state / "tool_counts.json").write_text(json.dumps({"version": 1, "days": rows}))
        self.run_tool()
        tool_counts.flush()
        days = json.loads((self.state / "tool_counts.json").read_text())["days"]
        self.assertEqual(sorted(days), [edge.isoformat(), date.today().isoformat()])

    def test_a_broken_file_never_stops_a_tool_and_stays(self):
        for broken in ("{not json", '{"version": 2, "days": {}}', "[]"):
            (self.state / "tool_counts.json").write_text(broken)
            self.assertEqual(self.run_tool(), "fine")
            tool_counts.flush()
            self.assertEqual((self.state / "tool_counts.json").read_text(), broken)
            self.assertIn("too few", self.ctl("skills", "list_active_goals")[1])

    def test_doctor_names_a_broken_count_file(self):
        env = SimpleNamespace(root=self.state)
        self.assertEqual(doctor_files.tool_count_file(env), [])
        (self.state / "tool_counts.json").write_text("{not json")
        self.assertEqual(len(doctor_files.tool_count_file(env)), 1)

    def test_snapshot_upgrade_and_backup_know_the_file(self):
        self.assertIn("tool_counts.json", parts.OUT)
        self.assertIn("tool_counts.json", backup.TOP_FILES)
        self.assertIn("tool_counts.json", [row[0] for row in upgrade.ROOT_FILES])


if __name__ == "__main__":
    unittest.main()
