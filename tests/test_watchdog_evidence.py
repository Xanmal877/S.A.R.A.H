import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from modules.watchdog import Watchdog


class WatchdogEvidence(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.paths = [root / 'dump', root / 'incident']
        self.exit = Mock()
        self.now = 0
        self.guard = Watchdog(timeout_s=60, clock_fn=lambda: self.now, exit_fn=self.exit,
                              dump_path=str(self.paths[0]), incident_path=str(self.paths[1]),
                              poll_slice_s=120)
        self.guard.arm()
        self.addCleanup(self.guard.disarm)
        self.now = 61

    def fire(self):
        self.assertTrue(self.guard._fire())
        self.exit.assert_called_once_with(75)

    def test_clock_failure_cannot_prevent_exit(self):
        with patch('modules.watchdog._utc_now_iso', side_effect=OSError('clock')):
            self.fire()

    def test_private_diagnostics_even_with_permissive_umask(self):
        self.paths[1].write_text('prior\n')
        self.paths[1].chmod(0o644)
        prior = os.umask(0o022)
        try:
            self.fire()
        finally:
            os.umask(prior)
        self.assertIn('watchdog fire', self.paths[0].read_text())
        self.assertTrue(self.paths[1].read_text().startswith('prior\n{'))
        self.assertEqual([oct(p.stat().st_mode & 0o777) for p in self.paths], ['0o600', '0o600'])

    def test_redirected_diagnostics_do_not_append_to_other_files(self):
        target = self.paths[0].with_name('other')
        target.write_bytes(b'prior')
        for path in self.paths:
            path.symlink_to(target)
        self.fire()
        self.assertEqual(target.stat().st_size, len(b'prior'))
