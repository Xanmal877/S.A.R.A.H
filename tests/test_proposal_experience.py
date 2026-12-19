import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.memory.episodic_memory import get_episodic_store, _clear_episodic_store_cache
from modules.soul.action_proposals import ActionProposalStore
from modules.soul.experience.outcome_interpreter import interpret_outcome
from modules.soul.goals import get_goal_store, _clear_goal_store_cache
from modules.soul.identity_state.identity_state import IdentityState, active_character_id, active_person_id
from modules.soul.reflection_log import get_reflection_log_store, _clear_reflection_log_store_cache


class ProposalExperience(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root, HOME=root))
        for clear in (_clear_goal_store_cache, _clear_episodic_store_cache, _clear_reflection_log_store_cache):
            clear()
            self.addCleanup(clear)
        for var, value in ((active_person_id, None), (active_character_id, 'sarah')):
            self.addCleanup(var.reset, var.set(value))
        self.store = ActionProposalStore('tama')
        self.args = {'interest': 'fixture-only-interest'}
        self.episodes = get_episodic_store('tama')
        self.first = self.episodes.record('observation', 'fixture', person_id='local:a')
        self.assertIsNotNone(self.first)
        self.goals = get_goal_store('tama')
        self.gid = self.goals.create_goal('fixture', person_id='local:a', linked_episode_ids=[self.first])
        self.pid = self.store.propose('add_interest', self.args, goal_id=self.gid, person_id='local:a')

    def ctl(self, command, expected):
        script = Path(__file__).resolve().parents[1] / 'sarah_ctl.py'
        result = subprocess.run([sys.executable, '-B', str(script), '-c', 'tama', command, self.pid],
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, expected, result.stderr)

    def test_operator_round_trip_preserves_evidence_and_scope(self):
        self.ctl('run', 1)
        self.ctl('approve', 0)
        self.assertFalse(Path(IdentityState(character_id='tama').storage_path).exists())
        self.ctl('run', 0)
        self.ctl('run', 1)
        saved = IdentityState(character_id='tama').to_dict(require_persisted=True)
        self.assertEqual((saved['revision'], saved['interests']), (1, [self.args['interest']]))
        self.assertFalse(Path(IdentityState(character_id='sarah').storage_path).exists())
        journal = get_reflection_log_store('tama').list()
        self.assertEqual([e['proposal_id'] for e in journal], [self.pid])
        _clear_goal_store_cache()
        links = get_goal_store('tama').get_goal(self.gid)['linked_episode_ids']
        self.assertEqual(len(links), 2)
        self.assertEqual(links[0], self.first)
        event = self.episodes.get_by_id(links[1])
        self.assertEqual(event['person_id'], 'local:a')
        self.assertEqual(event['metadata']['proposal_id'], self.pid)
        self.assertNotIn(self.args['interest'], event['content'])
        self.assertEqual(self.episodes.retrieve(person_id='local:b'), [])

    def test_explicit_character_beats_ambient_context_and_receipt_is_final(self):
        self.store.approve(self.pid)
        self.store.validate_and_consume(self.pid, 'add_interest', self.args)
        self.store.record_outcome(self.pid, 'ok', True)
        self.assertEqual(get_episodic_store('sarah').count(), 0)
        self.assertEqual(self.episodes.count(), 2)
        self.assertIsNone(self.store.record_outcome(self.pid, 'late', False))
        self.assertEqual(self.store.get(self.pid)['outcome'], 'ok')
        self.assertEqual(self.episodes.count(), 2)

    def test_empty_result_is_final_and_wrong_character_cannot_reflect(self):
        self.store.approve(self.pid)
        self.store.validate_and_consume(self.pid, 'add_interest', self.args)
        receipt = self.store.record_outcome(self.pid, '', True)
        self.assertIsNone(ActionProposalStore('tama').record_outcome(self.pid, 'late', False))
        self.assertFalse(interpret_outcome(receipt, character_id='sarah')['journaled'])
        self.assertTrue(interpret_outcome(receipt)['journaled'])
        self.assertEqual(get_reflection_log_store('tama').count(), 1)
        self.assertEqual(get_reflection_log_store('sarah').count(), 0)

    def test_consumption_alone_is_not_a_successful_experience(self):
        self.store.approve(self.pid)
        spent = self.store.validate_and_consume(self.pid, 'add_interest', self.args)
        self.assertNotIn('error', spent)
        restarted = ActionProposalStore('tama')
        receipt = restarted.get(self.pid)
        self.assertFalse(interpret_outcome(receipt, character_id='tama')['journaled'])
        self.assertEqual(get_reflection_log_store('tama').count(), 0)
        self.assertIn('error', restarted.validate_and_consume(self.pid, 'add_interest', self.args))

    def test_unspent_proposal_cannot_generate_experience(self):
        self.assertIsNone(self.store.record_outcome(self.pid, 'invented', True))
        self.assertEqual(self.episodes.count(), 1)

    def test_another_persons_goal_is_not_updated_or_linked(self):
        pid = self.store.propose('add_interest', self.args, goal_id=self.gid, person_id='local:b')
        self.store.approve(pid)
        self.store.validate_and_consume(pid, 'add_interest', self.args)
        outcome = self.store.record_outcome(pid, 'error', False)
        interpret_outcome(outcome, character_id='tama')
        goal = self.goals.get_goal(self.gid)
        self.assertEqual(goal['status'], 'proposed')
        self.assertEqual(goal['linked_episode_ids'], [self.first])
        self.assertEqual(self.episodes.count(), 1)
