# DO NOT MODIFY WITHOUT OWNER APPROVAL
import json
from datetime import date, timedelta

from modules.memory import semantic_memory
from modules.mind import decide, ears
from test_her_mind import OWNER, Talking, Voice


class Boundaries(Talking):
    def test_the_same_favour_is_one_choice_per_day_not_per_spelling(self):
        choices = set()
        for delta in range(32):
            day = (date(2026, 5, 1) + timedelta(days=delta)).isoformat()
            heard = [ears.Heard('silly favour')]
            forms = ('tell me a joke', 'Tell me a joke.', 'TELL ME A JOKE!')
            answers = [decide.answer(self.agent.soul.mental_state, heard, decide.World(day=day, text=s))
                       for s in forms]
            self.assertEqual(answers, [answers[0]] * len(forms))
            choices.add(answers[0].stance)
        self.assertEqual(choices, {'no', 'grudging'})

    def test_a_valid_but_wrong_translation_cannot_suppress_a_supported_answer(self):
        store = semantic_memory.get_semantic_store('sarah')
        for i, value in enumerate(('Orchid is in the pouch.', 'The pouch is in the satchel.')):
            store.add_fact(str(i), value, source_kind='tool_evidence', person_id=OWNER)
        for tag in ('greeting', 'order to be quiet'):
            model = Voice(json.dumps({'said': [{'kind': tag}]}), line='No trace of it.')
            self.say('Hello!', model)
            self.assertTrue(model.prompts)
            reply = self.say('Where is Orchid?', model)
            self.assertIn('satchel', reply)
            self.assertNotIn('No trace', reply)

    def test_recalled_uncertainty_is_not_rewritten_by_the_voice(self):
        store = semantic_memory.get_semantic_store('sarah')
        store.add_fact('map', 'The beacon is in the forest.', source_kind='user_stated', person_id=OWNER)
        store.add_fact('gps', 'The beacon is in the harbor.', source_kind='tool_evidence', person_id=OWNER)
        answer = self.say('Where is the beacon?', Voice(line='Definitely the forest.'))
        self.assertIn('not sure', answer)
        self.assertIn('harbor', answer)
        self.assertIn('forest', answer)
