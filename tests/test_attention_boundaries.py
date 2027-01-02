# DO NOT MODIFY WITHOUT OWNER APPROVAL
import json
from unittest.mock import patch

from modules.memory import episodic_memory, local_mark, semantic_memory
from modules.mind import keep, musing
from test_her_mind import OWNER, Talking, Voice


class Attention(Talking):
    def test_translator_cannot_make_a_neutral_exchange_a_milestone(self):
        model = Voice(json.dumps({'said': [{'kind': 'his good news'}]}), 'Amazing!')
        self.say('The pebble looks smooth.', model)
        self.assertTrue(any(p.startswith('You translate') for p in model.prompts))
        self.assertEqual(keep.moments(episodic_memory.get_episodic_store('sarah')), [])

    def test_observing_something_is_not_the_same_as_a_receipt_or_a_claim(self):
        events = episodic_memory.get_episodic_store('sarah')
        for kind, source, provenance in [('observation', 'runtime', 'tool_evidence'), ('task', 'tool', 'tool_evidence'),
                                         ('observation', 'runtime', 'user_stated')]:
            events.record(kind, f'Caravel {provenance} {kind}', source, person_id=OWNER, source_kind=provenance)
        rows = keep.remembers('sarah', 'Caravel')
        self.assertEqual(len(rows), 3)
        self.assertEqual({row.source.split('; ')[-1] for row in rows},
                         {'direct observation', 'tool receipt', 'he said so'})

    def test_related_event_prefers_focus_without_seeding_a_new_topic(self):
        facts = semantic_memory.get_semantic_store('sarah')
        events = episodic_memory.get_episodic_store('sarah')
        for word in ('amber', 'onyx'):
            facts.add_fact(word, f'Beacon is linked to {word}.', source_kind='tool_evidence')
            events.record('task', f'Discovered {word}.', source_kind='tool_evidence')
        for word in ('amber', 'onyx'):
            seen = keep.remembers('sarah', 'Beacon', focus={word})
            self.assertEqual([r.text for r in seen if r.id], [f'Discovered {word}.'])
            self.assertEqual(keep.remembers('sarah', 'lunch', focus={word}), [])

    def test_private_idle_review_no_repetition_or_copy_of_words(self):
        store = semantic_memory.get_semantic_store('sarah')
        with local_mark.scope(True, True):
            for index, value in enumerate(('Viola is in the pouch.', 'The pouch is in the case.')):
                store.add_fact(str(index), value, source_kind='tool_evidence')
        with patch('modules.mind.subjects.all_of', return_value=[]):
            self.assertIsNone(musing.muse('sarah', self.agent.soul.mental_state, False))
            with local_mark.scope(True) as scope:
                result = musing.muse('sarah', self.agent.soul.mental_state, True)
                self.assertTrue(scope.marked)
                self.assertTrue(result.turned['local_only'])
                self.assertNotIn('viola', str(result).casefold())
                self.assertIsNone(musing.muse('sarah', self.agent.soul.mental_state, True))
