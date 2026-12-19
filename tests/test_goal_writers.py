from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.goals.goals import GoalStore


class GoalWriters(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'goals.json'
        self.first = self.open_store()
        self.second = self.open_store()

    def open_store(self):
        return GoalStore('tama', storage_path=str(self.path))

    def test_two_clients_do_not_erase_each_other_or_revive_terminal_goals(self):
        first = self.first.create_goal('first')
        second = self.second.create_goal('second')
        self.assertEqual(self.first.count(), 2)
        self.assertEqual(self.second.get_goal(first)['title'], 'first')
        self.first.complete_goal(second, outcome='verified')
        self.assertIsNone(self.second.activate_goal(second))
        self.assertEqual(self.open_store().get_goal(second)['status'], 'completed')

    def test_replay_is_bounded_without_combining_people_or_distinct_actions(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(lambda i: (self.first, self.second)[i % 2].create_goal(
                'check status', person_id='a', next_action='read'), range(266)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(self.open_store().count(), 1)
        other = self.first.create_goal('check status', person_id='b', next_action='read')
        different = self.second.create_goal('check status', person_id='a', next_action='review')
        self.assertEqual(len({ids[0], other, different}), 3)
        self.first.complete_goal(ids[0], outcome='finished')
        self.assertNotEqual(self.second.create_goal('check status', person_id='a', next_action='read'), ids[0])
        self.assertEqual(self.open_store().count(), 4)

    def test_two_processes_share_one_goal_and_preserve_both_writes(self):
        code = (
            'import sys\n'
            'from modules.soul.goals.goals import GoalStore\n'
            'store = GoalStore("tama", storage_path=sys.argv[1])\n'
            'print(store.create_goal("common"))\n'
            'store.create_goal(sys.argv[2])\n'
        )

        def create(title):
            return subprocess.run([sys.executable, '-B', '-c', code, str(self.path), title],
                                  timeout=8, text=True, capture_output=True, check=True).stdout.strip()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.map(create, ['first', 'second'])
        self.assertEqual(first, second)
        self.assertEqual(self.first.get_goal(first)['title'], 'common')
        self.assertCountEqual([g['title'] for g in self.second.list_active()], ['common', 'first', 'second'])

    def test_activation_does_not_make_a_replay_new(self):
        gid = self.first.create_goal('check status')
        self.first.activate_goal(gid)
        self.assertEqual(self.second.create_goal('check status'), gid)
        self.assertEqual(self.second.get_goal(gid)['status'], 'active')

    def legacy_fixture(self):
        root = self.path.parent
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(root)))
        folder = root / 'state' / 'tama'
        folder.mkdir(parents=True)
        row = {'goal': 'Ship phase 1', 'status': 'active'}
        (folder / 'identity_state.json').write_text(json.dumps({'goals': [row] * 266}))
        script = Path(__file__).resolve().parents[1] / 'scripts' / 'migrate_legacy_goals.py'
        return folder, [sys.executable, '-B', str(script), '--character', 'tama']

    def test_legacy_266_repeated_twice_finds_goal_beyond_prompt_limit(self):
        folder, command = self.legacy_fixture()
        store = GoalStore('tama')
        original = store.create_goal('Ship phase 1', priority=1)
        for i in range(8):
            store.create_goal(f'priority {i}', priority=5)
        for _ in range(2):
            subprocess.run(command, capture_output=True, timeout=8, check=True)
            self.assertEqual([g['goal_id'] for g in store.list_active(limit=None)
                              if g['title'] == 'Ship phase 1'], [original])
            archive = json.loads((folder / 'goals_legacy_archive.json').read_text())
            self.assertEqual(len(archive['goals']), 265)
            self.assertEqual(len(json.loads((folder / 'identity_state.json').read_text())['goals']), 1)

    def test_private_title_cannot_replace_character_goal(self):
        _, command = self.legacy_fixture()
        store = GoalStore('tama')
        store.create_goal('Ship phase 1', person_id='local:a')
        subprocess.run(command, capture_output=True, timeout=8, check=True)
        self.assertCountEqual([g['person_id'] for g in store.list_active()], ['local:a', None])

    def test_legacy_cleanup_stops_before_touching_identity_on_bad_goal_store(self):
        folder, command = self.legacy_fixture()
        (folder / 'goals.json').write_text('{')
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        result = subprocess.run(command, capture_output=True, timeout=8)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, before)

    def test_unrecognized_state_is_not_replaced(self):
        for original in ('{', json.dumps({'version': 99, 'goals': {}}), '{"version":1,"goals":[]}'):
            with self.subTest(original=original):
                self.path.write_text(original)
                with self.assertRaises(ValueError):
                    self.first.create_goal('must not replace')
                self.assertEqual(self.path.read_text(), original)

    def test_failure_before_replace_keeps_previous_snapshot(self):
        gid = self.first.create_goal('survive')
        before = self.path.read_bytes()
        with patch('os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.first.complete_goal(gid, outcome='unconfirmed')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.first.get_goal(gid)['status'], 'proposed')

    def test_concurrent_links_are_appended_not_replaced(self):
        gid = self.first.create_goal('remember', linked_episode_ids=[1], person_id='a')
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda i: (self.first, self.second)[i % 2].update_goal(
                gid, append_episode_id=i, episode_person_id='a'), range(2, 12)))
        self.assertTrue(all(results))
        self.assertIsNone(self.first.update_goal(gid, append_episode_id=12, episode_person_id='b'))
        self.assertCountEqual(self.open_store().get_goal(gid)['linked_episode_ids'], range(1, 12))
