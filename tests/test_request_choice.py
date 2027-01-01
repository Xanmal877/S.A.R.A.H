"""Choices by the character go through the real request loop, not a body or a provider."""
from unittest.mock import patch

from modules.mind import decide
from test_her_say import Case, MARK, call
from test_terminal_choice import talked


class RequestChoice(Case):
    def test_declining_a_permitted_request_stops_before_the_first_tool(self):
        for local in (True, False):
            with self.subTest(local=local), patch.object(decide, "_weighed", return_value=("no", "")):
                reply = talked(self, "restart nginx", "Not this one.", is_local=local)
                self.assertEqual(reply, "Not this one.")
                self.assertEqual(self.ran, [])

    def test_deferral_does_not_schedule_a_job_or_file_a_proposal(self):
        with patch.object(decide, "_weighed", return_value=("later", "")):
            self.assertEqual(talked(self, "restart nginx", "I need to think."), "I need to think.")
        self.assertEqual(self.ran, [])

    def test_silence_is_not_a_malformed_reply_or_an_expressed_opinion(self):
        self.think()
        self.assertEqual(talked(self, "shut up", "No."), "")
        self.assertEqual(self.ran, [])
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
