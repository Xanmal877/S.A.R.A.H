# DO NOT MODIFY WITHOUT OWNER APPROVAL
from unittest.mock import patch

from modules.mind import decide
from test_her_mind import Talking, Voice


class Grounding(Talking):
    def test_function_and_cause_come_from_local_premises_before_any_wording(self):
        questions = [('What does a router do?', 'packets'), ('Why is the sky blue?', 'scattering'),
                     ('What does a firewall do?', 'traffic')]
        original = decide.answer
        for question, term in questions:
            with self.subTest(question=question):
                seen = []

                def settled(*args):
                    answer = original(*args)
                    seen.append([(t.source, t.text) for t in answer.tells])
                    return answer

                with patch.object(decide, 'answer', settled):
                    quiet = self.say(question)
                    reply = self.say(question, Voice(line='It makes pancakes.'))
                self.assertIn(term, quiet.casefold())
                self.assertIn(term, reply.casefold())
                self.assertNotIn('pancakes', reply)
                self.assertEqual(seen[0], seen[1])
                self.assertIn(term, str(seen[0]).casefold())

    def test_no_transfer_to_an_unrelated_question_about_the_same_word(self):
        self.assertNotIn('packets', self.say('When was the router invented?'))
        self.assertNotIn('scattering', self.say('Why is the sky gray?'))
