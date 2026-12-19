"""Exercise the actual status command against a disposable foreground process."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class ComponentStatus(unittest.TestCase):
    def test_fresh_heartbeat_is_not_a_component_success(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / 'modules').mkdir()
        for name in ('sarah_daemon.sh', 'modules/watchdog.py'):
            shutil.copy(Path(__file__).resolve().parents[1] / name, root / name)
        main = root / 'main.py'
        main.write_text('''
import os, json, subprocess
from pathlib import Path
from modules.watchdog import Watchdog

state = Path.home() / '.sarah'
state.mkdir()
(state / 'daemon.pid').write_text(str(os.getpid()) + '\\n')
watchdog = Watchdog(heartbeat_interval_s=0)
for perception, reflection in [('failed', 'ok'), ('ok', 'failed'), ('ok', 'ok'),
                               ('disabled', 'disabled'), (['private'], 'private')]:
    watchdog.kick(dict(character='sarah', task='private', perception_status=perception,
                       reflection_status=reflection))
    result = subprocess.run(['bash', 'sarah_daemon.sh', 'status'],
                            capture_output=True, text=True, timeout=4)
    print(json.dumps([result.returncode, result.stdout, result.stderr]))
''')
        result = subprocess.run([sys.executable, main], cwd=root, env=dict(os.environ, HOME=str(root)),
                                capture_output=True, text=True, timeout=24)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        expected = [(3, 'failed', 'ok'), (3, 'ok', 'failed'), (0, 'ok', 'ok'),
                    (0, 'disabled', 'disabled'), (0, 'unknown', 'unknown')]
        for row, (code, perception, reflection) in zip(rows, expected, strict=True):
            with self.subTest(row=row):
                rc, stdout, stderr = row
                self.assertEqual(rc, code)
                self.assertEqual(stderr, '')
                self.assertIn('recent core tick', stdout)
                self.assertIn('perception=' + perception, stdout)
                self.assertIn('reflection=' + reflection, stdout)
                self.assertEqual('degraded' in stdout, code == 3)
                self.assertNotIn('private', stdout)
