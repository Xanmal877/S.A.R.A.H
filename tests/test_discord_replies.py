"""The bot sends model replies into a shared server. Planted text could make
the model write @everyone or a role mention, which pinged the whole server; a
reply over Discord's 2000-character limit was refused and lost. The bot cannot
be imported here (no discord package), so its source is read directly."""
import ast
import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "discord" / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


def _function(name):
    node = next(n for n in TREE.body if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = {"DISCORD_LIMIT": 2000, "MAX_REPLY_MESSAGES": 4}
    exec(compile(ast.Module([node], []), "main.py", "exec"), namespace)
    return namespace[name]


class DiscordReplies(unittest.TestCase):
    def test_the_bot_never_pings_everyone_or_roles(self):
        [bot] = [n for n in ast.walk(TREE) if isinstance(n, ast.Call)
                 and getattr(n.func, "attr", None) == "Bot"]
        mentions = {k.arg: k.value for k in bot.keywords}.get("allowed_mentions")
        self.assertIsNotNone(mentions, "commands.Bot has no allowed_mentions")
        flags = {k.arg: k.value.value for k in mentions.keywords}
        self.assertEqual((flags.get("everyone"), flags.get("roles")), (False, False))

    def test_model_replies_go_through_send_reply(self):
        raw = [n for n in ast.walk(TREE) if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "send"
               and n.args and isinstance(n.args[0], ast.Name) and n.args[0].id == "response"]
        self.assertEqual(raw, [])

    def test_long_replies_are_split_and_bounded(self):
        chunks = _function("reply_chunks")
        lines = "\n".join(f"line {i:04d} " + "x" * 90 for i in range(60))
        parts = chunks(lines)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(0 < len(p) <= 2000 for p in parts))
        self.assertTrue(all(p.startswith("line ") for p in parts))
        self.assertEqual("\n".join(parts), lines)
        self.assertEqual(chunks("short"), ["short"])
        flood = chunks("y" * 50000)
        self.assertEqual(len(flood), 4)
        self.assertTrue(flood[-1].endswith("(reply shortened)") and len(flood[-1]) <= 2000)


if __name__ == "__main__":
    unittest.main()
