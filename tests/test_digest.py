"""#97: `sarah_ctl.py digest` counts a day from the records that already exist.
An unreadable record is named, never shown as zero, and nothing is written."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.soul import personality_growth
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.goals.goals import GoalStore
from modules.soul.reflection_log.reflection_log import ReflectionLogStore


def _tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


class Digest(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = home / ".sarah"
        self.state = self.root / "state" / "sarah"
        self.enterContext(patch.dict(os.environ, HOME=str(home), SARAH_STATE_DIR=str(self.root)))

    def digest(self, *words):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "digest", *words]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def ran(self, store, verification=None, success=True):
        args = {"path": "x", "n": len(store.list(limit=50))}
        pid = store.propose("delete_file", args)
        store.approve(pid)
        store.validate_and_consume(pid, "delete_file", args)
        store.record_outcome(pid, "done", success, verification=verification)

    def fill(self):
        journal = ReflectionLogStore("sarah")
        for number in range(7):
            journal.append(kind="autonomous", content=f"thought {number}\nsecond line",
                           refused=["run_command"] if number < 2 else None)
        proposals = ActionProposalStore("sarah")
        proposals.propose("run_command", {"command": "ls"})
        for verdict in ("confirmed", "contradicted", None):
            self.ran(proposals, verdict)
        self.ran(proposals, success=False)
        SemanticMemoryStore("sarah").add_fact("tea", "green", source_kind="user_stated")
        EpisodicMemoryStore("sarah").record("event", "walked", source_kind="tool_evidence")
        goals = GoalStore("sarah")
        goals.create_goal("open one")
        goals.complete_goal(goals.create_goal("closed one"))
        personality_growth.experience("sarah", {"energy": 1}, "a good chat", "test")

    def test_counts_every_record_of_the_day_and_writes_nothing(self):
        self.fill()
        before = _tree(self.root)
        code, text = self.digest()
        self.assertEqual(code, 0)
        self.assertEqual(_tree(self.root), before)
        for line in ("rounds: 7 distinct conclusion(s)", "her words: thought 6 second line",
                     "... and 2 more", "1 proposed", "3 executed", "1 failed",
                     "approved runs: 1 confirmed, 1 contradicted, 1 unchecked, 1 failed",
                     "refused tools: 2 in journaled rounds", "run_command: 2",
                     "new facts: 1 user said", "new episodes: 1 tool evidence", "goals: 2 opened, 1 closed",
                     "completed: closed one", "personality: 1 shift(s), 0 undone",
                     "simulated home (not real): nothing recorded"):
            with self.subTest(line=line):
                self.assertIn(line, text)
        self.assertNotIn("thought 1", text)

    def test_another_day_is_empty_and_several_days_include_it(self):
        self.fill()
        tomorrow = str(date.today() + timedelta(days=1))
        self.assertIn("rounds: 0 distinct", self.digest("--day", tomorrow)[1])
        self.assertIn("rounds: 7 distinct", self.digest("--day", tomorrow, "--days", "2")[1])
        for words in (("--day", "yesterday"), ("--days", "0"), ("--day", "0001-01-01", "--days", "9")):
            with self.subTest(words=words):
                self.assertEqual(self.digest(*words)[0], 1)

    def test_an_unreadable_record_is_named_not_counted_as_zero(self):
        self.state.mkdir(parents=True)
        for name in ("reflection_log.json", "action_proposals.json", "goals.json", "inner_world.json",
                     "personality_growth.json", "semantic_memory.sqlite", "episodes.sqlite"):
            (self.state / name).write_text("broken " * 40)
        (self.root / "heartbeat.json").write_text("broken")
        before = _tree(self.root)
        with patch("modules.watchdog.DEFAULT_HEARTBEAT_PATH", str(self.root / "heartbeat.json")):
            code, text = self.digest()
        self.assertEqual(code, 0)
        self.assertEqual(_tree(self.root), before)
        for part in ("rounds", "proposals", "approved runs", "refused tools", "new facts", "new episodes",
                     "goals", "personality", "simulated home (not real)", "rounds held back by quiet time"):
            with self.subTest(part=part):
                self.assertIn(f"{part}: unreadable", text)

    def test_the_simulated_home_and_rounds_held_back(self):
        self.state.mkdir(parents=True)
        rows = [{"at": at, "label": label, "succeeded": ok}
                for at, label, ok in ((10, "long ago", True), (200000, "make tea", False))]
        (self.state / "inner_world.json").write_text(json.dumps(
            {"version": 1, "world_seconds": 200001, "history": rows}))
        heartbeat = self.root / "heartbeat.json"
        heartbeat.write_text(json.dumps(
            {"character": "sarah", "quiet_held_back": {str(date.today()): 4}}))
        with patch("modules.watchdog.DEFAULT_HEARTBEAT_PATH", str(heartbeat)):
            text = self.digest()[1]
        self.assertIn("simulated: make tea (did not work)", text)
        self.assertNotIn("long ago", text)
        self.assertIn("rounds held back by quiet time: 4 counted", text)


if __name__ == "__main__":
    unittest.main()
