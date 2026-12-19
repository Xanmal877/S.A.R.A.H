import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.watchdog import Watchdog, recent_core_tick


class HeartbeatRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / 'heartbeat.json'
        self.watchdog = Watchdog(heartbeat_path=str(self.path))

    def test_foreign_temp_file_untouched_and_heartbeat_private(self):
        other = self.root / 'heartbeat.json.tmp'
        other.write_text('other writer')
        previous = os.umask(0o022)
        try:
            self.watchdog.kick({'character': 'sarah', 'task': 'private'})
        finally:
            os.umask(previous)
        self.assertTrue(recent_core_tick(os.getpid(), str(self.path)))
        with self.subTest('private'):
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.subTest('other writer'):
            self.assertTrue(other.exists(), 'another writer lost its staging file')
            self.assertEqual(other.read_text(), 'other writer')

    def test_failed_publish_keeps_prior_snapshot_and_retries_next_tick(self):
        self.path.write_text('{"task":"prior"}')
        with patch('modules.watchdog.os.replace', side_effect=OSError('fixture')) as publish:
            self.watchdog.kick({'character': 'sarah', 'task': 'failed'})
        publish.assert_called_once()
        self.assertEqual(json.loads(self.path.read_text()), {'task': 'prior'})
        with self.subTest('cleanup'):
            self.assertEqual(list(self.root.iterdir()), [self.path])
        self.watchdog.kick({'character': 'sarah', 'task': 'recovered'})
        self.assertEqual(json.loads(self.path.read_text())['task'], 'recovered')
        self.assertTrue(recent_core_tick(os.getpid(), str(self.path)))
        self.watchdog.kick({'task': 'too early'})
        self.assertEqual(json.loads(self.path.read_text())['task'], 'recovered')
