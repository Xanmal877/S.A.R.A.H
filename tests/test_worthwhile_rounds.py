"""An unattended round only with a reason, no repeated thoughts, in her own voice (#129)."""
import os
import tempfile
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from modules.context import assemble_autonomous_context
from modules.soul.goals import own_goals
from modules.soul.goals.goals import get_goal_store


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        self.store = get_goal_store("sarah")

    def home_goal(self):
        fields = own_goals.new_fields(own_goals.HOME_TEMPLATE, datetime.now(),
                                      {"kind": "home", "subject": "stargaze", "since": 0})
        fields["title"] = "(Simulated) Try to look at the stars in my home"
        return self.store.create_chosen(lambda goals: fields)


class HomeGoalTests(Case):
    def test_a_round_is_not_given_the_home_goal_as_work(self):
        self.home_goal()
        agent = SimpleNamespace(character_id="sarah", currentTask="", soul=None)
        context = assemble_autonomous_context(agent, local_model=False)
        self.assertNotIn("look at the stars", context)


if __name__ == "__main__":
    unittest.main()
