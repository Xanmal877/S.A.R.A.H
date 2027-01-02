# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Use real, disposable stores. Check the supporting records as well as the answer."""
import asyncio
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from modules.memory import episodic_memory, local_mark, semantic_memory
from modules.mind import alone, keep
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID as OWNER


class Connections(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'SARAH_STATE_DIR': root}))
        self.enterContext(patch.dict(semantic_memory._semantic_stores, clear=True))
        self.enterContext(patch.dict(episodic_memory._episodic_stores, clear=True))
        self.store = semantic_memory.get_semantic_store('sarah')
        self.events = episodic_memory.get_episodic_store('sarah')

    def fact(self, key, text, source='tool_evidence', person=OWNER, certainty=0.9, **kwargs):
        number = self.store.add_fact(key, text, person_id=person, source_kind=source, confidence=certainty, **kwargs)
        self.assertIsNotNone(number)
        return f'f{number}'

    def proof(self, query, rule):
        memories = keep.remembers('sarah', query)
        self.assertLessEqual(len(memories), 4)
        found = [r.finding for r in memories if getattr(r, 'finding', None) and r.finding.rule == rule]
        self.assertEqual(len(found), 1, memories)
        return found[0]

    def test_association_survives_reopening_but_not_forgetting(self):
        a = self.fact('transport', 'Zephyr is linked to the skiff.')
        b = self.fact('berth', 'The skiff is in the boathouse.')
        event = self.events.record('conversation', 'The boathouse flooded at dusk.', person_id=OWNER,
                                   source_kind='user_stated')
        semantic_memory._semantic_stores.clear()
        episodic_memory._episodic_stores.clear()
        proof = self.proof('Zephyr', 'association')
        self.assertEqual((proof.refs, proof.episode['id']), ((a, b), event))
        self.assertIn('flooded', str(keep.remembers('sarah', 'Zephyr')))
        self.store.forget_fact(int(b[1:]), 'remove bridge')
        self.assertNotIn('flooded', str(keep.remembers('sarah', 'Zephyr')))

    def test_fit_needs_the_wearer_and_a_shared_site(self):
        self.assertFalse(keep.remembers('sarah', 'hat'))
        self.fact('other', 'Lina has cat ears.')
        self.assertFalse(keep.remembers('sarah', 'hat'))
        ear = self.fact('body', 'Sarah has cat ears.', 'user_stated')
        fit = self.proof('Could you wear a hat?', 'fit')
        self.assertEqual([e.verb for e in fit.evidence], ['worn_on', 'on', 'is_a', 'has'])
        self.assertEqual(fit.refs[-1], ear)
        self.assertIn('cat ears', fit.text)
        self.assertIn('If', fit.text)
        self.assertFalse(keep.remembers('sarah', 'glove'))
        self.store.forget_fact(int(ear[1:]), 'no longer available')
        self.assertFalse(keep.remembers('sarah', 'hat'))

    def test_novel_fit_is_not_a_hat_response(self):
        refs = [self.fact('garb', 'Nival is worn on the wrist.'), self.fact('where', 'Fins are on the wrist.'),
                self.fact('whose', 'Sarah has fins.')]
        fit = self.proof('Nival', 'fit')
        self.assertEqual(list(fit.refs), refs)
        self.assertIn('fins', fit.text)
        self.fact('where', 'Fins are on the ankle.')
        self.assertNotIn('fins', str(keep.remembers('sarah', 'Nival')))

    def test_history_and_repeated_claims_are_not_observations(self):
        past = self.events.record('conversation', 'The compass is in the locker.', person_id=OWNER,
                                  source_kind='user_stated')
        before = self.events.get_by_id(past)
        self.fact('site', 'The locker is in the workshop.')
        self.assertNotIn('workshop', str(keep.remembers('sarah', 'compass')))
        self.fact('heard', 'The compass is in the locker.', 'user_stated')
        claim = self.proof('compass', 'containment')
        for n in range(4):
            self.fact(f'repeat {n}', 'The compass is in the locker.', 'user_stated')
        self.assertEqual(self.proof('compass', 'containment').confidence, claim.confidence)
        seen = self.events.record('observation', 'The compass is in the locker.', source='runtime',
                                  source_kind='tool_evidence', person_id=OWNER, confidence=0.95)
        supported = self.proof('compass', 'containment')
        self.assertGreater(supported.confidence, claim.confidence)
        self.assertIn(f'e{seen}', supported.refs)
        self.assertIn('observation', {e.source for e in supported.evidence})
        self.fact('site', 'The locker is in the depot.')
        self.assertIn('depot', self.proof('compass', 'containment').text)
        self.assertEqual(before, self.events.get_by_id(past))

    def test_conflict_blocks_propagation_and_revision_restores_it(self):
        first = self.fact('report', 'Amber is in the cabinet.', 'user_stated')
        other = self.fact('reading', 'Amber is in the drawer.')
        self.fact('place', 'The cabinet is in the cellar.')
        conflict = self.proof('Amber', 'conflict')
        self.assertEqual(set(conflict.refs), {first, other})
        self.assertEqual(conflict.confidence, 0)
        self.assertNotIn('cellar', str(keep.remembers('sarah', 'Amber')))
        self.fact('reading', 'Amber is in the cabinet.')
        self.assertIn('cellar', self.proof('Amber', 'containment').text)

    def test_causal_possibility_is_directional_and_inheritance_is_not_reversed(self):
        a = self.fact('one', 'Sleet causes icing.')
        b = self.fact('two', 'Icing causes outages.')
        possible = self.proof('sleet', 'possible cause')
        self.assertEqual(possible.refs, (a, b))
        self.assertIn('could', possible.text)
        self.assertNotIn('sleet', str(keep.remembers('sarah', 'outages')).lower())
        self.fact('family', 'Juniper is a glider.')
        self.fact('build', 'A glider is made of balsa.')
        self.assertIn('balsa', self.proof('Juniper', 'inheritance').text)
        self.assertNotIn('Juniper', str(keep.remembers('sarah', 'balsa')))

    def test_untrusted_text_is_not_world_knowledge(self):
        for i, (source, value) in enumerate([('generated', 'Sarah has cat ears.'), ('inferred', 'Sarah has cat ears.'),
                                             ('user_stated', 'Sarah has no cat ears.'),
                                             ('user_stated', 'Maybe Sarah has cat ears.'),
                                             ('user_stated', 'Sarah has cat ears?')]):
            self.fact(f'row {i}', value, source)
        self.assertEqual(keep.remembers('sarah', 'hat'), [])

    def test_private_and_project_edges_do_not_cross_scopes(self):
        self.fact('person', 'Sarah has cat ears.', person='discord:1')
        self.fact('project', 'Sarah has cat ears.', project='azalea')
        self.assertFalse(keep.remembers('sarah', 'hat'))
        self.assertIn('cat ears', self.proof('azalea hat', 'fit').text)
        with local_mark.scope(True, True):
            self.fact('local', 'Sarah has cat ears.')
        with local_mark.scope(False):
            self.assertEqual(keep.remembers('sarah', 'hat'), [])
        with local_mark.scope(True) as scope:
            self.proof('hat', 'fit')
            self.assertTrue(scope.marked)
        self.assertEqual(keep.remembers('tama', 'hat'), [])

    def test_idle_reassessment_and_nightly_consolidation_without_a_model(self):
        self.fact('entry', 'Citrine is in the safe.')
        self.fact('site', 'The safe is in the vault.')
        hands = SimpleNamespace(tools_run=[], local=True, read_local_only=False)
        want = alone.Want(SimpleNamespace(kind='free'), None)
        agent = SimpleNamespace(character_id='sarah')

        def review():
            return asyncio.run(asyncio.wait_for(alone.round(agent, want, hands), timeout=5))

        first = review()
        self.assertIsNotNone(first.turned)
        self.assertEqual(first.turned['evidence'], ['f1', 'f2'])
        self.assertGreater(first.turned['confidence'], 0)
        self.assertIsNone(review().turned)
        self.fact('alternative', 'Citrine is in the cupboard.', 'user_stated')
        self.assertEqual(review().turned['take'], 'open')
        self.fact('alternative', 'Citrine is in the safe.', 'user_stated')
        revised = review().turned
        self.assertEqual(revised['take'], 'tentative')
        self.assertIn('f4', revised['evidence'])
        self.assertNotIn('citrine', str(revised).casefold())
        day = datetime(2026, 4, 2, 8)
        for hour, verb in enumerate(('fixed', 'repaired')):
            keep.after({'text': f'I {verb} the garden bridge', 'heard': [{'kind': 'his good news'}],
                        'time': (day + timedelta(hours=hour * 3)).timestamp()})
        self.assertEqual(keep.consolidate('sarah', day + timedelta(days=1)), 1)
        self.assertEqual(hands.tools_run, [])

    def test_recognized_small_talk_does_not_pull_even_matching_stored_words(self):
        self.fact('hello', 'Hello is linked to moss.')
        self.events.record('task', 'Moss at the fence', source_kind='tool_evidence')
        for phrase in ('Hello!', 'Good morning', 'Hello Sarah'):
            self.assertEqual(keep.remembers('sarah', [{'kind': 'greeting'}], phrase), [])

    def test_cycle_and_long_chain_stop_within_budget(self):
        for n in range(9):
            self.fact(str(n), f'Bin{n} is in bin{(n+1)%9}.')
        self.events.record('task', 'Bin7 held a telescope.', source_kind='tool_evidence')
        proof = self.proof('bin0', 'containment')
        self.assertLessEqual(len(proof.refs), 5)
        self.assertNotIn('telescope', str(keep.remembers('sarah', 'bin0')))
