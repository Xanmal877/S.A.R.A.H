import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from modules.watchdog import Watchdog, recent_core_tick


class SuspendReadiness(unittest.TestCase):
    def test_long_suspend_invalidates_old_tick_until_loop_runs_again(self):
        with tempfile.TemporaryDirectory() as tmp, patch('modules.watchdog.time.clock_gettime') as clock:
            path = str(Path(tmp) / 'heartbeat.json')
            guard = Watchdog(heartbeat_path=path)
            clock.return_value = 1000.0
            guard.kick({'character': 'sarah'})
            self.assertTrue(recent_core_tick(os.getpid(), path))
            clock.return_value = 1600.0  # Only CLOCK_BOOTTIME advanced during sleep.
            self.assertFalse(recent_core_tick(os.getpid(), path), 'pre-suspend tick still accepted')
            guard.kick({'character': 'sarah'})
            self.assertTrue(recent_core_tick(os.getpid(), path))
            clock.assert_called_with(time.CLOCK_BOOTTIME)
