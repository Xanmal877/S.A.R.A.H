"""The Discord bot replies with this node's configured model (Luna on the
owner's desktop) like every other entry point, not a hard-coded local
Ollama "gemma4"; OllamaModel still names a local model explicitly.
discord/main.py cannot be imported here (bot packages, start-up checks), so
the two pieces that decide the model are run from its source."""
import ast
import os
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = (Path(__file__).resolve().parents[1] / "discord" / "main.py").read_text(encoding="utf-8")
TREE = ast.parse(SOURCE)


class _Client:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    @classmethod
    def from_node_config(cls):
        return cls(node=True)


def _run(node, env):
    namespace = {"os": os, "LLMClient": _Client}
    with patch.dict(os.environ, env, clear=True):
        exec(compile(ast.Module([node], []), "discord/main.py", "exec"), namespace)
    return namespace


class DiscordModel(unittest.TestCase):
    def node(self, test):
        found = [n for n in TREE.body if test(n)]
        self.assertEqual(len(found), 1)
        return found[0]

    def default_model(self, env):
        node = self.node(lambda n: isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "DEFAULT_MODEL")
        return _run(node, env)["DEFAULT_MODEL"]

    def test_no_override_means_the_node_model(self):
        self.assertIsNone(self.default_model({}))
        self.assertIsNone(self.default_model({"OllamaModel": ""}))
        self.assertEqual(self.default_model({"OllamaModel": "ornith-1.5:9b"}), "ornith-1.5:9b")

    def test_reply_client_follows_the_node_unless_a_model_is_named(self):
        node = self.node(lambda n: isinstance(n, ast.FunctionDef) and n.name == "reply_client")
        reply_client = _run(node, {})["reply_client"]
        self.assertEqual(reply_client(None).kwargs, {"node": True})
        self.assertEqual(reply_client("ornith-1.5:9b").kwargs, {"model": "ornith-1.5:9b", "api_type": "ollama"})

    def test_replies_use_reply_client(self):
        generate = self.node(lambda n: isinstance(n, ast.AsyncFunctionDef) and n.name == "GenerateResponse")
        calls = [getattr(c.func, "id", getattr(c.func, "attr", None)) for c in ast.walk(generate)
                 if isinstance(c, ast.Call)]
        self.assertIn("reply_client", calls)
        self.assertNotIn("LLMClient", calls)


if __name__ == "__main__":
    unittest.main()
