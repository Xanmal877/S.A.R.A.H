import configparser
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


class ServiceStartup(unittest.TestCase):
    def setUp(self):
        unit = configparser.ConfigParser(interpolation=None)
        unit.read(Path(__file__).resolve().parents[1] / 'sarah.service')
        self.service = unit['Service']
        self.unit = unit['Unit']

    def test_crash_retries_stop_inside_the_rate_window(self):
        self.assertEqual(self.service['Restart'], 'on-failure')
        attempts = int(self.unit['StartLimitBurst'])
        interval = int(self.unit['StartLimitIntervalSec'].removesuffix('s'))
        delay = int(self.service['RestartSec'].removesuffix('s'))
        self.assertGreater(delay, 0)
        self.assertGreater(attempts, 1)
        self.assertLess(attempts * delay, interval)

    def test_run_real_preflight_with_missing_and_usable_interpreters(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        startup = shlex.split(self.service['ExecStart'])[0]
        command = shlex.split(self.service.get('ExecCondition', ''))
        self.assertIn(startup, command)
        self.assertEqual(self.unit['ConditionFileIsExecutable'], startup)
        args = [s.replace('%h', str(home)) for s in command]
        python = Path(startup.replace('%h', str(home)))
        python.parent.mkdir(parents=True)

        def check():
            return subprocess.run(args, capture_output=True, text=True, timeout=13)

        self.assertEqual(check().returncode, 127)
        python.write_text('#!/bin/sh\nexit 1\n')
        python.chmod(0o700)
        self.assertEqual(check().returncode, 1)
        python.unlink()
        args[command.index(startup)] = sys.executable
        ready = check()
        self.assertEqual(ready.returncode, 0, ready.stderr)
