"""#92, owner 2026-12-30: "No, use Hermes." Luna runs on the sign-in Hermes keeps and
renews. A stand-in Hermes install is used; the real one is never touched."""
import asyncio
import base64
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import requests

from modules import hermes_sign_in
from modules.health import RuntimeHealth
from modules.llmClient import CODEX_URL, HERMES_SIGNED_OUT, LLMClient
from modules.tools.tool_orchestrator import ToolOrchestrator

LUNA = "gpt-6-luna"
RESOLVER = '''
import json, pathlib
HERE = pathlib.Path(__file__).resolve().parents[1]
print("a notice Hermes prints on import")
def resolve_codex_runtime_credentials(read_only=False, force_refresh=False):
    with open(HERE / "asked", "a") as log:
        log.write("look\\n" if read_only else "renew\\n" if force_refresh else "use\\n")
    fresh = HERE / "renewed.json"
    return json.loads((fresh if force_refresh and fresh.exists() else HERE / "answer.json").read_text())
'''


def jwt(lasts=3600, **claims):
    body = {"exp": time.time() + lasts, "https://api.openai.com/auth": {"chatgpt_account_id": "acct"}, **claims}
    return "head." + base64.urlsafe_b64encode(json.dumps(body).encode()).decode().rstrip("=") + ".sign"


class Reply:
    encoding = None

    def __init__(self, status=200, body=None):
        self.status_code, self.body = status, body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError("refused", response=self)

    def json(self):
        return self.body

    def iter_content(self, **_):
        yield 'data: {"type": "response.output_text.done", "text": "ready"}\ndata: {"type": "response.completed"}\n'


class Case(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), HERMES_HOME=str(self.home / "hermes"),
                                     CODEX_HOME=str(self.home / "none"), SARAH_STATE_DIR=str(self.home / "s")))
        for name in ("_held", "_refused", "_renewed_at"):
            self.enterContext(patch.object(hermes_sign_in, name, None))
        self.root = self.home / "hermes" / "hermes-agent"
        self.install(self.root)
        self.calls, self.reply = [], Reply()
        case = self

        class Session:
            trust_env = True

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def request(self, method, url, **kwargs):
                case.calls.append((url, kwargs["headers"]["Authorization"], self.trust_env))
                return case.reply

        self.enterContext(patch("modules.llmClient.requests.Session", Session))
        self.luna = LLMClient(model=LUNA, api_type="hermes")

    def install(self, root):
        (root / ".hermes/bin").mkdir(parents=True)
        (root / "hermes_cli").mkdir()
        (root / "hermes_bootstrap.py").touch()
        (root / "hermes_cli/__init__.py").touch()
        (root / "hermes_cli/auth_codex.py").write_text(RESOLVER)
        launcher = root / ".hermes/bin/hermes"
        launcher.write_text(f"#!/bin/sh\necho '{json.dumps([sys.executable, '-I'])}'\n")
        launcher.chmod(0o700)

    def answer(self, token, url=CODEX_URL):
        (self.root / "answer.json").write_text(json.dumps({"api_key": token, "base_url": url}))

    def asked(self):
        log = self.root / "asked"
        return log.read_text().split() if log.exists() else []


class Luna(Case):
    def test_it_answers_with_hermes_sign_in_and_asks_once(self):
        token = jwt()
        self.answer(token)
        self.assertEqual([self.luna._sync_generate("x"), self.luna._sync_generate("y")], ["ready", "ready"])
        self.assertEqual(self.calls, [(CODEX_URL + "/responses", f"Bearer {token}", False)] * 2)
        self.assertEqual(self.asked(), ["use"])

    def test_a_sign_in_about_to_end_is_asked_for_again(self):
        self.answer(jwt(lasts=60))
        self.luna._sync_generate("x")
        fresh = jwt(lasts=7200)
        self.answer(fresh)
        self.luna._sync_generate("x")
        self.assertEqual(self.calls[-1][1], f"Bearer {fresh}")

    def test_a_refused_sign_in_is_named_and_not_reused(self):
        self.answer(jwt())
        self.reply = Reply(status=401)
        self.assertEqual(self.luna._sync_generate("x"), HERMES_SIGNED_OUT)
        self.assertEqual(self.asked(), ["use", "use", "renew"])
        self.assertEqual(self.luna._sync_generate("x"), HERMES_SIGNED_OUT)
        self.assertEqual((self.asked().count("renew"), len(self.calls)), (1, 1))  # not again for ten minutes
        self.reply = Reply()
        self.answer(jwt(lasts=7200))
        self.assertEqual(self.luna._sync_generate("x"), "ready")

    def test_a_sign_in_ended_early_is_renewed_and_the_request_goes_through(self):
        """OpenAI answered token_expired eight days before the token's own date (January 1)."""
        dead, fresh = jwt(), jwt(lasts=7200)
        self.answer(dead)
        (self.root / "renewed.json").write_text(json.dumps({"api_key": fresh, "base_url": CODEX_URL}))
        real = self.luna._codex_lines

        def lines(token, *args):
            self.reply = Reply(status=401) if token == dead else Reply()
            return real(token, *args)
        with patch.object(self.luna, "_codex_lines", lines):
            self.assertEqual(self.luna._sync_generate("x"), "ready")
        self.assertEqual([call[1] for call in self.calls], [f"Bearer {dead}", f"Bearer {fresh}"])
        self.assertEqual(self.asked(), ["use", "use", "renew"])

    def test_nothing_is_sent_without_a_usable_sign_in(self):
        for token, url in ((None, CODEX_URL), ("not-a-jwt", CODEX_URL), (jwt(), "https://example.invalid")):
            with self.subTest(token=str(token)[:9], url=url):
                self.answer(token, url)
                self.assertEqual(self.luna._sync_generate("x"), HERMES_SIGNED_OUT)
        (self.root / "answer.json").unlink()
        self.assertEqual(self.luna._sync_generate("x"), HERMES_SIGNED_OUT)
        (self.root / ".hermes/bin/hermes").unlink()
        self.assertEqual(self.luna._sync_generate("x"), HERMES_SIGNED_OUT)
        self.assertEqual(self.calls, [])

    def test_a_profile_home_falls_back_to_the_default_install(self):
        self.root = self.home / ".hermes" / "hermes-agent"
        self.install(self.root)
        self.answer(jwt())
        with patch.dict(os.environ, HERMES_HOME=str(self.home / ".hermes/profiles/x")):
            self.assertEqual(self.luna._sync_generate("x"), "ready")

    def test_it_is_a_cloud_route_so_the_screen_stays_local(self):
        self.assertEqual((self.luna.route, self.luna.is_local, self.luna.capability_gaps("decide")),
                         ("cloud", False, []))
        self.assertFalse(ToolOrchestrator(self.luna, character_id="audit").local_data_allowed)
        with self.assertRaises(RuntimeError):
            asyncio.run(self.luna.describe_image("aW1hZ2U=", "describe"))

    def test_the_sign_in_is_never_logged_returned_or_stored(self):
        token = jwt()
        self.answer(token)
        self.reply = Reply(status=500)
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("LLMClient").debug("start")
            reply = asyncio.run(ToolOrchestrator(self.luna, character_id="audit").process_request("hello"))
        self.assertNotIn(token, reply + "\n".join(logs.output))
        for path in self.home.rglob("*"):
            if path.is_file() and path.name != "answer.json":
                self.assertNotIn(token.encode(), path.read_bytes(), path)


class Status(Case):
    def test_health_uses_the_model_list(self):
        self.answer(jwt())
        self.reply = Reply(body={"models": [{"slug": LUNA}]})
        health = RuntimeHealth(self.luna, "audit")
        asyncio.run(health._check(True))
        self.assertEqual(health.status["model_status"], "ok")

    def test_sarah_ctl_shows_it_without_renewing(self):
        import sarah_ctl
        self.answer(jwt(lasts=5 * 3600 + 60))
        with patch.object(LLMClient, "from_node_config", return_value=self.luna):
            line = sarah_ctl._model_status()
        self.assertIn("through this machine's Hermes sign-in", line)
        self.assertIn("; Hermes sign-in: valid for 5 h", line)
        self.assertNotIn("head.", line)
        self.assertEqual((self.asked(), self.calls), (["look"], []))


if __name__ == "__main__":
    unittest.main()
