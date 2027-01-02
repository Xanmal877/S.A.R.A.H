# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""Exercise the attended path, not a generated answer in isolation."""
from unittest.mock import patch

from modules.memory import semantic_memory
from modules.mind import decide
from test_her_mind import OWNER, Talking, Voice


class ReasoningInTalk(Talking):
    def test_interchangeable_voices_cannot_choose_the_conclusion(self):
        store = semantic_memory.get_semantic_store('sarah')
        store.add_fact('body', 'Sarah has cat ears.', source_kind='user_stated', person_id=OWNER)
        real, answers = decide.answer, []

        def capture(mind, heard, world):
            answer = real(mind, heard, world)
            answers.append([t.text for t in answer.tells if t.source == 'my reasoning'])
            return answer

        voices = (Voice(line='It fits perfectly.'), Voice(line='I cannot wear anything.'), None)
        with patch.object(decide, 'answer', capture):
            replies = [self.say('Can you wear a hat?', model) for model in voices]
        self.assertTrue(answers[0], answers)
        self.assertEqual(answers, [answers[0]] * 3)
        for reply in replies:
            self.assertIn('cat ears', reply)
            self.assertIn('may', reply)
            self.assertNotIn('perfectly', reply)
        self.assertEqual(store.count(), 1)

    def test_unanswered_question_does_not_delegate_a_belief_to_the_voice(self):
        voice = Voice(line='It grows underwater.')
        reply = self.say('Where is quorvex?', voice)
        self.assertNotIn('underwater', reply)
        self.assertIn("don't know", reply)

    def test_two_owner_statements_reach_the_reasoner_through_real_chat(self):
        self.say('My lantern is in the crate.')
        self.say('My crate is in the attic.')
        reply = self.say('Where is my lantern?')
        self.assertIn('attic', reply.casefold())
        self.assertIn('If', reply)
