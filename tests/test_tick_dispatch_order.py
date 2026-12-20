import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class RegisteredTick(unittest.TestCase):
    def test_first_tick_observes_new_reflection_even_with_real_probe(self):
        tests = Path(__file__).parent
        script = """
import sys, unittest
import main
sys.path.insert(0, sys.argv[1])
from test_autonomous_health import AutonomousHealth
case = AutonomousHealth('test_core_tick_with_failed_components_is_visible_on_disk')
result = unittest.TextTestRunner().run(case)
raise SystemExit(not result.wasSuccessful())
"""
        with tempfile.TemporaryDirectory() as home:
            run = subprocess.run([sys.executable, '-B', '-c', script, str(tests.resolve())],
                                 cwd=tests.resolve().parent, capture_output=True, text=True,
                                 env=dict(os.environ, HOME=home, SARAH_STATE_DIR=home), timeout=12)
        self.assertEqual(run.returncode, 0, run.stderr[-1200:])
