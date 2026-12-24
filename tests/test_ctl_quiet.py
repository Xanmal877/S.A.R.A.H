import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class OperatorCommandsAreQuiet(unittest.TestCase):
    def test_stop_status_prints_only_the_status(self):
        script = Path(__file__).resolve().parents[1] / "sarah_ctl.py"
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, HOME=root, SARAH_STATE_DIR=root)
            result = subprocess.run([sys.executable, "-B", str(script), "stop-status"],
                                    env=env, text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "running")
        self.assertNotIn("Registered tool", result.stderr)


if __name__ == "__main__":
    unittest.main()
