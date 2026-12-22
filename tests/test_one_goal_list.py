import os
import tempfile
import unittest
from unittest.mock import patch

from modules.context import assemble_character_context, character_scope
from modules.memory import identity_tools
from modules.soul.goals import get_goal_store
from modules.soul.identity_state import get_identity_state
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry


class OneGoalList(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        register_all_tools()
        self.add = registry.get_tool('add_goal')['func']
        self.complete = registry.get_tool('complete_goal')['func']

    def test_simple_goal_tools_use_the_goal_store_once(self):
        with character_scope('audit', None):
            self.add('Learn chess')
            self.add('Learn chess')
            goals = get_goal_store('audit').list_active()
            self.assertEqual([(g['title'], g['status']) for g in goals], [('Learn chess', 'active')])
            self.assertEqual(get_identity_state('audit').goals, [])
            self.assertEqual(assemble_character_context(None).count('Learn chess'), 1)
            self.assertIn('complete', self.complete('Learn chess'))
            self.assertEqual(get_goal_store('audit').list_active(), [])
            self.assertIn('No active goal', self.complete('Learn chess'))

    def test_callers_cannot_complete_each_others_goals(self):
        with character_scope('audit', 'discord:1'):
            self.add('Private plan')
        with character_scope('audit', 'discord:2'):
            self.assertIn('No active goal', self.complete('Private plan'))
        self.assertEqual(len(get_goal_store('audit').list_active(person_id='discord:1')), 1)

    def test_goals_from_the_old_list_can_still_be_finished(self):
        with character_scope('audit', None):
            identity_tools.add_goal('From before')
            self.assertIn('complete', self.complete('From before'))
        self.assertEqual(get_identity_state('audit').goals[0]['status'], 'done')
