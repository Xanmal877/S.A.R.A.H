"""AUTO-19: the digest shows model use by purpose and what blocked work waits for."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.memory import local_mark
from modules.soul.goals import steps
from modules.soul.goals.goals import GoalStore


class DigestSpend(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = home / ".sarah"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(home), SARAH_STATE_DIR=str(self.root)))

    def digest(self, *words):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "digest", *words]), contextlib.redirect_stdout(out):
            self.assertEqual(sarah_ctl.main(), 0)
        return out.getvalue()

    def test_model_use_by_purpose(self):
        row = {"requests": 2, "input_tokens": 900, "output_tokens": 30, "estimated_input_tokens": 5,
               "seconds": 1, "failures": {}}
        old = str(date.today() - timedelta(days=3))
        (self.root / "usage.json").write_text(json.dumps({"pauses": {}, "days": {
            str(date.today()): {"a:local|m|chat": row, "a:cloud|n|chat": row, "a:local|m|autonomous": row},
            old: {"a:local|m|chat": row}}}))
        text = self.digest()
        self.assertIn("model use: 6 request(s), all characters; tokens as the server reported them", text)
        self.assertIn("chat: 4 request(s), 1800 tokens in, 60 out", text)
        self.assertIn("autonomous: 2 request(s), 900 tokens in, 30 out", text)
        self.assertIn("model use: 8 request(s)", self.digest("--days", "4"))
        self.assertIn("(only 60 days are kept)", self.digest("--days", "90"))

    def test_a_broken_usage_file_is_named(self):
        (self.root / "usage.json").write_text("broken")
        self.assertIn("model use: unreadable", self.digest())
        self.assertEqual((self.root / "usage.json").read_text(), "broken")

    def test_blocked_goals_and_steps_say_what_they_wait_for(self):
        goals = GoalStore("sarah")
        goals.mark_blocked(goals.create_goal("fix the pond pump"), "a new seal")
        with local_mark.scope(True):
            local_mark.turn_on()
            secret = goals.create_goal("sort the letters")
        goals.edit_steps(secret, lambda g: g.update(steps=[
            steps.new_step(1, "read them"), steps.new_step(2, "file them", after=[1])]),
            audit_actor="operator")
        text = self.digest()
        self.assertIn("blocked: 1 goal(s), 2 step(s), as of now", text)
        self.assertIn("goal: fix the pond pump: waits for a new seal", text)
        self.assertIn("step: sort the letters, step 1 read them: waits for you to tick it [local only]", text)
        self.assertIn("step 2 file them: waits for step 1 [local only]", text)


if __name__ == "__main__":
    unittest.main()
