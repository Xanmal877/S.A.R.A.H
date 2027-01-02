"""#76: every Discord reply is one call on the owner's model quota, so it is
budgeted per member, per server and in flight, and model text never pings. The
bot cannot be imported here (no discord package), so its source is run."""
import ast
import asyncio
import contextlib
import logging
import math
import os
import time
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from modules import operator_stop
from modules.mind import speak, who

SOURCE = (Path(__file__).resolve().parents[1] / "discord" / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)
NAMES = {"ReplyBudget", "_positive_env", "reply_budget", "GenerateResponse", "reply_chunks", "send_reply"}
METHODS = {"on_message", "_answer", "_detect_personality"}
NO_PINGS = object()


def _name(node):
    if isinstance(node, ast.Assign):
        return getattr(node.targets[0], "id", None)
    return getattr(node, "name", None)


class Quota(unittest.TestCase):
    def load(self, env=None):
        self.now, self.calls, self.profiles, self.sent, self.logs = 1000.0, [], [], [], []
        self.gate, self.failure = None, None
        test = self

        async def answer(agent, orchestrator, client, content, public):
            test.calls.append(content)
            if test.gate:
                await test.gate.wait()
            if test.failure:
                raise test.failure
            return f"reply to {content}"

        def log(template, *args):
            self.logs.append(template % args)

        store = SimpleNamespace(upsert_profile=lambda person, **kwargs: self.profiles.append(person))
        namespace = {
            "os": os, "math": math, "deque": deque, "DISCORD_LIMIT": 2000, "MAX_REPLY_MESSAGES": 4,
            "time": SimpleNamespace(monotonic=lambda: self.now, time=time.time),
            "logger": SimpleNamespace(info=log, warning=log, error=log, exception=lambda *a: None,
                                      debug=log, level=logging.INFO),
            "discord": SimpleNamespace(AllowedMentions=SimpleNamespace(none=lambda: NO_PINGS)),
            "reply_client": lambda model: None, "ToolOrchestrator": lambda *a, **kw: None,
            "talk": SimpleNamespace(answer=answer), "operator_stop": operator_stop,
            "random": SimpleNamespace(randrange=lambda a, b: 0, choice=lambda rows: rows[0]),
            "speak": speak, "who": who, "HIS_TOOLS": {},
            "DISCORD_ALLOWED_TOOLS": set(), "get_person_profile_store": lambda character: store,
            "character_scope": lambda *a: contextlib.nullcontext(),
            "PERSONALITIES": {"sarah": {"names": ["sarah"], "model": None}},
        }
        bot_class = next(n for n in TREE.body if isinstance(n, ast.ClassDef) and n.name == "EchoBot")
        stand_in = ast.ClassDef(name="Bot", bases=[], keywords=[], decorator_list=[], type_params=[],
                                body=[n for n in bot_class.body if _name(n) in METHODS])
        nodes = [n for n in TREE.body if _name(n) in NAMES] + [stand_in]
        with patch.dict(os.environ, env or {}, clear=True):
            exec(compile(ast.fix_missing_locations(ast.Module(nodes, [])), "main.py", "exec"), namespace)
        self.bot = namespace["Bot"]()
        self.bot.chatChannel, self.bot.current_personality, self.bot._answering = "sarah-chat", "sarah", set()
        self.namespace = namespace

    def send(self, member, text="hi", server=7, channel="sarah-chat"):
        async def record(chunk, **kwargs):
            self.sent.append((member, chunk, kwargs.get("allowed_mentions")))

        return self.bot.on_message(SimpleNamespace(
            author=SimpleNamespace(id=member, bot=False, display_name=f"Name{member}"), content=text,
            guild=None if server is None else SimpleNamespace(id=server),
            channel=SimpleNamespace(name=channel, send=record)))

    def test_his_private_message_reaches_her_and_nobody_elses_does(self):
        self.load({"BotOwnerId": "1"})
        reached = []
        self.namespace["PERSONALITIES"].update(
            tama={"names": ["tama"], "model": None}, sarah={"names": [], "model": None})
        self.bot.current_personality, self.bot.his_id = "tama", "1"
        self.namespace["character_scope"] = lambda character, person: reached.append(
            (character, person)) or contextlib.nullcontext()

        async def run():
            with patch.dict(os.environ, {"BotOwnerId": "1"}):
                for member, text, server in ((1, "hey", None), (2, "hey", None), (1, "hey tama", None), (1, "hey", 7)):
                    await self.send(member, text=text, server=server)

        asyncio.run(run())
        self.assertEqual(reached, [("sarah", "local:operator"), ("tama", "discord:2"), ("tama", "discord:1"),
                                   ("tama", "discord:1")])
        self.assertEqual(self.profiles, ["discord:2", "discord:1", "discord:1"])

    async def say(self, member, times=1, **where):
        for _ in range(times):
            await asyncio.wait_for(self.send(member, **where), 5)

    async def start(self, members):
        tasks = [asyncio.create_task(self.send(m)) for m in members]
        for _ in range(5):
            await asyncio.sleep(0)
        return tasks

    def notices(self, member=None):
        return [c for m, c, _ in self.sent if not c.startswith("reply to") and member in (None, m)]

    def test_a_member_gets_the_limit_then_one_notice(self):
        self.load()

        async def run():
            await self.say(1, 50, text="secret words")

        asyncio.run(run())
        self.assertEqual(len(self.calls), 20)
        self.assertEqual(len(self.profiles), 20)
        self.assertEqual(self.notices(), ["I've reached my reply limit for now. I can answer again in about 60 min."])
        self.assertEqual(len(self.sent), 21)
        self.assertEqual(len(self.logs), 1)
        self.assertNotIn("secret", self.logs[0])
        self.assertNotIn("Name1", self.logs[0])

    def test_the_window_slides(self):
        self.load()

        async def run():
            await self.say(1)
            self.now += 1800
            await self.say(1, 25)
            self.now += 1799
            await self.say(1)
            self.assertEqual(len(self.calls), 20)
            self.now += 1
            await self.say(1, 3)
            self.assertEqual(len(self.calls), 21)
            self.assertEqual(len(self.notices()), 1)
            self.now += 3600
            await self.say(1, 25)

        asyncio.run(run())
        self.assertEqual(len(self.calls), 41)
        self.assertEqual(len(self.notices()), 2)
        self.assertEqual(len(self.logs), 2)

    def test_members_share_the_server_budget_and_dms_are_per_member(self):
        self.load()

        async def run():
            for member in range(1, 9):
                await self.say(member, 20)
            self.assertEqual(len(self.calls), 100)
            self.assertEqual([len(self.notices(m)) for m in range(1, 9)], [0, 0, 0, 0, 0, 1, 1, 1])
            await self.say(9, server=8)
            await self.say(8, server=None)
            await self.say(10, server=None)

        asyncio.run(run())
        self.assertEqual(len(self.calls), 103)

    def test_random_answers_in_other_channels_use_the_same_budget(self):
        self.load({"SARAH_DISCORD_MEMBER_PER_HOUR": "2"})

        async def run():
            await self.say(1, 3, channel="memes")
            await self.say(1, 3)

        asyncio.run(run())
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.notices()), 1)

    def test_only_two_calls_run_at_once_and_a_skipped_one_costs_nothing(self):
        self.load({"SARAH_DISCORD_MEMBER_PER_HOUR": "1"})

        async def run():
            self.gate = asyncio.Event()
            tasks = await self.start(range(1, 11))
            self.assertEqual(len(self.calls), 2)
            self.assertEqual(len(self.profiles), 2)
            self.gate.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 5)
            self.assertEqual(len(self.sent), 2)
            await self.say(3)

        asyncio.run(run())
        self.assertEqual(len(self.calls), 3)

    def test_failed_and_cancelled_replies_free_their_slot(self):
        self.load({"SARAH_DISCORD_CONCURRENT": "1"})

        async def run():
            self.failure = RuntimeError("model down")
            await self.say(1)
            self.failure, self.gate = None, asyncio.Event()
            [first] = await self.start([2])
            await self.say(3)
            self.assertEqual(len(self.calls), 2)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(first, 5)
            self.gate = None
            await self.say(4)

        asyncio.run(run())
        self.assertEqual(len(self.calls), 3)

    def test_env_overrides_the_server_limit(self):
        self.load({"SARAH_DISCORD_SERVER_PER_HOUR": "3"})

        async def run():
            for member in range(5):
                await self.say(member)

        asyncio.run(run())
        self.assertEqual(len(self.calls), 3)

    def test_bad_env_values_warn_once_and_keep_the_default(self):
        for bad in ("0", "-4", "many", "2.5", ""):
            with self.subTest(value=bad):
                self.load({"SARAH_DISCORD_MEMBER_PER_HOUR": bad})
                self.assertEqual(len(self.logs), 1)
                self.assertIn("SARAH_DISCORD_MEMBER_PER_HOUR", self.logs[0])

                async def run():
                    await self.say(1, 22)

                asyncio.run(run())
                self.assertEqual(len(self.calls), 20)

    def test_model_replies_cannot_ping_members(self):
        self.load()

        async def run():
            await self.say(1, text="<@123> <@!123> " + "x " * 2000)

        asyncio.run(run())
        self.assertGreater(len(self.sent), 1)
        self.assertIn("<@123> <@!123>", self.sent[0][1])
        self.assertTrue(all(mentions is NO_PINGS for _, _, mentions in self.sent))


if __name__ == "__main__":
    unittest.main()
