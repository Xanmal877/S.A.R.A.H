"""Manual daemon status with an isolated Python process, never the real daemon."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.watchdog import DEFAULT_TIMEOUT_S, Watchdog

ROOT = Path(__file__).resolve().parents[1]


class DaemonReadiness(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root = Path(home.name)
        self.env = dict(os.environ, HOME=home.name)
        (self.root / 'modules').mkdir()
        for name in ('sarah_daemon.sh', 'modules/watchdog.py'):
            shutil.copy(ROOT / name, self.root / name)
        self.script = self.root / 'sarah_daemon.sh'
        self.main = self.root / 'main.py'

    def test_deleted_venv_refuses_start_before_pid_publication(self):
        self.main.write_text('raise SystemExit(1)\n')
        result = subprocess.run(['bash', self.script, 'start'], env=self.env,
                                capture_output=True, text=True, timeout=5)
        self.assertFalse((self.root / '.sarah/daemon.pid').exists(), result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('.venv/bin/python', result.stderr)

    def test_matching_process_needs_its_own_recent_sarah_tick(self):
        self.main.write_text('''
import json, os, subprocess, time
from pathlib import Path
from modules.watchdog import Watchdog

root = Path(__file__).parent
state = root / '.sarah'
state.mkdir()
(state / 'daemon.pid').write_text(str(os.getpid()) + '\\n')
path = state / 'heartbeat.json'

def status(label):
    p = subprocess.run(['bash', root / 'sarah_daemon.sh', 'status'],
                       text=True, capture_output=True, timeout=3)
    print(label, p.returncode, p.stdout.strip(), p.stderr.strip())

status('missing')
Watchdog().kick({'character': 'sarah'})
status('fresh')
record = json.loads(path.read_text())
for label, change in [('wrong_pid', {'pid': os.getpid()+1}),
                      ('wrong_character', {'character': 'tama'}),
                      ('old_process', {'start_ticks': -1}),
                      ('old_boot', {'boot_id': 'old'}),
                      ('stale', {'tick_monotonic': time.monotonic()-120}),
                      ('future', {'tick_monotonic': time.monotonic()+120}),
                      ('invalid', {'tick_monotonic': 'bad'})]:
    path.write_text(json.dumps(dict(record, **change)))
    status(label)
path.write_text('{')
status('corrupt')
''')
        result = subprocess.run([sys.executable, '-u', self.main], env=self.env,
                                capture_output=True, text=True, timeout=12)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 10, result.stdout)
        for line in lines:
            label, rc, message = line.split(maxsplit=2)
            with self.subTest(label=label):
                self.assertEqual(int(rc), 0 if label == 'fresh' else 1, line)
                self.assertIn('recent core tick' if label == 'fresh' else 'not ready', message)
                self.assertNotIn('Traceback', message)

    def test_nonfinite_timeout_cannot_silence_watchdog(self):
        for raw in ('nan', 'inf', '1e999'):
            with self.subTest(raw=raw), patch.dict(os.environ, SARAH_WATCHDOG_TIMEOUT_S=raw):
                self.assertEqual(Watchdog().timeout_s, DEFAULT_TIMEOUT_S)
