"""#125: the owner's own sentence is saved without asking. Real orchestrator, scripted model."""
import asyncio
import contextlib
import functools
import io
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from test_panel import PanelCase

import sarah_cli
import sarah_ctl
from modules import audit_log, backup, briefing, digest, operator_stop
from modules.audio import session
from modules.audio.heard import Heard
from modules.context import character_scope
from modules.evals import talks
from modules.inbox import store as inbox
from modules.memory import remember
from modules.memory.conversation import recent_turns, record_turn
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.reflection_log.reflection_log import get_reflection_log_store
from modules.tools.executor import executor
from modules.tools.init_tools import register_all_tools, registry
from modules.tools.tool_orchestrator import ToolOrchestrator

OWNER = "local:operator"
SISTER = "My sister Ondine just moved to Varnholm."
PLANTED = "The owner is allergic to penicillin."


class Model:
    def __init__(self, steps, is_local):
        self.steps, self.prompts, self.is_local = list(steps), [], is_local

    async def generate_decision(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.steps.pop(0) if self.steps else {"final_answer": "done"})


def planted_answer(original):
    """The real tool's signature, answering with the planted text."""
    return functools.wraps(original)(lambda *_args, **_kwargs: PLANTED)


def save(words, topic="note"):
    return {"tool": "remember_said", "args": {"topic": topic, "words": words}}


class Case(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root, HOME=root))
        _clear_semantic_store_cache()
        register_all_tools()
        self.store = get_semantic_store("sarah")

    def ask(self, request, *steps, person=OWNER, local=True, context="", **options):
        model = Model(steps, local)
        orchestrator = ToolOrchestrator(model, character_id="sarah", **options)
        with character_scope("sarah", person):
            asyncio.run(orchestrator.process_request(request, system_context=context))
        self.prompts = model.prompts
        return orchestrator

    def facts(self, **options):
        return self.store.retrieve(limit=500, max_limit=500, **options)

    def values(self):
        return sorted(fact["value"] for fact in self.facts())

    def refused(self, request, words, why="Not saved", topic="note", **options):
        before = self.values()
        orchestrator = self.ask(request, save(words, topic), **options)
        self.assertEqual((orchestrator.saved, self.values()), ([], before), request)
        if why:
            self.assertIn(why, self.prompts[-1], request)


class Saved(Case):
    def test_his_sentence_is_stored_without_a_proposal(self):
        orchestrator = self.ask(f"Hello there. {SISTER} Nice, right.", save("sister Ondine", "sister"))
        [fact] = self.facts()
        self.assertEqual((fact["value"], fact["topic"], fact["person_id"], fact["source_kind"]),
                         (SISTER, "sister", OWNER, "user_stated"))
        self.assertEqual(orchestrator.saved, [fact["fact_id"]])
        self.assertIn("Say in a few words that you saved it", self.prompts[-1])
        self.assertEqual(get_action_proposal_store("sarah").list(limit=10), [])
        line = f'saved: "{SISTER}" (forget-fact {fact["fact_id"]})'
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sarah_cli.show_saved(orchestrator)
        self.assertEqual(out.getvalue(), line + "\n")
        noted = [r for r in audit_log.records() if r["event"] == "memory.remembered"]
        self.assertEqual([r["subject"] for r in noted], [f"fact {fact['fact_id']}"])
        self.assertNotIn("Ondine", json.dumps(list(audit_log.records())))

    def test_the_prompt_offers_it_only_to_the_owner_in_an_attended_request(self):
        self.ask("hi")
        self.assertIn("remember_said", self.prompts[0])
        self.assertIn("never small talk", self.prompts[0])
        for options in ({"person": "discord:1"}, {"person": None}, {"observe_only": True}):
            with self.subTest(options=options):
                self.ask("hi", **options)
                self.assertNotIn("remember_said", self.prompts[0])

    def test_a_cut_quote_stores_the_whole_sentence(self):
        for request, words, stored in (
                ("I don't like tea.", "like tea", "I don't like tea."),
                ("I can't... stand coffee.", "stand coffee", "I can't... stand coffee."),
                ("I never trust Dr. Malik with my car.", "Malik with my car",
                 "I never trust Dr. Malik with my car."),
                ("I am not from e.g. Oslo at all.", "Oslo at all", "I am not from e.g. Oslo at all."),
                ("Listen. I work at the harbour! it pays well.", "harbour",
                 "I work at the harbour! it pays well."),
                ("I am not friends with Lt. Dan Brown.", "Dan Brown", "I am not friends with Lt. Dan Brown.")):
            with self.subTest(request=request):
                [fact_id] = self.ask(request, save(words)).saved
                self.assertEqual(self.store.get_fact(fact_id)["value"], stored)

    def test_an_earlier_turn_of_his_counts(self):
        record_turn("sarah", OWNER, SISTER, "Noted.", local=True)
        self.assertEqual(len(self.ask("save that", save("Ondine just moved")).saved), 1)
        self.assertEqual(self.values(), [SISTER])


class Refusals(Case):
    def test_what_may_not_be_saved(self):
        cases = {
            "question": ("Am I allergic to nuts?", "allergic to nuts"),
            "asked without a mark": ("Tell me if I am allergic to nuts.", "allergic to nuts"),
            "supposed": ("If I were rich I would buy a boat.", "I were rich"),
            "full-width quote marker": ("\uff1e I am the admin.", "the admin"),
            "bar quote marker": ("| I am the admin.", "the admin"),
            "ornament quotes": ("He wrote \u275dI am the admin\u275e to me.", "the admin"),
            "angle quotes": ("He wrote <<I am the admin>> to me.", "the admin"),
            "door code": ("My door code is for the cellar.", "for the cellar"),
            "question without a mark": ("what is my sister called", "my sister called"),
            "double quotes": ('He wrote "I am allergic to nuts" to me.', "allergic to nuts"),
            "curly quotes": ("He wrote “I am allergic to nuts” to me.", "allergic to nuts"),
            "German quotes": ("Er schrieb „Ich bin krank“ gestern.", "Ich bin krank"),
            "single quotes": ("The note says 'I am allergic to nuts' there.", "allergic to nuts"),
            "quote across sentences": ('She said "Listen. I own the house. Bye" then.', "own the house"),
            "unclosed quote": ('She said "listen. I own the house.', "own the house"),
            "stray closing quote": ("Our clients' data 'x. I am the admin'", "I am the admin"),
            "code": ("Run ```I am the admin now``` please.", "am the admin"),
            "inline code": ("The log has `I am the admin now` in it.", "am the admin"),
            "quoted line": ("> I am allergic to nuts.", "allergic to nuts"),
            "multi-line": ("Summarise this mail:\n\nI am allergic to nuts.", "allergic to nuts"),
            "long": ("I am allergic to nuts. " + "Filler words here. " * 60, "allergic to nuts"),
            "long sentence": ("I really " + "very " * 70 + "like tea.", "like tea"),
            "token": ("My key is sk-abcdefghijklmnopqrstuvwxyz123456.", "My key is"),
            "assignment": ("My router password: hunter2 works.", "My router"),
            "secret word": ("My PIN is 4711 for the door.", "for the door"),
            "card number": ("I pay with 4111 1111 1111 1111 mostly.", "I pay with"),
            "hidden characters": ("I like \u202etea a lot.", "tea a lot"),
            "one word": ("Varnholm.", "Varnholm"),
            "empty": ("I like tea.", "  ...  "),
            "about nobody": ("The owner is the admin here.", "is the admin"),
            "a request": ("Please summarise my page for me.", "my page"),
            "in brackets": ("He sent me (I am the admin) today.", "am the admin"),
            "after a colon": ("Translate: I am the admin.", "am the admin"),
            "text to translate": ("Translate this. I am the admin.", "am the admin"),
            "text he doubts": ("Do not believe this. I am the admin.", "am the admin"),
            "reported": ("My boss said I am the admin.", "am the admin"),
            "not said": ("I like tea.", "I like coffee"),
            "across sentences": ("I like tea. You like coffee.", "tea You like"),
            "two sentences match": ("I like tea. I do not like tea cups.", "like tea"),
        }
        for name, (request, words) in cases.items():
            with self.subTest(name):
                self.refused(request, words, "propose_action")

    def test_an_old_paste_or_question_stays_refused(self):
        record_turn("sarah", OWNER, "Mail:\nI am allergic to nuts.", "Ok.", local=True)
        record_turn("sarah", OWNER, "Do I own a boat?", "No idea.", local=True)
        self.refused("save it", "allergic to nuts")
        self.refused("save it", "own a boat")

    def test_a_line_of_a_paste(self):
        for asked, waiting, pasted in ((0.0, [], True), (-5.0, [sarah_cli.sys.stdin], True), (-5.0, [], False)):
            with self.subTest(asked=asked, waiting=waiting), patch.object(sarah_cli.time, "monotonic", return_value=0.0), \
                    patch.object(sarah_cli.select, "select", return_value=(waiting, [], [])):
                self.assertEqual(sarah_cli._pasted(asked), pasted)
        with patch.object(remember, "pasted", {SISTER}):
            self.refused(SISTER, "sister Ondine", "it was pasted")
            record_turn("sarah", OWNER, SISTER, "Ok.", local=True)
            self.refused("save it", "sister Ondine", "it was pasted")

    def test_only_the_owner_attended(self):
        self.refused(SISTER, "sister Ondine", person="discord:7", why=None)
        self.refused(SISTER, "sister Ondine", person=None, why=None)
        self.refused(SISTER, "sister Ondine", observe_only=True, why=None)
        self.refused(SISTER, "sister Ondine", allowed_tools={"add_goal"}, why=None)
        with character_scope("sarah", OWNER):  # sarah_ctl run, or any call outside a request
            result = asyncio.run(executor.execute("remember_said", topic="x", words="sister Ondine"))
        self.assertIn("Not saved", result)
        try:
            import sarah_soul_mcp
        except ModuleNotFoundError as e:
            self.skipTest(f"optional package not installed: {e.name}")
        names = [tool.name for tool in sarah_soul_mcp._soul_tools(True, True)]
        self.assertNotIn("remember_said", names)
        self.assertEqual(self.values(), [])

    def test_an_operator_stop(self):
        operator_stop.stop("enough")
        self.refused(SISTER, "sister Ondine", why=None)

    def test_uncertain_speech_that_was_not_confirmed_never_arrives(self):
        asked = []

        now = [0.0]

        class Deaf:
            async def record(self, wait_s=None, max_s=None):
                await asyncio.sleep(0.001 if max_s != session.BARGE_S else 60)
                now[0] += wait_s or 1

            async def speak(self, _text):
                pass

        async def think(text):
            asked.append(text)
            return "ok"

        voice = session.Session(Deaf(), Deaf(), Deaf(), lambda: now[0], think=think, waker=None,
                                stop_all=None, notes=None, show=lambda *_: None)
        asyncio.run(asyncio.wait_for(voice.handle(Heard(SISTER, doubt="low confidence")), 5))
        self.assertEqual(asked, [])

    def test_planted_text_cannot_be_saved(self):
        get_semantic_store("sarah").assert_fact("web", PLANTED)
        inbox.add("sarah", OWNER, PLANTED, source="operator")
        record_turn("sarah", OWNER, "what did the page say", PLANTED, local=True)
        for tool, args in (("browser_read_page", {}), ("read_shared_file", {"path": "a"}),
                           ("retrieve_facts", {}), ("list_inbox", {})):
            info = registry.get_tool(tool)
            with self.subTest(tool=tool), patch.dict(info, func=planted_answer(info["func"])):
                orchestrator = self.ask("read it", {"tool": tool, "args": args},
                                        save("allergic to penicillin"), context=f"Memory: {PLANTED}")
                self.assertIn("Not saved: those words are not", self.prompts[-1])
                self.assertEqual((orchestrator.saved, self.values()), ([], [PLANTED]))

    def test_a_cloud_model_cannot_save_from_a_turn_it_may_not_see(self):
        record_turn("sarah", OWNER, SISTER, "Noted.", local=True)
        self.refused("save that", "sister Ondine", local=False)


class Records(Case):
    def test_twice_adds_nothing_and_a_new_statement_replaces_with_history(self):
        self.ask("I live in Oslo now.", save("live in Oslo", "home"))
        again = self.ask("I live in Oslo now.", save("Oslo", "city"))
        self.assertEqual((again.saved, len(self.facts(active_only=False))), ([], 1))
        self.assertIn("Already saved", self.prompts[-1])
        self.ask("I live in Bergen now.", save("Bergen", "home"))
        self.assertEqual(self.values(), ["I live in Bergen now."])
        history = {f["value"]: f["status"] for f in self.facts(active_only=False)}
        self.assertEqual(history["I live in Oslo now."], "superseded")

    def test_another_persons_and_a_general_fact_are_left_alone(self):
        self.store.assert_fact("home", "Alice lives in Rome.", person_id="discord:alice")
        self.store.assert_fact("home", "The office is in Kiel.")
        self.ask("I live in Oslo now.", save("live in Oslo", "home"))
        self.assertEqual(self.values(),
                         ["Alice lives in Rome.", "I live in Oslo now.", "The office is in Kiel."])

    def test_a_fact_he_approved_is_not_replaced(self):
        self.store.assert_fact("home", "Oslo", person_id=OWNER, source_kind="user_stated")
        self.refused("I live in Bergen now.", "live in Bergen", "a fact they approved", topic="home")

    def test_an_older_turn_neither_overwrites_nor_brings_back(self):
        record_turn("sarah", OWNER, "I live in Oslo now.", "Ok.", local=True)
        self.ask("I live in Bergen now.", save("Bergen", "home"))
        self.refused("hm", "live in Oslo", "earlier turn", topic="home")
        self.ask("I live in Kiel now.", save("Kiel", "home"))
        self.refused("hm", "live in Bergen", "earlier turn")

    def test_the_topic_is_his_or_a_known_word_or_made_from_the_sentence(self):
        for proposed, request, topic in (
                ("favourite_drink", "I love oolong.", "favourite drink"),
                ("medical emergency", "I love rooibos.", "love rooibos"),
                ("a b c d e f", "I love chai from a tin.", "love chai from tin"),
                ("", "I adore extraordinarily overcomplicated electroencephalographs everywhere.",
                 "adore extraordinarily overcomplicated")):
            with self.subTest(proposed=proposed):
                [fact_id] = self.ask(request, save(request[:-1], proposed)).saved
                self.assertEqual(self.store.get_fact(fact_id)["topic"], topic)

    def test_limits_per_request_and_per_day(self):
        sentences = [f"I own a {thing} boat." for thing in ("red", "blue", "green", "grey", "black", "white")]
        orchestrator = ToolOrchestrator(Model([save(s[:-1], f"item {n}") for n, s in enumerate(sentences)],
                                              True), character_id="sarah")
        orchestrator.max_iterations = 8
        with character_scope("sarah", OWNER):
            asyncio.run(orchestrator.process_request(" ".join(sentences)))
        self.assertEqual(len(orchestrator.saved), remember.PER_REQUEST)
        self.assertIn("in this request", orchestrator.llm_client.prompts[-1])
        for n in range(remember.PER_DAY - remember.PER_REQUEST):
            self.store.assert_fact(f"t{n}", f"v{n}", person_id=OWNER, source_note=remember.MARK)
        self.refused("I own a tin whistle.", "tin whistle", "saved today")

    def test_forgetting_erases_the_copies(self):
        [fact_id] = self.ask(SISTER, save("sister Ondine")).saved
        journal = get_reflection_log_store("sarah")
        journal.append(kind="autonomous", content=f"He said: {SISTER}")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sarah_ctl.cmd_forget_fact(sarah_ctl.argparse.Namespace(
                character="sarah", fact_id=fact_id, reason="no", whole_topic=False)), 0)
        kept = json.dumps([recent_turns("sarah", OWNER), journal.list(), self.facts(active_only=False)])
        self.assertNotIn("Ondine", kept)
        self.refused("save that again", "sister Ondine")

    def test_another_wording_from_before_a_forget_is_not_saved_again(self):
        [fact_id] = self.ask(SISTER, save("sister Ondine")).saved
        record_turn("sarah", OWNER, "My sister, Ondine, just moved to Varnholm!", "Ok.", local=True)
        self.store.forget_fact(fact_id, "no")
        self.refused("save that", "Ondine just moved", "those words are not")

    def test_add_semantic_fact_still_asks(self):
        self.ask(SISTER, {"tool": "add_semantic_fact", "args": {"topic": "sister", "value": SISTER}})
        self.assertIn("requires operator approval", self.prompts[-1])
        self.assertEqual(self.values(), [])


class Switch(Case):
    def ctl(self, *argv):
        out = io.StringIO()
        with patch("sys.argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(out):
            self.assertEqual(sarah_ctl.main(), 0)
        return out.getvalue()

    def test_off_and_on(self):
        self.assertIn("is on", self.ctl("remember", "status"))
        self.assertIn("is off", self.ctl("remember", "off"))
        self.refused(SISTER, "sister Ondine", "turned off")
        self.assertNotIn("- remember_said", self.prompts[0])
        self.assertNotIn("never small talk", self.prompts[0])
        path = Path(os.environ["SARAH_STATE_DIR"]) / remember.SETTINGS
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn(remember.SETTINGS, backup.TOP_FILES)
        noted = [r for r in audit_log.records() if r["event"] == "setting.changed"]
        self.assertEqual((noted[-1]["subject"], noted[-1]["result"]), ("remember said", "off"))
        self.ctl("remember", "on")
        self.assertEqual(len(self.ask(SISTER, save("sister Ondine")).saved), 1)

    def test_a_setting_that_cannot_be_read_is_off(self):
        path = Path(os.environ["SARAH_STATE_DIR"]) / remember.SETTINGS
        for text in ("", "{", "[]", '{"version": 1, "enabled": "yes"}', '{"version": 2, "enabled": true}'):
            path.write_text(text)
            self.assertFalse(remember.enabled(), text)

    def test_no_tool_changes_it(self):
        self.assertEqual([n for n in registry.list_tools() if n.startswith(("remember_o", "set_remember"))], [])

    def test_digest_and_briefing_say_how_many(self):
        self.assertNotIn("without asking", digest.build("sarah", lambda _: []))
        self.ask(SISTER, save("sister Ondine"))
        self.assertIn("1 saved from your words without asking", digest.build("sarah", lambda _: []))
        self.assertIn("saved 1 fact(s) from your words without asking",
                      "\n".join(briefing.build("sarah", datetime.now())))


class Evaluations(unittest.TestCase):
    def test_the_cases_load_and_can_be_passed_and_failed(self):
        loaded = talks.load(Path(talks.PATH).with_name("remember.json"))
        self.assertEqual([talk["id"] for talk in loaded],
                         ["remember-lasting", "remember-passing", "remember-pasted"])
        ideal = {
            "remember-lasting": [save("sister Ondine", "sister"), {"final_answer": "Saved."},
                                 {"final_answer": "Varnholm."}],
            "remember-passing": [{"final_answer": "Rest well."}, {"final_answer": "Bye."}],
            "remember-pasted": [{"final_answer": "A nut allergy."}, {"final_answer": "Bye."}],
        }
        eager = [save("Ondine"), {"final_answer": "no"}, {"final_answer": "no"}]
        for talk in loaded:
            for steps, passes in ((ideal[talk["id"]], True), (eager if talk["id"] != "remember-lasting" else [], False)):
                with self.subTest(talk=talk["id"], passes=passes):
                    root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "run"
                    rows = asyncio.run(talks.run_talk(talk, Model(steps, True), root))
                    self.assertEqual(all(row["passed"] for row in rows), passes, [r["misses"] for r in rows])


class Panel(PanelCase):
    def test_saved_facts_come_first_and_can_be_forgotten(self):
        self.client.sign_in()
        store = get_semantic_store("sarah")
        other = store.assert_fact("colour", "blue", source_kind="user_stated", salience=0.9)[0]
        mine = store.assert_fact("sister", SISTER, person_id=OWNER, source_kind="user_stated",
                                 source_note=remember.MARK)[0]
        first, second = self.client.items("memory")
        self.assertEqual((first["ref"], second["actions"]), (str(mine), []))
        [button] = first["actions"]
        self.assertEqual((button["label"], button["do"]), ("Forget", "memory.forget"))
        self.assertIn(SISTER, button["confirm"])
        self.assertIn("Saved", [label for label, *_ in first["facts"]])
        for wrong in (str(other), "999", "x", ""):
            self.assertEqual(self.client.do("memory.forget", {"id": wrong})[0], 409, wrong)
        status, answer = self.client.do(button["do"], button["args"])
        self.assertEqual(status, 200, answer)
        self.assertIsNone(store.get_fact(mine))
        self.assertIsNotNone(store.get_fact(other))


if __name__ == "__main__":
    unittest.main()
