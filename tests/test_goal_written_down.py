"""A goal he asks for is kept whatever she answers; her mind settles the answer before the model speaks (#184)."""
import asyncio

from modules import operator_stop
from modules.context import character_scope
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import get_identity_state
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_character_first import Model
from test_lean_prompt import Case

OWNER = "local:operator"


class WrittenDown(Case):
    def say(self, text, *steps, person=OWNER):
        model = Model(*steps)
        with character_scope("sarah", person):
            reply = asyncio.run(ToolOrchestrator(model, character_id="sarah").process_request(text))
        return reply, model.prompts

    def goals(self):
        return [(g["title"], (g.get("word") or {}).get("said")) for g in get_goal_store("sarah").list_goals()]

    def test_a_refused_goal_is_kept_with_her_no(self):
        get_identity_state("sarah").add_dislike("spreadsheets")
        reply, prompts = self.say("Add a goal: sort my spreadsheets.", {"decline": "do it yourself."})
        self.assertEqual(reply, "do it yourself.")
        self.assertEqual(self.goals(), [("sort my spreadsheets", "no")])
        self.assertIn("no (she cannot stand spreadsheets)", prompts[0])

    def test_she_knows_her_answer_before_she_speaks_and_it_is_added_once(self):
        _, prompts = self.say("Add a goal: sort my photos.", {"tool": "create_goal", "args": {"title": "photos"}},
                              {"final_answer": "fine. ugh."})
        self.assertIn("which your mind has settled: yes", prompts[0])
        self.assertEqual(self.goals(), [("sort my photos", "yes")])

    def test_nothing_is_written_for_talk_for_others_or_when_stopped(self):
        self.say("My sister wants to add a goal.")
        self.say("Add a goal: sort my photos.", person="discord:7")
        operator_stop.stop("test")
        self.say("Add a goal: sort my photos.")
        self.assertEqual(self.goals(), [])
