"""What goes through her head is her own life, not service checks (#191)."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
_HOLLOW = r"it answered|made no sense|unchanged|no changes are recorded"


def _ran(script, seed):
    env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONPATH": str(ROOT)}
    done = subprocess.run([sys.executable, "-B", str(ROOT / "tests" / script), str(seed)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=600)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(done.stdout.splitlines()[-1])


class AWeekOfThoughts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ThreadPoolExecutor(2) as pool:
            cls.weeks = dict(zip((7, 23), pool.map(lambda seed: _ran("her_week.py", seed), (7, 23))))

    def test_they_are_mostly_her_life_and_seldom_the_machine(self):
        for seed, week in self.weeks.items():
            thoughts = week["thoughts"]
            hers = sum("source" in t for t in thoughts)
            self.assertGreater(len(thoughts), 20, seed)
            self.assertGreaterEqual(hers / len(thoughts), 0.65, seed)
            self.assertLessEqual((len(thoughts) - hers) / len(thoughts), 0.15, seed)

    def test_each_is_about_something_in_the_first_person_and_new(self):
        for seed, week in self.weeks.items():
            lines = [t["line"] for t in week["thoughts"]]
            self.assertEqual(len(lines), len(set(lines)), seed)
            self.assertEqual([t for t in week["thoughts"] if "source" in t and not t["subject"]], [], seed)
            self.assertEqual([line for line in lines if re.search(_HOLLOW, line)], [], seed)
            self.assertEqual([line for line in lines if re.search(r"\b(?:she|her|hers|herself)\b", line, re.I)],
                             [], seed)

    def test_a_quarter_have_a_consequence_that_is_in_her_stores(self):
        for seed, week in self.weeks.items():
            came = {}
            for thought in week["thoughts"]:
                if thought.get("consequence", "nothing") != "nothing":
                    came.setdefault(thought["consequence"], []).append(thought["subject"].casefold())
            self.assertGreaterEqual(sum(map(len, came.values())) / len(week["thoughts"]), 0.25, seed)
            held = " | ".join(week["opinions"]).casefold()
            for topic in came.get("opinion", []):
                self.assertIn(re.sub(r"^(?:the|a|an) ", "", topic), held, seed)
            wanted = " | ".join(week["wants"]).casefold()
            for topic in came.get("want", []):
                self.assertIn(topic, wanted, seed)
            if came.get("plan"):
                self.assertGreater(week["planned"], 0, seed)
            if came.get("tell"):
                self.assertIn(came["tell"][-1], " | ".join(week["to_tell"]).casefold(), seed)


class TroubleIsStillSeen(unittest.TestCase):
    def test_a_failed_service_and_a_full_disk_are_noticed(self):
        env_run = _ran_isolated(7)
        lines = [t["line"] for t in env_run["thoughts"]]
        self.assertTrue(any("quill" in line for line in lines))
        self.assertTrue(any("disk" in line for line in lines))
        filed = [row for row in env_run["proposals"] if row[0] == "restart_service"]
        self.assertEqual(len(filed), 3)  # once for each of the three failures


def _ran_isolated(seed):
    with tempfile.TemporaryDirectory() as home:
        os.environ["SARAH_STATE_DIR"], before = os.path.join(home, ".sarah"), os.environ.get("SARAH_STATE_DIR")
        try:
            return _ran("alone_days.py", seed)
        finally:
            os.environ.pop("SARAH_STATE_DIR")
            if before:
                os.environ["SARAH_STATE_DIR"] = before


if __name__ == "__main__":
    unittest.main()
