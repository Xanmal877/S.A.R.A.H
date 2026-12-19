import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from modules.watchdog import Watchdog, recent_core_tick


class HeartbeatIntegrity(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / 'heartbeat.json'
        self.guard = Watchdog(heartbeat_path=str(self.path), heartbeat_interval_s=0)
        self.guard.kick({'character': 'sarah', 'scheduler_status': 'ok'})
        self.assertTrue(self.ready())

    def ready(self):
        return recent_core_tick(os.getpid(), str(self.path))

    def test_redirected_snapshot_is_not_a_publication(self):
        original = self.path.rename(self.root / 'other')
        self.path.symlink_to(original)
        self.assertFalse(self.ready(), 'followed redirected heartbeat')
        self.guard.kick({'character': 'sarah'})
        self.assertFalse(self.path.is_symlink())
        self.assertTrue(self.ready())

    def test_conflicting_status_cannot_mask_failure(self):
        valid = self.path.read_text()
        self.path.write_text('{"scheduler_status":"failed",' + valid[1:])
        self.assertFalse(self.ready(), 'duplicate status accepted as healthy')
        self.guard.kick({'character': 'sarah'})
        self.assertTrue(self.ready())

    def test_fifo_without_writer_is_not_a_blocking_status_request(self):
        self.path.unlink()
        os.mkfifo(self.path)
        script = ('import os, sys; from modules.watchdog import recent_core_tick; '
                  'print(recent_core_tick(os.getpid(), sys.argv[1]))')
        try:
            result = subprocess.run([sys.executable, '-B', '-c', script, str(self.path)],
                                    capture_output=True, text=True, timeout=2, check=True)
        except subprocess.TimeoutExpired:
            self.fail('heartbeat reader blocked on FIFO')
        self.assertEqual(result.stdout.strip(), 'False')
        self.guard.kick({'character': 'sarah'})
        self.assertTrue(self.ready())
