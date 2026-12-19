import base64
from pathlib import Path
import subprocess
import unittest
from unittest.mock import AsyncMock, Mock, patch

from modules.perception import ScreenWatcher


class PerceptionBudget(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 0
        self.vision = AsyncMock(return_value='fixture')
        self.watcher = ScreenWatcher(Mock(is_local=True, describe_image=self.vision),
                                     interval=10, clock_fn=lambda: self.now)

    async def test_compare_to_described_frame_not_each_skipped_frame(self):
        self.watcher._capture_and_encode_sync = Mock(return_value='synthetic')
        self.watcher._frame_signature = Mock(side_effect=[
            bytes(100), bytes([255]) + bytes(99), bytes([255, 255]) + bytes(98)])
        self.vision.side_effect = ['original', 'changed']
        rounds = []
        for self.now in (0, 10, 20):
            rounds.append(await self.watcher.maybe_capture())
        print('described:', rounds, 'calls:', self.vision.await_count)
        self.assertEqual(rounds, [True, False, True])
        self.assertEqual(self.vision.await_count, 2)
        self.assertIn('changed', self.watcher.get_summary())

    async def test_failed_backend_output_cannot_be_claimed_by_empty_success(self):
        chain = tuple((name, (name, '{out}')) for name in ('first', 'empty', 'last'))
        self.enterContext(patch.object(self.watcher, 'CAPTURE_CHAIN', chain))
        self.watcher._frame_signature = Mock(return_value=b'frame')
        attempts = []

        def backend(argv, **kwargs):
            name, path = argv
            attempts.append(name)
            if name == 'first':
                Path(path).write_bytes(b'discarded')
                raise subprocess.CalledProcessError(1, argv)
            if name == 'last':
                Path(path).write_bytes(b'valid')

        with patch('modules.perception.screen_watcher.shutil.which', return_value='fixture'), \
                patch('modules.perception.screen_watcher.subprocess.run', side_effect=backend):
            self.assertTrue(await self.watcher.maybe_capture())
        self.vision.assert_awaited_once()
        payload = base64.b64decode(self.vision.await_args_list[0].args[0])
        print('attempts:', attempts, 'source:', self.watcher.last_backend, 'payload:', payload)
        self.assertEqual(payload, b'valid')
        self.assertEqual(self.watcher.last_backend, 'last')
        self.assertEqual(attempts, ['first', 'empty', 'last'])
