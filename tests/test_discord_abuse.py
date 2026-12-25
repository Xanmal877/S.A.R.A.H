"""Luna Discord review D-02/D-04. Any member could flood the chat channel and
every message started a model request (the owner's quota); a track title with
<@id> in it pinged that user when it was queued or played. The bot cannot be
imported here (no discord package), so its methods run from source."""
import ast
import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1] / "discord"
MAIN = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
MUSIC = ast.parse((ROOT / "Cogs" / "MusicCog.py").read_text(encoding="utf-8"))


def _bot(namespace):
    cls = next(n for n in MAIN.body if isinstance(n, ast.ClassDef) and n.name == "EchoBot")
    methods = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name in ("on_message", "_answer", "_detect_personality")]
    stand_in = ast.ClassDef(name="Bot", bases=[], keywords=[], body=methods, decorator_list=[], type_params=[])
    exec(compile(ast.fix_missing_locations(ast.Module([stand_in], [])), "main.py", "exec"), namespace)
    bot = namespace["Bot"]()
    bot.chatChannel, bot.current_personality, bot._answering = "sarah-chat", "sarah", set()
    return bot


class ChatFlood(unittest.TestCase):
    def setUp(self):
        self.started, self.release, self.sent = [], asyncio.Event(), []

        async def generate(message, personality_id, model_name):
            self.started.append(message.author.id)
            await self.release.wait()
            return f"reply to {message.content}"

        async def send_reply(channel, text):
            self.sent.append(text)

        namespace = {"GenerateResponse": generate, "send_reply": send_reply,
                     "PERSONALITIES": {"sarah": {"names": ["sarah"], "model": None}},
                     "random": SimpleNamespace(randrange=lambda a, b: 1)}
        self.bot = _bot(namespace)

    def message(self, author, text):
        return SimpleNamespace(author=SimpleNamespace(id=author, bot=False), content=text,
                               channel=SimpleNamespace(name="sarah-chat"))

    def test_one_reply_at_a_time_per_member(self):
        async def flood():
            tasks = [asyncio.create_task(self.bot.on_message(self.message(1, "a")))]
            await asyncio.sleep(0)
            tasks += [asyncio.create_task(self.bot.on_message(self.message(1, f"spam {i}"))) for i in range(20)]
            tasks.append(asyncio.create_task(self.bot.on_message(self.message(2, "hello"))))
            for _ in range(3):
                await asyncio.sleep(0)
            self.release.set()
            await asyncio.wait_for(asyncio.gather(*tasks), 5)
            await asyncio.wait_for(self.bot.on_message(self.message(1, "later")), 5)

        asyncio.run(flood())
        self.assertEqual(self.started, [1, 2, 1])
        self.assertEqual(sorted(self.sent), ["reply to a", "reply to hello", "reply to later"])

    def test_a_failed_reply_frees_the_member(self):
        async def broken(message, personality_id, model_name):
            raise RuntimeError("model down")

        self.bot.on_message.__globals__["GenerateResponse"] = broken
        with self.assertRaises(RuntimeError):
            asyncio.run(self.bot.on_message(self.message(1, "a")))
        self.assertEqual(self.bot._answering, set())


class TrackTitles(unittest.TestCase):
    def test_messages_with_a_title_never_ping(self):
        sends = [n for n in ast.walk(MUSIC) if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "send"]
        risky = [n for n in sends if any("title" in ast.unparse(a) for a in n.args)
                 or (n.args and ast.unparse(n.args[0]) == "message")]
        self.assertEqual(len(risky), 3)
        for call in risky:
            with self.subTest(line=call.lineno):
                mentions = {k.arg: ast.unparse(k.value) for k in call.keywords}.get("allowed_mentions")
                self.assertEqual(mentions, "discord.AllowedMentions.none()")


if __name__ == "__main__":
    unittest.main()
