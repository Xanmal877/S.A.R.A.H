"""AUTO-21: the long-run script repeats itself exactly and says when a limit fails."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts/long_run.py"


def run(*words, hash_seed="1"):
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "HOME": home, "SARAH_STATE_DIR": f"{home}/.sarah", "PYTHONHASHSEED": hash_seed}
        done = subprocess.run([sys.executable, "-B", str(SCRIPT), *words], cwd=home, env=env,
                              capture_output=True, timeout=120)
        return done.returncode, done.stdout, sorted(Path(home).iterdir())


class LongRun(unittest.TestCase):
    def test_the_same_seed_gives_the_same_report_byte_for_byte(self):
        first = run("--days", "14", "--seed", "7")
        self.assertEqual(first, run("--days", "14", "--seed", "7", hash_seed="2"))
        code, text, written = first
        self.assertEqual((code, written), (0, []), text)
        self.assertNotEqual(text, run("--days", "14", "--seed", "23")[1])
        for part in (b"new things per week: ", b"trait drift: ", b"idle share: ", b"surprises: ",
                     b"not judged under 28 days", b"result: PASS"):
            self.assertIn(part, text)

    def test_a_broken_limit_fails_the_run(self):
        from scripts import long_run

        with patch.object(long_run, "LIMITS", (("idle share", "%", None, 1, 1),)):
            text, passed = long_run.report(7, 1)
            self.assertEqual(long_run.main(["--days", "1"]), 1)
        self.assertFalse(passed)
        self.assertIn("(at most 1%) FAIL\nresult: FAIL\n", text)

    def test_the_protocol_states_every_limit(self):
        from scripts import long_run

        written = (REPO / "docs/long-run-protocol.md").read_text(encoding="utf-8")
        for limit in long_run.LIMITS:
            with self.subTest(limit[0]):
                self.assertIn(f"| {limit[0]} |", written)
                self.assertIn(f"| {long_run._bounds(limit)} | {limit[4]} day", written)


if __name__ == "__main__":
    unittest.main()
