"""Projects of outcomes, words for a missing source and counts for every tool (#152)."""
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.files import shared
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


if __name__ == "__main__":
    unittest.main()
