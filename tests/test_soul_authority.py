import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from modules.context import assemble_character_context
from modules.soul.identity_state import (
    _clear_identity_state_cache, active_character_id, active_person_id, get_identity_state,
)
from modules.soul.soul import Soul


class SoulAuthorityTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, SARAH_STATE_DIR=temp.name, HOME=str(self.root / 'other-home'))
        env.start()
        self.addCleanup(env.stop)
        _clear_identity_state_cache()
        self.addCleanup(_clear_identity_state_cache)
        self.addCleanup(active_character_id.reset, active_character_id.set('audit'))
        self.addCleanup(active_person_id.reset, active_person_id.set(None))
        self.path = self.root / 'state' / 'audit' / 'identity_state.json'
        self.path.parent.mkdir(parents=True)

    def child(self, source, *args):
        return subprocess.check_output([sys.executable, '-B', '-c', source, *args], timeout=8, text=True)

    def test_existing_soul_reads_other_process_write_and_preserves_it(self):
        soul = Soul(character_id='audit')
        soul.identity.add_interest('first')
        self.child('from modules.soul.identity_state import get_identity_state; '
                   'get_identity_state("audit").add_interest("second")')
        self.assertEqual(soul.identity.to_dict()['interests'], ['first', 'second'])
        soul.identity.add_dislike('third')
        state = json.loads(self.path.read_text())
        self.assertEqual(state['interests'], ['first', 'second'])
        self.assertEqual(state['dislikes'], ['third'])
        self.assertEqual(state['revision'], 3)

    def test_concurrent_writers_share_revision_without_merging_characters(self):
        code = ('from modules.soul.identity_state import get_identity_state; import sys; '
                's=get_identity_state(sys.argv[1]); s.to_dict(); print("ready", flush=True); '
                'input(); [s.add_interest(sys.argv[2]+str(i)) for i in range(6)]')
        clients = [subprocess.Popen([sys.executable, '-Bu', '-c', code, cid, prefix],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                   for cid, prefix in [('audit', 'a'), ('audit', 'b'), ('other', 'c')]]
        try:
            import select
            for proc in clients:
                self.assertTrue(select.select([proc.stdout], [], [], 5)[0])
                self.assertEqual(proc.stdout.readline().strip(), 'ready')
            for proc in clients:
                proc.stdin.write('\n')
                proc.stdin.flush()
            for proc in clients:
                self.assertEqual(proc.wait(timeout=8), 0)
        finally:
            for proc in clients:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2)
                proc.stdin.close()
                proc.stdout.close()
        result = get_identity_state('audit').to_dict()
        self.assertEqual(result['revision'], 12)
        self.assertEqual(set(result['interests']), {p+str(i) for p in 'ab' for i in range(6)})
        self.assertEqual(get_identity_state('other').to_dict()['interests'], ['c'+str(i) for i in range(6)])

    def test_legacy_and_failed_writes_preserve_data(self):
        self.path.write_text(json.dumps({'interests': ['legacy'], 'unknown': {'keep': True}}))
        add_interest = get_identity_state('audit').add_interest
        before = self.path.read_bytes()
        with patch('os.replace', side_effect=OSError('fixture write failure')):
            with self.assertRaises(OSError):
                add_interest('should fail')
        self.assertEqual(self.path.read_bytes(), before)
        add_interest('new')
        add_interest('new')
        state = json.loads(self.path.read_text())
        self.assertEqual(state['revision'], 1)
        self.assertEqual(state['interests'], ['legacy', 'new'])
        self.assertEqual(state['unknown'], {'keep': True})
        for raw in ['{broken', '{"schema_version": 999, "revision": 7}', '{"interests": "invalid"}']:
            self.path.write_text(raw)
            with self.assertRaises(ValueError):
                add_interest('must not overwrite')
            self.assertEqual(self.path.read_text(), raw)

    def test_full_context_reads_one_bounded_goal_view(self):
        self.path.write_text(json.dumps({'goals': [{'goal': 'legacy fixture goal', 'status': 'active'}] * 266}))
        agent = SimpleNamespace(character_id='audit', soul=Soul(character_id='audit'), currentTask='check fixture')
        for subject in [None, agent]:
            ctx = assemble_character_context(subject)
            self.assertEqual(ctx.count('legacy fixture goal'), 1)
        from modules.soul.goals import get_goal_store
        self.assertIsNotNone(get_goal_store('audit').create_goal('explicit fixture goal'))
        for subject in [None, agent]:
            ctx = assemble_character_context(subject)
            self.assertNotIn('legacy fixture goal', ctx)
            self.assertEqual(ctx.count('explicit fixture goal'), 1)

    def test_prompt_uses_one_character_for_all_memory_sections(self):
        from modules.memory.episodic_memory import get_episodic_store
        from modules.memory.semantic_memory import get_semantic_store
        from modules.soul.person_profiles import get_person_profile_store

        self.addCleanup(active_character_id.reset, active_character_id.set('scope-other'))
        self.addCleanup(active_person_id.reset, active_person_id.set('fixture-caller'))
        for cid in ['scope-current', 'scope-other']:
            get_identity_state(cid).add_interest(f'{cid}-interest')
            get_episodic_store(cid).record('note', f'{cid}-episode', person_id='fixture-caller')
            get_semantic_store(cid).add_fact('fixture', f'{cid}-fact', person_id='fixture-caller')
            get_person_profile_store(cid).upsert_profile('fixture-caller', f'{cid}-person')
        agent = SimpleNamespace(character_id='scope-current', soul=Soul(character_id='scope-current'))
        ctx = assemble_character_context(agent)
        for section in ['interest', 'episode', 'fact', 'person']:
            self.assertIn(f'scope-current-{section}', ctx)
            self.assertNotIn(f'scope-other-{section}', ctx)
        self.assertEqual(active_character_id.get(), 'scope-other')

    def test_legacy_cleanup_keeps_distinct_and_completed_goals(self):
        repeated = {'goal': 'Ship phase 1', 'status': 'active'}
        distinct = {'goal': 'Keep this separate', 'status': 'active'}
        completed = {'goal': 'Ship phase 1', 'status': 'done'}
        before = json.dumps({'goals': [repeated, distinct, repeated, completed], 'interests': ['keep']})
        self.path.write_text(before)
        script = Path(__file__).resolve().parents[1] / 'scripts' / 'migrate_legacy_goals.py'
        command = [sys.executable, '-B', str(script), '--character', 'audit']
        subprocess.run(command + ['--dry-run'], timeout=8, check=True, capture_output=True)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.assertEqual(self.path.read_text(), before)
        subprocess.run(command, timeout=8, check=True, capture_output=True)
        state = json.loads(self.path.read_text())
        self.assertEqual(state['goals'], [repeated, distinct, completed])
        self.assertEqual(state['interests'], ['keep'])
        backup, = self.path.parent.glob('identity_state.json.pre-goal-migration-*')
        self.assertEqual(backup.read_text(), before)
        archive = self.path.with_name('goals_legacy_archive.json')
        self.assertEqual(json.loads(archive.read_text())['goals'], [repeated])
        goals = self.path.with_name('goals.json')
        self.assertEqual(len(json.loads(goals.read_text())['goals']), 1)
        files = {p.name: p.read_bytes() for p in self.path.parent.iterdir()}
        subprocess.run(command, timeout=8, check=True, capture_output=True)
        self.assertEqual({p.name: p.read_bytes() for p in self.path.parent.iterdir()}, files)

    def test_mental_save_honors_the_same_state_root(self):
        from modules.soul.persistence import load_mental_state, save_mental_state
        save_mental_state(Soul(character_id='audit').mental_state, 'audit')
        saved = self.root / 'state' / 'audit' / 'mental_state.json'
        self.assertEqual(load_mental_state('audit'), json.loads(saved.read_text()))
        self.assertFalse((self.root / 'other-home' / '.sarah').exists())
        self.assertEqual(load_mental_state('other'), {})
