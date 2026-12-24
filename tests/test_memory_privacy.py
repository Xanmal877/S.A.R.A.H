import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import unittest

from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.semantic_memory import SemanticMemoryStore


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class MemoryDatabaseModeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(os.umask, os.umask(0o022))

    def _stores(self, directory):
        semantic = SemanticMemoryStore(storage_path=str(directory / 'semantic_memory.sqlite'))
        episodic = EpisodicMemoryStore(storage_path=str(directory / 'episodes.sqlite'))
        return ((semantic, lambda: semantic.add_fact('home', 'has a garden')),
                (episodic, lambda: episodic.record('task', 'planted')))

    def test_new_databases_are_private(self):
        directory = self.root / 'state' / 'sarah'
        for store, write in self._stores(directory):
            with self.subTest(path=store.storage_path):
                self.assertIsNotNone(write())
                self.assertEqual(_mode(store.storage_path), 0o600)
                self.assertEqual(_mode(directory), 0o700)

    def test_wal_inherits_private_mode(self):
        for store, write in self._stores(self.root / 'sarah'):
            with self.subTest(path=store.storage_path):
                write()
                conn = store._connect()
                try:
                    conn.execute('PRAGMA journal_mode=WAL')
                    conn.execute('CREATE TABLE probe (x)')
                    conn.commit()
                    self.assertEqual(_mode(store.storage_path + '-wal'), 0o600)
                finally:
                    conn.close()

    def test_existing_broad_tree_is_tightened(self):
        directory = self.root / 'sarah'
        directory.mkdir()
        for store, write in self._stores(directory):
            with self.subTest(path=store.storage_path):
                sqlite3.connect(store.storage_path).close()
                os.chmod(store.storage_path, 0o644)
                os.chmod(directory, 0o775)
                self.assertIsNotNone(write())
                self.assertEqual(_mode(store.storage_path), 0o600)
                self.assertEqual(_mode(directory), 0o700)


if __name__ == '__main__':
    unittest.main()
