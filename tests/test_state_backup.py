from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import sarah_ctl
from modules import backup, operator_stop
from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.json_file_store import edit_json
from modules.memory.semantic_memory import SemanticMemoryStore

SEMANTIC = 'state/sarah/semantic_memory.sqlite'
EPISODES = 'state/sarah/episodes.sqlite'
IDENTITY = 'state/sarah/identity_state.json'
SECRETS = ('hive_secret', 'hive_key.pem', 'hive_cert.pem', 'heartbeat.json', 'daemon.pid')
STOPPED = (1, 'not running', 'none recorded')
RUNNING = (0, 'running (PID 1, heartbeat 1s old)', 'ok')


def rows(path, table):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(f'SELECT * FROM {table} ORDER BY 1').fetchall()


def snapshot(base):
    return {p.relative_to(base).as_posix(): p.read_bytes() if p.is_file() else None
            for p in base.rglob('*')}


class BackupCase(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, self.root = home, home / '.sarah'
        self.enterContext(patch.dict(os.environ, {'HOME': str(home),
                                                  'SARAH_STATE_DIR': str(self.root)}))
        with edit_json(self.root / IDENTITY, {}) as identity:
            identity['name'] = 'Sarah'
        SemanticMemoryStore('sarah').add_fact('tea', 'likes green tea')
        EpisodicMemoryStore('sarah').record('observation', 'the kettle boiled')
        operator_stop.stop('maintenance')
        (self.root / 'hive_config.json').write_text('{"role": "peer"}')
        for name in SECRETS:
            (self.root / name).write_text('TOP-SECRET')
        for name in ('browser_profile', 'watch'):
            (self.root / name).mkdir()
            (self.root / name / 'Cookies').write_text('TOP-SECRET')
        (self.root / 'state/sarah/tmpab12_xyz').write_text('half written')

    def manifest(self, path):
        return json.loads((path / 'MANIFEST.json').read_text())


class CreateBackup(BackupCase):
    def test_holds_state_and_manifest_and_nothing_excluded(self):
        made = backup.create_backup()
        self.assertEqual(made.parent, self.root / 'backups')
        self.assertRegex(made.name, r'^\d{8}T\d{6}Z$')
        files = {p.relative_to(made).as_posix() for p in made.rglob('*') if p.is_file()}
        expected = {IDENTITY, SEMANTIC, EPISODES, 'operator_stop.json', 'hive_config.json', 'audit.jsonl'}
        self.assertEqual(files, expected | {'MANIFEST.json'})
        manifest = self.manifest(made)
        self.assertEqual({entry['path'] for entry in manifest['files']}, expected)
        self.assertEqual(set(manifest['excluded']), {*SECRETS, 'browser_profile', 'watch'})
        for path in made.rglob('*'):
            if path.is_file():
                self.assertNotIn(b'TOP-SECRET', path.read_bytes(), path)

    def test_private_modes_even_with_an_open_umask(self):
        self.addCleanup(os.umask, os.umask(0))
        made = backup.create_backup()
        for path in [made.parent, made, *made.rglob('*')]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600, path)

    def test_a_backup_does_not_contain_earlier_backups(self):
        backup.create_backup(self.root / 'backups' / 'first')
        second = backup.create_backup(self.root / 'backups' / 'second')
        self.assertFalse((second / 'backups').exists())

    def test_refuses_a_used_destination_or_one_inside_the_state(self):
        made = backup.create_backup()
        with self.assertRaises(FileExistsError):
            backup.create_backup(made)
        with self.assertRaises(ValueError):
            backup.create_backup(self.root / 'state' / 'copy')
        self.assertFalse((self.root / 'state' / 'copy').exists())

    def test_symlinks_are_not_followed(self):
        (self.root / 'state/sarah/leak').symlink_to(self.root / 'hive_secret')
        made = backup.create_backup()
        self.assertFalse(os.path.lexists(made / 'state/sarah/leak'))
        self.assertIn('state/sarah/leak', self.manifest(made)['excluded'])

    def test_open_write_transaction_leaves_committed_rows_only(self):
        committed = rows(self.root / SEMANTIC, 'facts')
        with closing(sqlite3.connect(self.root / SEMANTIC)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            writer.execute("UPDATE facts SET value = 'uncommitted'")
            made = backup.create_backup()
            writer.rollback()
        self.assertEqual(backup.verify_backup(made), [])
        self.assertEqual(rows(made / SEMANTIC, 'facts'), committed)


class VerifyBackup(BackupCase):
    def setUp(self):
        super().setUp()
        self.made = backup.create_backup()
        self.assertEqual(backup.verify_backup(self.made), [])

    def test_changed_byte(self):
        path = self.made / IDENTITY
        path.write_bytes(path.read_bytes().replace(b'Sarah', b'Sarab'))
        self.assertEqual(backup.verify_backup(self.made), [f'hash mismatch: {IDENTITY}'])

    def test_deleted_file(self):
        (self.made / EPISODES).unlink()
        self.assertEqual(backup.verify_backup(self.made), [f'missing file: {EPISODES}'])

    def test_added_file(self):
        (self.made / 'state/sarah/planted.json').write_text('{}')
        self.assertEqual(backup.verify_backup(self.made), ['extra file: state/sarah/planted.json'])

    def test_damaged_database_with_a_matching_hash(self):
        damaged = b'not a database' * 100
        (self.made / SEMANTIC).write_bytes(damaged)
        manifest = self.manifest(self.made)
        for entry in manifest['files']:
            if entry['path'] == SEMANTIC:
                entry.update(bytes=len(damaged), sha256=hashlib.sha256(damaged).hexdigest())
        (self.made / 'MANIFEST.json').write_text(json.dumps(manifest))
        [problem] = backup.verify_backup(self.made)
        self.assertTrue(problem.startswith(f'integrity check failed: {SEMANTIC}'), problem)

    def test_manifest_cannot_point_outside_the_state(self):
        manifest = self.manifest(self.made)
        manifest['files'].append({'path': 'state/../../hive_secret', 'bytes': 1, 'sha256': ''})
        (self.made / 'MANIFEST.json').write_text(json.dumps(manifest))
        self.assertEqual(backup.verify_backup(self.made),
                         ['unexpected path: state/../../hive_secret'])

    def test_missing_manifest(self):
        (self.made / 'MANIFEST.json').unlink()
        [problem] = backup.verify_backup(self.made)
        self.assertTrue(problem.startswith('unreadable manifest'), problem)


class RestoreBackup(BackupCase):
    def setUp(self):
        super().setUp()
        self.facts = rows(self.root / SEMANTIC, 'facts')
        self.episodes = rows(self.root / EPISODES, 'episodes')
        self.made = backup.create_backup()
        SemanticMemoryStore('sarah').add_fact('tea', 'now prefers coffee')
        EpisodicMemoryStore('sarah').record('observation', 'something later')
        operator_stop.stop('later stop')

    def ctl(self, *argv, daemon=STOPPED):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out), \
                patch.object(sarah_ctl, '_daemon_status', return_value=daemon), \
                patch('sys.argv', ['sarah_ctl', *argv]):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def assertUntouched(self, run):
        before = snapshot(self.root)
        run()
        self.assertEqual(snapshot(self.root), before)

    def test_restores_the_rows_and_keeps_the_previous_state(self):
        later = rows(self.root / SEMANTIC, 'facts')
        now = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
        aside = backup.restore_backup(self.made, now=now)
        self.assertEqual(aside, self.root / 'state.before-restore-20260102T030405Z')
        self.assertEqual(rows(self.root / SEMANTIC, 'facts'), self.facts)
        self.assertEqual(rows(self.root / EPISODES, 'episodes'), self.episodes)
        self.assertEqual(rows(aside / 'sarah/semantic_memory.sqlite', 'facts'), later)
        self.assertEqual(operator_stop.current()['reason'], 'maintenance')
        old_stop = self.root / 'operator_stop.json.before-restore-20260102T030405Z'
        self.assertIn('later stop', old_stop.read_text())
        self.assertEqual((self.root / 'hive_secret').read_text(), 'TOP-SECRET')
        self.assertFalse(list(self.root.glob('state.restoring-*')))
        for path in [self.root / 'state', *(self.root / 'state').rglob('*')]:
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600, path)

    def test_a_backup_without_a_stop_record_leaves_the_stop_in_place(self):
        operator_stop.resume()
        made = backup.create_backup(self.home / 'unstopped')
        operator_stop.stop('still stopped')
        backup.restore_backup(made)
        self.assertEqual(operator_stop.current()['reason'], 'still stopped')

    def test_refuses_a_bad_backup(self):
        (self.made / IDENTITY).write_text('{}')

        def run():
            with self.assertRaisesRegex(ValueError, 'hash mismatch'):
                backup.restore_backup(self.made)
            code, out = self.ctl('restore', str(self.made), '--yes')
            self.assertEqual(code, 1)
            self.assertIn('hash mismatch', out)

        self.assertUntouched(run)

    def test_command_refuses_while_the_daemon_runs(self):
        def run():
            code, out = self.ctl('restore', str(self.made), '--yes', daemon=RUNNING)
            self.assertEqual(code, 1)
            self.assertIn('stop the daemon first', out)

        self.assertUntouched(run)

    def test_command_without_yes_changes_nothing(self):
        def run():
            code, out = self.ctl('restore', str(self.made))
            self.assertEqual(code, 1)
            self.assertIn('Nothing was changed', out)

        self.assertUntouched(run)

    def test_commands_back_up_verify_and_restore(self):
        target = self.home / 'out'
        self.assertEqual(self.ctl('backup', '--to', str(target)),
                         (0, f'Backed up 6 file(s) to {target}\n'))
        self.assertEqual(self.ctl('verify-backup', str(target)), (0, 'OK\n'))
        code, out = self.ctl('restore', str(self.made), '--yes')
        self.assertEqual(code, 0)
        self.assertIn(str(self.root / 'state.before-restore-'), out)
        self.assertEqual(rows(self.root / SEMANTIC, 'facts'), self.facts)
        (target / IDENTITY).unlink()
        self.assertEqual(self.ctl('verify-backup', str(target)),
                         (1, f'missing file: {IDENTITY}\n'))


if __name__ == '__main__':
    unittest.main()
