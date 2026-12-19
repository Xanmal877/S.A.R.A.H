import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from modules.watchdog import Watchdog, recent_core_tick


class TickMetadata(unittest.TestCase):
    def test_failure_resets_deadline_but_does_not_publish_or_delay_retry(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for index, source in enumerate(('_utc_now_iso', 'time.clock_gettime', '_process_identity')):
            with self.subTest(source=source):
                path = root / str(index)
                now = time.monotonic() - 20
                guard = Watchdog(heartbeat_path=str(path), clock_fn=lambda: now)
                guard.kick(dict(character='sarah', task='prior'))
                prior = path.read_bytes()
                now += 19
                with patch('modules.watchdog.' + source, side_effect=OSError(source)) as fault:
                    guard.kick(dict(character='sarah', task='fault'))
                fault.assert_called_once()
                self.assertEqual(guard.seconds_until_fire(), guard.timeout_s)
                self.assertEqual(path.read_bytes(), prior)
                now += 1
                guard.kick(dict(character='sarah', task='retry'))
                self.assertTrue(recent_core_tick(os.getpid(), str(path)))
                self.assertEqual(json.loads(path.read_text())['task'], 'retry')
                print(source, 'deadline reset; prior preserved; retry ready')
