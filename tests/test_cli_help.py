"""`sarah_cli.py --help` prints usage; it used to send "--help" to the model."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CliHelp(unittest.TestCase):
    def test_help_is_not_a_question(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        env = {**os.environ, "HOME": home, "SARAH_STATE_DIR": os.path.join(home, ".sarah")}
        for flag in ("--help", "-h"):
            with self.subTest(flag=flag):
                done = subprocess.run([sys.executable, "-B", str(ROOT / "sarah_cli.py"), flag], cwd=ROOT, env=env,
                                      capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
                self.assertEqual(done.returncode, 0, done.stderr[-400:])
                self.assertIn("usage: sarah_cli.py", done.stdout)
                self.assertNotIn("Reasoning cycle", done.stdout + done.stderr)
        self.assertFalse(os.path.exists(os.path.join(home, ".sarah", "state")))


if __name__ == "__main__":
    unittest.main()
