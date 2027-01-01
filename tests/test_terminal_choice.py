from test_her_say import Case, call


class TerminalChoice(Case):
    def test_correct_a_false_claim_without_reopening_a_closed_request(self):
        for choice in ('decline', 'defer'):
            with self.subTest(choice=choice):
                reply, prompts = self.ask({choice: 'I filed it.'}, call('list_active_goals'))
                self.assertEqual(len(prompts), 1)
                self.assertEqual(self.ran, [])
                self.assertIn('nothing was filed', reply)
