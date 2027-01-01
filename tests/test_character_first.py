"""#181: she is a character who can use tools. A talk shows her life, not a manual; reaching for a tool opens it."""
import asyncio
import json

from agents.sarah import SarahAgent
from modules.context import assemble_character_context, character_scope
from modules.evals.sandbox import fake_tools
from modules.hive import config
from modules.inner_world import store
from modules.inner_world.home import load_home
from modules.memory.json_file_store import write_json_atomic
from modules.soul import bearing
from modules.tools.tool_orchestrator import HE_SAYS, ToolOrchestrator
from test_lean_prompt import Case

OWNER = "local:operator"
MANUAL = ("OPERATIONAL RULES", "APPROVAL RULE", "propose_action", "args_schema", "proposal_id", "possible: tools",
          "Current goal/task", "Evidence-Driven Diagnosis", "Request: ")


class Model:
    is_local = False

    def __init__(self, *steps):
        self.steps, self.prompts = list(steps), []

    async def generate_decision(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.steps.pop(0) if self.steps else {"final_answer": "ok"})


class First(Case):
    def say(self, text, *steps, person=OWNER, context=""):
        model = Model(*steps)
        with fake_tools({"service_status": "nginx.service: active"}) as ran, character_scope("sarah", person):
            self.reply = asyncio.run(
                ToolOrchestrator(model, agent=SarahAgent()).process_request(text, system_context=context))
        self.ran = [name for name, _ in ran]
        return model.prompts

    def test_a_talk_has_no_manual_and_is_no_request(self):
        talk = self.say("guess what, it snowed")[0]
        for word in MANUAL:
            if word != "args_schema":  # remember_said, his own words about himself
                self.assertNotIn(word, talk)
        self.assertLessEqual(talk.count("args_schema"), 1)
        self.assertIn(f"{HE_SAYS}guess what, it snowed", talk)
        self.assertIn("waits for his yes", talk)
        work = self.say("is the nginx service running?")[0]
        self.assertLess(len(talk), len(work) * 0.7)
        for word in ("OPERATIONAL RULES", "APPROVAL RULE", "Request: "):
            self.assertIn(word, work)

    def test_reaching_for_a_tool_opens_the_manual(self):
        first, second, third = self.say(
            "is that web thing up?", {"tool": "show_tools", "args": {"group": "services"}},
            {"tool": "service_status", "args": {"service": "nginx"}}, {"final_answer": "it is."})
        self.assertNotIn("APPROVAL RULE", first)
        self.assertIn("APPROVAL RULE", second)
        self.assertIn("propose_action", second)
        self.assertIn("- service_status: ", second)
        self.assertEqual(second.count("SYSTEM: "), 1)
        self.assertEqual((self.ran, self.reply), (["service_status"], "it is."))

    def test_a_talk_changes_no_permission(self):
        self.say("hm, restart it", {"tool": "restart_service", "args": {"service": "nginx"}})
        self.assertEqual(self.ran, [])

    def test_nobody_else_gets_the_short_way(self):
        for person in (None, "discord:7"):
            self.assertIn("APPROVAL RULE", self.say("guess what, it snowed", person=person)[0])

    def test_her_own_life_comes_first_and_idle_is_not_said(self):
        write_json_atomic(config.CONFIG_PATH, {"inner_world": {"enabled": True}})
        store.save_state("sarah", store.initial_state(load_home(), "sarah"))
        with character_scope("sarah", OWNER):
            context = assemble_character_context(SarahAgent(), local_model=False, request="hey")
        self.assertTrue(context.startswith("[INNER WORLD]"), context[:200])
        self.assertNotIn("Idle", context)

    def test_her_mood_decides_how_she_takes_being_asked(self):
        mind, asked = SarahAgent().soul.mental_state, "asking you to do something"
        self.assertEqual(bearing.take(bearing._terms(mind), asked), "grudging")
        mind.drives.stress = 0.8
        self.assertEqual(bearing.take(bearing._terms(mind), asked), "reluctant")
        mind.drives.stress, mind.mbti.nature = 0.0, 90
        mind.enneagram.values = {**mind.enneagram.values, "helper": 0.9}
        self.assertEqual(bearing.take(bearing._terms(mind), asked), "willing")
