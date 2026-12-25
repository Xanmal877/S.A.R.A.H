from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import sarah_ctl
from modules import backup
from modules.memory.conversation import record_turn
from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.json_file_store import edit_json
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.goals.goals import GoalStore
from modules.soul.person_profiles.person_profile import PersonProfileStore
from modules.soul.reflection_log.reflection_log import ReflectionLogStore

STATE = 'state/sarah/'


def fingerprint(root):
    return {p.relative_to(root).as_posix(): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in root.rglob('*') if p.is_file()}


class DrillCase(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, self.root = home, home / '.sarah'
        self.enterContext(patch.dict(os.environ, {'HOME': str(home),
                                                  'SARAH_STATE_DIR': str(self.root)}))
        GoalStore('sarah').create_goal('water the plants')
        ActionProposalStore('sarah').propose('run_command', {'command': 'ls'}, rationale='look')
        journal = ReflectionLogStore('sarah')
        for content in ('first thought', 'second thought'):
            journal.append(kind='autonomous', content=content)
        with edit_json(self.root / STATE / 'identity_state.json', {}) as identity:
            identity['interests'] = ['tea']
        with edit_json(self.root / STATE / 'mental_state.json', {}) as mood:
            mood['needs'] = {}
        record_turn('sarah', 'person-1', 'hello', 'hi')
        PersonProfileStore('sarah').upsert_profile('person-1', 'Robin')
        EpisodicMemoryStore('sarah').record('observation', 'the kettle boiled')
        facts = SemanticMemoryStore('sarah')
        for value in ('likes black tea', 'likes green tea'):
            facts.assert_fact('tea', value)

    def drill(self, made):
        out = io.StringIO()
        with patch.object(sys, 'argv', ['sarah_ctl', 'verify-backup', str(made), '--drill']), \
                redirect_stdout(out), redirect_stderr(out):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def rewrite(self, made, name, text):
        """Change a backed-up file and its manifest entry, so verification still passes."""
        (made / name).write_text(text)
        manifest = json.loads((made / 'MANIFEST.json').read_text())
        entry = next(e for e in manifest['files'] if e['path'] == name)
        entry.update(bytes=(made / name).stat().st_size,
                     sha256=hashlib.sha256((made / name).read_bytes()).hexdigest())
        (made / 'MANIFEST.json').write_text(json.dumps(manifest))
        self.assertEqual(backup.verify_backup(made), [])


class Drill(DrillCase):
    def test_passes_prints_counts_and_leaves_the_live_root_alone(self):
        made = backup.create_backup()
        before = fingerprint(self.root)
        code, out = self.drill(made)
        self.assertEqual(code, 0, out)
        for line in ('goals: 1', 'action proposals: 1', 'reflection journal: 2', 'identity state: 1',
                     'mental state: 1', 'conversations: 1', 'person profiles: 1', 'episodes: 1',
                     'facts: 1 active, 1 history', 'saved memory: 0', 'change history: 0'):
            self.assertIn(f'sarah {line}\n', out)
        self.assertIn('Restore drill: PASS', out)
        self.assertEqual(fingerprint(self.root), before)
        self.assertEqual(list(self.root.rglob('.drill-*')), [])

    def test_unloadable_content_fails_and_changes_nothing_live(self):
        stores = {'goals': 'goals', 'action_proposals': 'action proposals',
                  'reflection_log': 'reflection journal', 'identity_state': 'identity state',
                  'conversations': 'conversations', 'person_profiles': 'person profiles'}
        cases = [(f'{stem}.json', label, text) for stem, label in stores.items()
                 for text in ('{broken', '{"version": 99, "schema_version": 99}')]
        cases.append(('mental_state.json', 'mental state', '{broken'))
        for number, (name, label, text) in enumerate(cases):
            with self.subTest(name=name, text=text):
                made = backup.create_backup(self.home / f'copy-{number}')
                self.rewrite(made, STATE + name, text)
                before = fingerprint(self.root)
                code, out = self.drill(made)
                self.assertEqual(code, 1, out)
                self.assertIn(f'sarah {label}: FAILED', out)
                self.assertIn('Restore drill: FAIL', out)
                self.assertEqual(fingerprint(self.root), before)
                self.assertEqual(list(self.root.rglob('.drill-*')), [])

    def test_the_scratch_copy_is_private_and_removed_on_error(self):
        made = backup.create_backup()
        with self.assertRaises(RuntimeError):
            with backup.scratch_restore(made) as scratch:
                self.assertEqual(scratch.parent, self.root / 'backups')
                self.assertEqual(scratch.stat().st_mode & 0o777, 0o700)
                raise RuntimeError('boom')
        self.assertFalse(scratch.exists())


class FailedBackup(DrillCase):
    def fail_second_copy(self, destination):
        real, calls = backup._copy, []

        def copy(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise OSError('disk full')
            real(source, target)

        before = fingerprint(self.root)
        with patch.object(backup, '_copy', copy), self.assertRaises(OSError):
            backup.create_backup(destination)
        self.assertEqual(len(calls), 2)
        self.assertEqual(fingerprint(self.root), before)

    def test_removes_the_directory_it_made(self):
        destination = self.home / 'new'
        self.fail_second_copy(destination)
        self.assertFalse(destination.exists())

    def test_empties_but_keeps_a_directory_that_was_already_there(self):
        destination = self.home / 'empty'
        destination.mkdir()
        self.fail_second_copy(destination)
        self.assertEqual(list(destination.iterdir()), [])


if __name__ == '__main__':
    unittest.main()
