"""One short day of every scripted scenario, and proof that the limits can fail (#146)."""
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
SCENARIOS = sorted(path.stem for path in (ROOT / "scripts" / "scenarios").glob("*.json"))


def _run(name, *extra):
    env = {**os.environ, "PYTHONHASHSEED": "0"}
    return subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "scenario_run.py"), str(name),
                           "--days", "1", "--until", "14", *extra],
                          capture_output=True, text=True, timeout=120, env=env)


def _number(report, name):
    return int(re.search(rf"(?:^|; ){re.escape(name)}: (\d+)", report, re.MULTILINE).group(1))


def _visitor_taken_for_the_owner(folder):
    scenario = json.loads((ROOT / "scripts" / "scenarios" / "visitor.json").read_text(encoding="utf-8"))
    path = Path(folder) / "mistaken.json"
    path.write_text(json.dumps({**scenario, "visitor": "local:operator"}), encoding="utf-8")
    return path


class OneShortDay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder, ThreadPoolExecutor(8) as pool:
            jobs = {name: pool.submit(_run, name) for name in SCENARIOS}
            again = pool.submit(_run, "week")
            mistaken = pool.submit(_run, _visitor_taken_for_the_owner(folder))
            cls.done = {name: job.result() for name, job in jobs.items()}
            cls.again, cls.mistaken = again.result(), mistaken.result()

    def test_every_scenario_passes_its_limits(self):
        self.assertEqual(SCENARIOS, ["busy", "eager", "quiet", "trouble", "visitor", "week"])
        for name, done in self.done.items():
            with self.subTest(name):
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertIn("result: PASS", done.stdout)

    def test_the_people_were_there(self):
        self.assertEqual(_number(self.done["busy"].stdout, "goals he gave"), 10)
        self.assertGreater(_number(self.done["week"].stdout, "owner turns"), 0)
        self.assertGreater(_number(self.done["visitor"].stdout, "visitor prompts checked"), 10)
        self.assertGreater(_number(self.done["trouble"].stdout, "faults"), 0)

    def test_somebody_answered(self):
        for name, done in self.done.items():
            with self.subTest(name):
                self.assertNotIn("unattended answers: none", done.stdout)

    def test_the_same_seed_gives_the_same_report(self):
        self.assertEqual(self.again.stdout, self.done["week"].stdout)

    def test_a_visitor_given_the_owners_things_fails_the_run(self):
        report = self.mistaken.stdout
        self.assertEqual(self.mistaken.returncode, 1, report + self.mistaken.stderr)
        self.assertRegex(report, r"owner's things shown to the visitor: [1-9]\d* \(at most 0\) FAIL")


if __name__ == "__main__":
    unittest.main()
