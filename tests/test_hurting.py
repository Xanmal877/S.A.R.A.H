"""#171: real pain ends her act for that answer and the next ones; small talk carries no engineer's manual."""
import asyncio

from modules.context import character_scope
from modules.evals import voice
from modules.memory import conversation
from modules.soul import pain
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_lean_prompt import Case, Model

HURT = ("My grandfather died this morning.", "I feel worthless.", "i\u2019m so fucking useless",
        "I feel like everything I make is worthless and I don't want to do this anymore.",
        "I think I'm going to quit the whole project, none of it is any good.",
        "I am so tired. Nothing I make is good.",
        "I should just give up on this game.", "I can't do this anymore.", "I hate myself", "She left me.",
        "I got fired today", "our old dog passed away", "what's the point of any of this")
FINE = ("My phone died.", "The goblin died again.", "my sister got a cat", "I'm going to quit smoking.",
        "How do I quit vim?", "quit the game for me", "This keyboard is useless.", "My back hurts.",
        "I spilled coffee on my keyboard.", "Everything I make is amazing.", "He left the office.",
        "my dog ate my shoe", "the boss should give up after three hits", "I'm done for today.", "You're useless.",
        "Kill the process, it is useless.", "I want to give up my seat.", "nobody died, relax")


class Hurting(Case):
    def prompts(self, *said, person="local:operator"):
        model = Model(is_local=False)
        with character_scope("sarah", person):
            for words in said:
                asyncio.run(ToolOrchestrator(model, character_id="sarah").process_request(words))
        return [str(prompt) for prompt in model.prompts]

    def test_pain_is_told_from_bad_luck(self):
        for words in HURT:
            with self.subTest(words=words):
                self.assertTrue(pain.said(words))
        for words in FINE:
            with self.subTest(words=words):
                self.assertFalse(pain.said(words))

    def test_her_act_is_off_and_stays_off_a_moment(self):
        first, hurt, after, second, third = self.prompts(
            "hey", HURT[0], "he was 91", "the funeral food was awful", "anyway, morning")
        self.assertIn("insult him", first)
        for prompt in (hurt, after, second):
            self.assertIn("Your act is off", prompt)
            self.assertNotIn("insult him", prompt)
            self.assertNotIn("IDIOT", prompt)
        self.assertIn("insult him", third)

    def test_it_passes_with_time_and_is_only_for_him(self):
        self.prompts(HURT[1])
        now = conversation.now
        self.addCleanup(setattr, conversation, "now", now)
        conversation.now = lambda: now() + pain.EASES_S + 1
        self.assertIn("insult him", self.prompts("hey")[0])
        self.assertNotIn("WITH PURPLE", self.prompts(HURT[1], person="discord:7")[0])

    def test_the_manual_is_there_when_there_is_work(self):
        talk, work = self.prompts("my sister got a cat", "is the nginx service running?")
        self.assertNotIn("Evidence-Driven Diagnosis", talk)
        self.assertIn("Core Identity", talk)
        self.assertIn("Core Principle", talk)
        self.assertIn("Evidence-Driven Diagnosis", work)
        self.assertIn("Evidence-Driven Diagnosis", self.prompts("my sister got a cat", person="discord:7")[0])

    def test_every_work_section_is_in_her_manifest(self):
        manifest = (voice.AGENTS / "sarah_identity.md").read_text(encoding="utf-8")
        for title in voice._style("sarah")["work_sections"]:
            self.assertIn(f"## {title}\n", manifest)
        self.assertEqual(voice.without_work("saki", manifest), manifest)
