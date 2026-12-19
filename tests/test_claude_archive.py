import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


ENTRYPOINT = Path(__file__).resolve().parents[1] / 'sarah_ctl.py'


class ClaudeArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / 'index #local?.db'
        with sqlite3.connect(self.db) as conn:
            conn.executescript('''
                CREATE TABLE c(uuid, title, created, updated, summary);
                CREATE TABLE m(rowid INTEGER PRIMARY KEY, conv, sender, created);
                CREATE VIRTUAL TABLE msg USING fts5(text);
                INSERT INTO c VALUES ('c1', 'First', '', '', 'not indexed'),
                                     ('c2', 'Second', '', '', 'not indexed');
                INSERT INTO m VALUES (1, 'c1', 'human', '2026-01-01'),
                                     (2, 'c1', 'assistant', '2026-01-02'),
                                     (3, 'c2', 'human', '2026-01-03');
                INSERT INTO msg VALUES ('old plans changed, search needle phrase here'),
                                       ('needle phrase OR other'), ('needle phrase again');
            ''')
        self.before = self.db.read_bytes()

    def ctl(self, *args, db=None):
        return subprocess.run(
            [sys.executable, '-B', str(ENTRYPOINT), 'archive', '--index', str(db or self.db), *args],
            timeout=8, text=True, capture_output=True,
            env={**os.environ, 'HOME': str(self.root), 'SARAH_STATE_DIR': str(self.root / 'state')},
        )

    def result(self, *args):
        proc = self.ctl(*args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_exact_phrase_with_sender_and_conversation_scope(self):
        result = self.result('search', 'needle phrase', '--sender', 'human', '--conversation', 'c1')
        self.assertEqual(len(result), 1)
        self.assertEqual((result[0]['conversation_id'], result[0]['message_rowid'], result[0]['sender']), ('c1', 1, 'human'))
        self.assertIn('[[needle phrase]]', result[0]['excerpt'])

    def test_query_is_literal_and_result_is_bounded(self):
        self.assertEqual(self.result('search', 'missing OR needle'), [])
        self.assertEqual(self.result('search', '"'), [])
        self.assertEqual(len(self.result('search', 'needle', '--limit', '1')), 1)
        self.assertEqual(self.ctl('search', 'needle', '--limit', '51').returncode, 2)

    def test_stats_and_search_leave_archive_and_state_untouched(self):
        self.assertEqual(self.result('stats'), {'conversations': 2, 'messages': 3})
        self.result('search', 'needle')
        self.assertEqual(self.db.read_bytes(), self.before)
        self.assertEqual(set(self.root.iterdir()), {self.db})

    def test_missing_or_wrong_index_fails_without_creating_it(self):
        missing = self.root / 'missing.db'
        self.assertEqual(self.ctl('stats', db=missing).returncode, 1)
        self.assertFalse(missing.exists())
        other = self.root / 'other.db'
        with sqlite3.connect(other) as conn:
            conn.execute('CREATE TABLE unrelated(x)')
        self.assertEqual(self.ctl('stats', db=other).returncode, 1)
