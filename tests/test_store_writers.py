import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from modules.memory.change_history import ChangeHistory
from modules.memory.persistent_memory import PersistentMemory
from modules.soul.person_profiles.person_profile import PersonProfileStore
from modules.soul.reflection_log.reflection_log import REFLECTION_LOG_CAP, ReflectionLogStore

STORES = {
    'memory.json': (PersistentMemory, lambda s, x: s.store(x, x), lambda s, x: s.retrieve(x) == x),
    'history.json': (ChangeHistory, lambda s, x: s.record(x, 'a', 'r'),
                     lambda s, x: any(row['request'] == x for row in s.get_recent(1000))),
    'person_profiles.json': (PersonProfileStore, lambda s, x: s.set_preference('p1', x, x),
                             lambda s, x: s.get_preference('p1', x).get('value') == x),
    'reflection_log.json': (ReflectionLogStore, lambda s, x: s.append(kind='autonomous', content=x),
                            lambda s, x: any(row['content'] == x for row in s.list())),
}


class StoreWriterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))

    def path(self, name):
        path = self.root / 'state' / 'audit' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def test_two_open_handles_keep_both_writes_and_see_each_other(self):
        for name, (store, write, has) in STORES.items():
            with self.subTest(store=name):
                first, second = store(character_id='audit'), store(character_id='audit')
                write(first, 'one')
                write(second, 'two')
                write(first, 'three')
                for handle in (first, second, store(character_id='audit')):
                    self.assertEqual([has(handle, x) for x in ('one', 'two', 'three')], [True] * 3)

    def test_concurrent_processes_lose_nothing(self):
        code = ('import sys; from tests.test_store_writers import STORES\n'
                'store, write, _ = STORES[sys.argv[1]]\n'
                'handle = store(character_id="audit"); print("ready", flush=True); input()\n'
                'for i in range(15): write(handle, sys.argv[2] + str(i))')
        for name, (store, _, has) in STORES.items():
            with self.subTest(store=name):
                clients = [subprocess.Popen([sys.executable, '-B', '-c', code, name, prefix],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                           for prefix in 'abc']
                try:
                    for proc in clients:
                        self.assertEqual(proc.stdout.readline().strip(), 'ready')
                    for proc in clients:
                        proc.stdin.write('\n')
                        proc.stdin.flush()
                    self.assertEqual([proc.wait(timeout=20) for proc in clients], [0, 0, 0])
                finally:
                    for proc in clients:
                        proc.kill()
                        proc.communicate()
                handle = store(character_id='audit')
                self.assertEqual([p + str(i) for p in 'abc' for i in range(15) if not has(handle, p + str(i))], [])

    def test_unreadable_file_reads_as_empty_and_is_never_overwritten(self):
        for name, (store, write, has) in STORES.items():
            for text in ('{"truncated', '"wrong shape"', '{"version": 999, "people": {}, "entries": []}'):
                if name == 'memory.json' and text.startswith('{"version'):
                    continue  # Free-form keys, no schema version.
                with self.subTest(store=name, text=text):
                    path = self.path(name)
                    path.write_text(text)
                    handle = store(character_id='audit')
                    self.assertFalse(has(handle, 'one'))
                    try:
                        self.assertEqual(write(handle, 'one'), -1)
                    except ValueError:
                        pass
                    self.assertEqual(path.read_text(), text)

    def test_failed_replace_keeps_the_previous_file(self):
        for name, (store, write, _) in STORES.items():
            with self.subTest(store=name):
                handle = store(character_id='audit')
                write(handle, 'one')
                before = self.path(name).read_bytes()
                with patch('os.replace', side_effect=OSError('disk')):
                    try:
                        self.assertEqual(write(handle, 'two'), -1)
                    except OSError:
                        pass
                self.assertEqual(self.path(name).read_bytes(), before)

    def test_a_key_named_version_is_ordinary_memory(self):
        PersistentMemory(character_id='audit').store('version', 'three')
        self.assertEqual(PersistentMemory(character_id='audit').retrieve('version'), 'three')

    def test_journal_cap_counts_entries_from_every_writer(self):
        rows = [{'id': str(i), 'kind': 'autonomous', 'content': str(i)} for i in range(REFLECTION_LOG_CAP)]
        self.path('reflection_log.json').write_text(json.dumps({'version': 1, 'entries': rows}))
        first, second = ReflectionLogStore(character_id='audit'), ReflectionLogStore(character_id='audit')
        self.assertEqual(first.append(kind='autonomous', content='one'), REFLECTION_LOG_CAP)
        self.assertEqual(second.append(kind='autonomous', content='two'), REFLECTION_LOG_CAP)
        self.assertEqual([row['content'] for row in first.list(limit=3)], ['two', 'one', '199'])


if __name__ == '__main__':
    unittest.main()
