"""Choices by the character go through the real request loop, not a body or a provider."""
from test_her_say import Case, MARK, call


class RequestChoice(Case):
    def test_declining_a_permitted_request_stops_before_the_first_tool(self):
        self.think()
        for local in (True, False):
            with self.subTest(local=local):
                reply, prompts = self.ask({'decline': 'Not this one.'}, call('list_active_goals'), is_local=local)
                self.assertEqual(reply, 'Not this one.')
                self.assertEqual(len(prompts), 1)
                self.assertEqual(self.ran, [])
                self.assertNotIn('If a goal is clear, act.', prompts[0])

    def test_deferral_does_not_schedule_a_job_or_file_a_proposal(self):
        reply, prompts = self.ask({'defer': 'I need to think.'}, call('restart_service', service='nginx'))
        self.assertEqual(reply, 'I need to think.')
        self.assertEqual(len(prompts), 1)
        self.assertEqual(self.ran, [])

    def test_silence_is_not_a_malformed_reply_or_an_expressed_opinion(self):
        self.think()
        reply, prompts = self.ask({'silence': True}, call('list_active_goals'))
        self.assertEqual(reply, '')
        self.assertEqual(len(prompts), 1)
        self.assertEqual(self.ran, [])
        self.assertIn(MARK, prompts[0])
        self.assertIn(MARK, self.prompt())

    def test_conflicting_choices_never_run_a_tool(self):
        for bad in ({'decline': 'No.'}, {'defer': 'Later.'}, {'silence': True}):
            with self.subTest(choice=bad):
                reply, _ = self.ask({**bad, **call('list_active_goals')}, call('list_active_goals'))
                self.assertIn('Invalid structured', reply)
                self.assertEqual(self.ran, [])

    def test_choosing_to_help_does_not_authorize_a_change(self):
        _, prompts = self.ask(call('restart_service', service='nginx'), request='Restart nginx.')
        self.assertIn('requires operator approval', prompts[-1])
        self.assertEqual(self.ran, [])
