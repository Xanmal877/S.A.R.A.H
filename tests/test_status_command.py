import contextlib
import io
import os
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import patch

import requests

import sarah_ctl
from modules import operator_stop, watchdog
from modules.hive import config
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.soul.action_proposals import get_action_proposal_store


def _tree(root):
    return {str(p.relative_to(root)): (p.lstat().st_mtime_ns, p.lstat().st_size)
            for p in root.rglob('*')}


class StatusCommand(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / '.sarah'
        self.enterContext(patch.dict(os.environ, {'HOME': str(self.root),
                                                  'SARAH_STATE_DIR': str(self.state)}))
        self.enterContext(patch.object(config, 'CONFIG_PATH', str(self.state / 'hive_config.json')))
        self.network = [self.enterContext(patch.object(owner, name, side_effect=AssertionError('network')))
                        for owner, name in ((socket.socket, 'connect'), (socket.socket, 'connect_ex'),
                                            (socket, 'getaddrinfo'), (requests.Session, 'request'))]

    def status(self):
        before = _tree(self.root)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch('sys.argv', ['sarah_ctl', 'status']):
            code = sarah_ctl.main()
        self.assertEqual(_tree(self.root), before)
        for contact in self.network:
            contact.assert_not_called()
        lines = dict(line.split(': ', 1) for line in out.getvalue().splitlines())
        return code, lines

    def beat(self, **fields):
        guard = watchdog.Watchdog(heartbeat_path=str(self.state / 'heartbeat.json'))
        guard.kick({'character': 'sarah', 'operator_stop': False, **fields})

    def test_empty_state_root(self):
        code, lines = self.status()
        self.assertEqual(code, 1)
        self.assertEqual(lines['daemon'], 'not running')
        self.assertEqual(lines['last component outcomes'], 'none recorded')
        self.assertEqual(lines['operator stop'], 'running (no stop set)')
        self.assertEqual(lines['memory'], 'none stored')
        self.assertTrue(lines['proposals'].startswith('0 awaiting a decision, 0 approved'))
        self.assertFalse(self.state.exists())

    def test_fresh_heartbeat_is_running_with_outcomes(self):
        self.beat(model_status='ok', storage_status='ok')
        code, lines = self.status()
        self.assertEqual(code, 0)
        self.assertIn(f'running (PID {os.getpid()}, heartbeat ', lines['daemon'])
        self.assertIn('storage=ok, model=ok', lines['last component outcomes'])

    def test_failed_component_is_degraded(self):
        self.beat(model_status='failed')
        code, lines = self.status()
        self.assertEqual(code, 3)
        self.assertTrue(lines['daemon'].startswith('degraded'))

    def test_old_heartbeat_from_a_live_process_is_stale(self):
        with patch('time.clock_gettime', return_value=time.clock_gettime(time.CLOCK_BOOTTIME) - 600):
            self.beat(model_status='ok')
        code, lines = self.status()
        self.assertEqual(code, 3)
        self.assertTrue(lines['daemon'].startswith(f'stale heartbeat (PID {os.getpid()} '))
        self.assertIn('not current', lines['last component outcomes'])

    def test_heartbeat_left_by_a_dead_process_is_not_running(self):
        with patch.object(watchdog, '_process_identity',
                          return_value={'pid': 2 ** 30, 'start_ticks': 1, 'boot_id': 'gone'}):
            self.beat(model_status='ok')
        code, lines = self.status()
        self.assertEqual(code, 1)
        self.assertEqual(lines['daemon'], 'not running')

    def test_operator_stop_shows_reason(self):
        self.beat(model_status='ok')
        operator_stop.stop('maintenance window')
        code, lines = self.status()
        self.assertEqual(code, 3)
        self.assertRegex(lines['operator stop'], r'^stopped since \d{4}-.*: maintenance window$')

    def test_proposal_and_memory_counts(self):
        store = get_action_proposal_store('sarah')
        ids = [store.propose('run_command', {'command': str(n)}) for n in range(6)]
        for proposal_id in ids[2:]:
            store.approve(proposal_id, actor='operator')
        for proposal_id in ids[4:]:
            store.validate_and_consume(proposal_id, 'run_command', store.get(proposal_id)['args'])
            store.release(proposal_id)
        store.resolve(ids[5], success=True)
        facts = get_semantic_store('sarah')
        facts.add_fact('colour', 'blue')
        facts.add_fact('colour', 'green')
        episodes = get_episodic_store('sarah')
        episodes.record('note', 'kept')
        episodes.forget_episode(episodes.record('note', 'erased'), 'test')

        _, lines = self.status()

        self.assertTrue(lines['proposals'].startswith(
            '2 awaiting a decision, 2 approved and not yet run, 1 interrupted with outcome unknown'))
        self.assertIn('sarah_ctl.py resolve <id> succeeded|failed', lines['proposals'])
        self.assertEqual(lines['memory'], '1 active facts, 1 episodes')

    def test_expired_proposal_is_not_counted_or_rewritten(self):
        store = get_action_proposal_store('sarah')
        store.propose('run_command', {'command': 'x'}, ttl_seconds=60)
        path = Path(store.storage_path)
        path.write_text(path.read_text().replace('"expires_at": "2', '"expires_at": "1'))
        _, lines = self.status()
        self.assertTrue(lines['proposals'].startswith('0 awaiting a decision'))

    def test_unreadable_stores_are_reported_not_counted(self):
        directory = self.state / 'state' / 'sarah'
        directory.mkdir(parents=True)
        (directory / 'action_proposals.json').write_text('{')
        (directory / 'semantic_memory.sqlite').write_text('not a database' * 100)
        _, lines = self.status()
        self.assertTrue(lines['proposals'].startswith('unreadable'))
        self.assertTrue(lines['memory'].startswith('unreadable'))

    def test_routes_are_described_without_being_contacted(self):
        self.state.mkdir()
        config = self.state / 'hive_config.json'
        config.write_text('{"model": "some-model:cloud"}')
        _, lines = self.status()
        self.assertIn('chat and goals only, screen stays local', lines['model route'])
        self.assertIn('the route was not contacted', lines['model route'])
        config.write_text('{"model": "some-model", "base_url": "http://192.0.2.1:11434"}')
        _, lines = self.status()
        self.assertIn('unsupported route; blocked', lines['model route'])


if __name__ == '__main__':
    unittest.main()
