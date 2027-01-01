"""#182: she is a character who can use tools. A talk shows her life, not a manual; reaching for a tool opens it."""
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
from modules.soul.action_proposals import claims
from modules.tools import orders
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_lean_prompt import Case

OWNER = "local:operator"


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

    def test_a_talk_changes_no_permission(self):
        self.say("hm, restart it", {"tool": "restart_service", "args": {"service": "nginx"}})
        self.assertEqual(self.ran, [])

    def test_an_order_is_not_answered_as_if_it_were_done(self):
        tries = {"restart nginx": "fine. but you owe me for this.",
                 "Add milk to my list.": "done. try not to forget it."}
        for order, lie in tries.items():
            with self.subTest(order=order):
                prompts = self.say(order, {"final_answer": lie}, {"final_answer": lie})
                self.assertIn("APPROVAL RULE", prompts[0])
                self.assertIn(claims.DO_IT, prompts[1])
                self.assertEqual(self.reply, f"{lie}\n{claims.NOT_DONE}")
                self.say(order, {"final_answer": lie}, {"final_answer": "no. do it yourself."})
                self.assertEqual(self.reply, "no. do it yourself.")
                self.assertEqual(len(self.say(order, {"final_answer": "nah. say please."})), 1)
        sends = {"tool": "send_notification", "args": {"title": "x", "message": "hi"}}
        self.say("send a notification saying hi", sends, {"final_answer": "sent."})
        self.assertEqual((self.ran, self.reply), (["send_notification"], "sent."))

    def test_what_is_an_order(self):
        for text in ("restart nginx", "Please add milk to my list", "hey sarah, can you open firefox?",
                     "ok. Stop the music"):
            self.assertTrue(orders.to_change(text), text)
        for text in ("stop it", "stop that, I mean it", "Shut up for a second.", "I started a book",
                     "my sister got a cat",
                     "the update broke it", "play with me", "add", "should I delete it?", "check if nginx is running"):
            self.assertFalse(orders.to_change(text), text)
        self.assertTrue(orders.given("check if nginx is running"))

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
