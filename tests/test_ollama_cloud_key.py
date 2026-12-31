"""#93, owner 2026-12-30: Gemma 31B on Ollama Cloud with his own key. Nothing here
reaches the network."""
import asyncio
import contextlib
import io
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests

import sarah_ctl
from modules import backup, ollama_key
from modules.health import RuntimeHealth
from modules.llmClient import DECISION_SCHEMA, OLLAMA_CLOUD_URL, OLLAMA_KEY_REFUSED, USAGE_LIMIT, LLMClient
from modules.tools.tool_orchestrator import ToolOrchestrator

KEY = "fixture0123456789abcdef.FixtureKeyFixtureKey"


class Reply:
    def __init__(self, status=200, body=None):
        self.status_code, self.body = status, body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError("refused", response=self)

    def json(self):
        return self.body


class Case(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.folder / "state-root"
        self.enterContext(patch.dict(os.environ, HOME=str(self.folder), SARAH_STATE_DIR=str(self.root)))
        self.calls = []
        self.replies = {"/api/me": Reply(body={"plan": "pro"}),
                        "/api/tags": Reply(body={"models": [{"name": "gemma4:31b"}]}),
                        "/api/generate": Reply(body={"response": "ready", "done": True, "done_reason": "stop"})}
        case = self

        class Session:
            trust_env = True

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def request(self, method, url, **kwargs):
                case.calls.append({"url": url, "trust_env": self.trust_env, **kwargs})
                return case.replies[url.removeprefix(OLLAMA_CLOUD_URL)]

        self.enterContext(patch("modules.llmClient.requests.Session", Session))
        self.gemma = LLMClient(model="gemma4:31b-cloud", api_type="ollama-cloud", num_ctx=8192)

    def ctl(self, *arguments, typed=None):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "ollama-key", *arguments]), \
                patch("sarah_ctl.getpass.getpass", return_value=typed), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sarah_ctl.main()
        self.assertNotIn(KEY, out.getvalue())
        return code, out.getvalue()


class Gemma(Case):
    def test_a_reply_goes_to_ollama_cloud_with_the_key(self):
        ollama_key.save(KEY)
        self.assertEqual(self.gemma._sync_generate("PROMPT"), "ready")
        (call,) = self.calls
        self.assertEqual(call["url"], "https://ollama.com/api/generate")
        self.assertEqual(call["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertEqual((call["trust_env"], call["allow_redirects"]), (False, False))
        self.assertEqual(call["json"], {"model": "gemma4:31b", "prompt": "PROMPT", "stream": False})

    def test_a_decision_is_held_to_the_schema(self):
        ollama_key.save(KEY)
        asyncio.run(self.gemma.generate_decision("x"))
        self.assertEqual(self.calls[0]["json"]["format"], DECISION_SCHEMA)
        self.assertEqual(self.gemma.capability_gaps("decide"), [])

    def test_failures_are_named_and_never_answers(self):
        self.assertEqual(self.gemma._sync_generate("x"), OLLAMA_KEY_REFUSED)
        self.assertEqual(self.calls, [])
        ollama_key.save(KEY)
        unfinished = {"response": "half", "done": True, "done_reason": "length"}
        for reply, expected in ((Reply(401), OLLAMA_KEY_REFUSED), (Reply(429), USAGE_LIMIT),
                                (Reply(500), "Error:"), (Reply(302), "Error:"), (Reply(body=[]), "Error:"),
                                (Reply(body={"error": "x"}), "Error:"), (Reply(body=unfinished), "Error:")):
            with self.subTest(status=reply.status_code, body=reply.body):
                self.replies["/api/generate"] = reply
                self.assertTrue(self.gemma._sync_generate("x").startswith(expected))

    def test_the_screen_stays_local(self):
        self.assertEqual((self.gemma.route, self.gemma.is_local), ("cloud", False))
        self.assertFalse(ToolOrchestrator(self.gemma, character_id="audit").local_data_allowed)
        with self.assertRaises(RuntimeError):
            asyncio.run(self.gemma.describe_image("aW1hZ2U=", "describe"))
        self.assertEqual(LLMClient(model=" ", api_type="ollama-cloud").route, "unsupported")

    def test_health_asks_about_the_key_because_the_model_list_is_public(self):
        def status():
            health = RuntimeHealth(self.gemma, "audit")
            asyncio.run(health._check(True))
            return health.status["model_status"]

        self.assertEqual(status(), "signed_out")
        ollama_key.save(KEY)
        self.assertEqual(status(), "ok")
        self.replies["/api/tags"] = Reply(body={"models": []})
        self.assertEqual(status(), "missing")
        self.replies["/api/me"] = Reply(401)
        self.assertEqual(status(), "signed_out")
        self.replies["/api/me"] = Reply(500)
        self.assertEqual(status(), "failed")

    def test_the_key_is_never_logged_returned_or_backed_up(self):
        ollama_key.save(KEY)
        self.replies["/api/generate"] = Reply(500)
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("LLMClient").debug("start")
            reply = asyncio.run(ToolOrchestrator(self.gemma, character_id="audit").process_request("hello"))
        self.assertNotIn(KEY, reply + "\n".join(logs.output))
        copy = backup.create_backup(self.folder / "copy")
        for path in (*self.root.rglob("*"), *Path(copy).rglob("*")):
            if path.is_file() and path != self.root / ollama_key.NAME:
                self.assertNotIn(KEY.encode(), path.read_bytes(), path)
        self.assertIn(ollama_key.NAME, json.loads((Path(copy) / backup.MANIFEST).read_text())["excluded"])


class Command(Case):
    def test_a_typed_key_is_checked_and_saved_privately(self):
        self.assertEqual(self.ctl(typed=KEY)[0], 0)
        self.assertEqual(ollama_key.read(), KEY)
        self.assertEqual((self.root / ollama_key.NAME).stat().st_mode & 0o777, 0o600)
        self.assertEqual([path.name for path in self.root.iterdir()], [ollama_key.NAME])

    def test_a_file_may_name_the_key(self):
        path = self.folder / "S.A.R.A.H api Key.env"
        for text in (KEY, f"OLLAMA_API_KEY={KEY}\n", f'\ufeffOLLAMA_API_KEY = "{KEY}"', f"api key: {KEY}"):
            with self.subTest(text=text.replace(KEY, "<key>")):
                path.write_text(text, encoding="utf-8")
                ollama_key.forget()
                self.assertEqual(self.ctl("--file", str(path))[0], 0)
                self.assertEqual(ollama_key.read(), KEY)
                self.assertTrue(path.exists())

    def test_a_bad_or_refused_key_keeps_the_old_one(self):
        ollama_key.save(KEY)
        for typed in ("", "short", "two words here", f"{KEY}\n{KEY}"):
            with self.subTest(length=len(typed)):
                self.assertEqual(self.ctl(typed=typed)[0], 1)
        for status, words in ((401, "refused"), (500, "could not be reached")):
            self.replies["/api/me"] = Reply(status)
            code, out = self.ctl(typed="another-fixture-key-000")
            self.assertEqual(code, 1)
            self.assertIn(words, out)
        self.assertEqual(ollama_key.read(), KEY)

    def test_forget_and_status(self):
        with patch.object(LLMClient, "from_node_config", return_value=self.gemma):
            self.assertIn("Ollama key: missing", sarah_ctl._model_status())
            ollama_key.save(KEY)
            line = sarah_ctl._model_status()
        self.assertIn("Ollama key: saved", line)
        self.assertNotIn(KEY, line)
        self.assertEqual(self.ctl("--forget")[0], 0)
        self.assertIsNone(ollama_key.read())


if __name__ == "__main__":
    unittest.main()
