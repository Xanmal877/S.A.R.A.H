"""Owner, 2026-12-24: "Just use Luna 6.1 or the latest Luna from OpenAI".

Luna reasons through this machine's Codex sign-in, a cloud route: chat and goals
only; screen, clipboard and files stay local (#15, #26).
"""
import asyncio
import base64
import json
import logging
import os
import tempfile
import unittest
from unittest.mock import patch

import requests

from modules.health import RuntimeHealth
import time

from modules.llmClient import CODEX_SIGNED_OUT, CODEX_URL, USAGE_LIMIT, LLMClient, codex_sign_in
from modules.tools.tool_orchestrator import ToolOrchestrator

LUNA = "gpt-6-luna"


def _jwt(claims):
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{part}.signature"


TOKEN = _jwt({"https://api.openai.com/auth": {"chatgpt_account_id": "acct-fixture"}})


def _sse(*events):
    return [f"data: {json.dumps(event)}" for event in events] + [""]


class _Response:
    def __init__(self, status=200, lines=(), body=None):
        self.status_code = status
        self.lines = list(lines)
        self.body = body
        self.encoding = None

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"{self.status_code} Client Error", response=self)

    def json(self):
        return self.body

    def iter_content(self, chunk_size=None, decode_unicode=False):
        if getattr(self, "chunks", None) is not None:
            return iter(self.chunks)
        return (line + "\n" for line in self.lines)


class _Session:
    def __init__(self, response, calls):
        self.response, self.calls, self.trust_env = response, calls, True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def request(self, method, url, **kwargs):
        self.calls.append({"method": method, "url": url, "trust_env": self.trust_env, **kwargs})
        return self.response


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, CODEX_HOME=self.home,
                                     SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())))
        self.calls = []
        self.response = _Response(lines=_sse({"type": "response.output_text.delta", "delta": "rea"},
                                             {"type": "response.output_text.delta", "delta": "dy"},
                                             {"type": "response.completed"}))
        self.enterContext(patch("modules.llmClient.requests.Session",
                                side_effect=lambda: _Session(self.response, self.calls)))

    def sign_in(self, token=TOKEN):
        with open(os.path.join(self.home, "auth.json"), "w", encoding="utf-8") as handle:
            json.dump({"tokens": {"access_token": token, "refresh_token": "never-used"}}, handle)


class Route(unittest.TestCase):
    def test_luna_is_a_cloud_route_to_openai_only(self):
        for base in ("http://localhost:11434", "https://example.invalid"):
            client = LLMClient(model=LUNA, api_type="openai-codex", base_url=base)
            self.assertEqual(client.route, "cloud")
            self.assertFalse(client.is_local)
            self.assertIn(f"endpoint={CODEX_URL}", client.describe_runtime())
            self.assertIn("screen, clipboard, files and logs stay local", client.describe_runtime())
            self.assertEqual(client.capability_gaps("decide"), [])

    def test_no_model_or_an_unknown_api_is_never_local(self):
        self.assertEqual(LLMClient(model=" ", api_type="openai-codex").route, "unsupported")
        self.assertEqual(LLMClient(model="gemma4:e4b", api_type="something-else").route, "unsupported")

    def test_screen_clipboard_and_files_stay_local(self):
        client = LLMClient(model=LUNA, api_type="openai-codex")
        self.assertFalse(ToolOrchestrator(client, character_id="audit").local_data_allowed)
        with self.assertRaises(RuntimeError):
            asyncio.run(client.describe_image("aW1hZ2U=", "describe"))


class Generate(_Fixture):
    def test_a_reply_goes_to_openai_with_the_sign_in(self):
        self.sign_in()
        reply = LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("PROMPT FIXTURE")
        self.assertEqual(reply, "ready")
        (call,) = self.calls
        self.assertEqual((call["method"], call["url"]), ("POST", CODEX_URL + "/responses"))
        self.assertFalse(call["trust_env"])
        self.assertFalse(call["allow_redirects"])
        self.assertEqual(call["headers"]["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual(call["headers"]["ChatGPT-Account-ID"], "acct-fixture")
        self.assertEqual(call["headers"]["originator"], "sarah")
        body = call["json"]
        self.assertEqual((body["model"], body["store"], body["stream"]), (LUNA, False, True))
        self.assertEqual(body["input"][0]["content"][0]["text"], "PROMPT FIXTURE")
        self.assertNotIn("text", body)

    def test_a_decision_asks_for_json(self):
        self.sign_in()
        self.response.lines = _sse({"type": "response.output_text.done", "text": '{"final_answer": "ok"}'},
                                   {"type": "response.completed"})
        reply = asyncio.run(LLMClient(model=LUNA, api_type="openai-codex").generate_decision("Reply as JSON."))
        self.assertEqual(json.loads(reply), {"final_answer": "ok"})
        self.assertEqual(self.calls[0]["json"]["text"], {"format": {"type": "json_object"}})

    def test_without_a_sign_in_nothing_is_sent(self):
        self.assertEqual(LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("x"), CODEX_SIGNED_OUT)
        self.sign_in(token="not-a-jwt")
        self.assertEqual(LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("x"), CODEX_SIGNED_OUT)
        self.assertEqual(self.calls, [])

    def test_refusals_are_named(self):
        self.sign_in()
        client = LLMClient(model=LUNA, api_type="openai-codex")
        self.response = _Response(status=401)
        self.assertEqual(client._sync_generate("x"), CODEX_SIGNED_OUT)
        reply = asyncio.run(ToolOrchestrator(client, character_id="audit").process_request("hello"))
        self.assertTrue(reply.startswith("Error: Model request failed: OpenAI refused"))
        self.assertIn("codex login", reply)
        self.response = _Response(status=429)
        self.assertEqual(client._sync_generate("x"), USAGE_LIMIT)

    def test_a_reply_that_streams_too_long_is_cut_off(self):
        self.sign_in()
        clock = iter(range(0, 10_000, 50))
        self.response.lines = _sse(*({"type": "response.output_text.delta", "delta": "x"} for _ in range(10)))
        with patch("modules.llmClient.time.monotonic", side_effect=lambda: next(clock)):
            reply = LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("x")
        self.assertEqual(reply, "Error: LLM request timed out.")

    def test_lines_split_across_chunks_still_parse(self):
        self.sign_in()
        text = "\n".join(_sse({"type": "response.output_text.done", "text": "whole"}, {"type": "response.completed"}))
        self.response.chunks = [text[i:i + 7] for i in range(0, len(text), 7)]
        self.assertEqual(LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("x"), "whole")

    def test_a_trickle_without_line_breaks_is_cut_off(self):
        self.sign_in()
        clock = iter(range(0, 10_000, 50))
        self.response.chunks = ["d" for _ in range(10)]
        with patch("modules.llmClient.time.monotonic", side_effect=lambda: next(clock)):
            reply = LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("x")
        self.assertEqual(reply, "Error: LLM request timed out.")

    def test_an_unfinished_reply_is_not_an_answer(self):
        """Luna review: a response.incomplete reply was returned as if it were complete."""
        self.sign_in()
        for tail in ({"type": "response.incomplete"}, None):
            with self.subTest(tail=tail):
                events = [{"type": "response.output_text.delta", "delta": '{"final_answer": "ha'}]
                self.response.lines = _sse(*events, *([tail] if tail else []))
                reply = LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("x", decision=True)
                self.assertTrue(reply.startswith("Error:"), reply)

    def test_a_failed_response_is_an_error_not_an_answer(self):
        self.sign_in()
        self.response.lines = _sse({"type": "response.output_text.delta", "delta": "partial"},
                                   {"type": "response.failed", "response": {"error": {"message": "PRIVATE"}}})
        reply = LLMClient(model=LUNA, api_type="openai-codex")._sync_generate("x")
        self.assertTrue(reply.startswith("Error:"))
        self.assertNotIn("PRIVATE", reply)

    def test_the_sign_in_is_never_logged_or_returned(self):
        self.sign_in()
        self.response = _Response(status=500)
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("LLMClient").debug("start")
            reply = asyncio.run(ToolOrchestrator(LLMClient(model=LUNA, api_type="openai-codex"),
                                                 character_id="audit").process_request("hello"))
        self.assertNotIn(TOKEN, reply)
        self.assertNotIn(TOKEN, "\n".join(logs.output))


class SignIn(_Fixture):
    def test_the_status_says_how_long_the_sign_in_lasts(self):
        self.assertEqual(codex_sign_in(), "missing (run `codex login`)")
        self.sign_in(_jwt({"exp": time.time() + 30 * 3600}))
        self.assertEqual(codex_sign_in(), "valid for 30 h")
        self.sign_in(_jwt({"exp": time.time() - 60}))
        self.assertEqual(codex_sign_in(), "expired (run `codex login`)")
        self.sign_in(TOKEN)
        self.assertEqual(codex_sign_in(), "present, expiry unknown")
        self.assertEqual(self.calls, [])

    def test_sarah_ctl_status_shows_it(self):
        import sarah_ctl
        self.sign_in(_jwt({"exp": time.time() + 5 * 3600}))
        with patch.object(LLMClient, "from_node_config", return_value=LLMClient(model=LUNA, api_type="openai-codex")):
            line = sarah_ctl._model_status()
        self.assertIn("; Codex sign-in: valid for 5 h", line)
        self.assertNotIn("eyJ", line)


class Health(_Fixture):
    def status(self):
        health = RuntimeHealth(LLMClient(model=LUNA, api_type="openai-codex"), "audit")
        asyncio.run(health._check(True))
        return health.status["model_status"]

    def test_the_model_list_decides(self):
        self.sign_in()
        self.response = _Response(body={"models": [{"slug": "gpt-5.6-luna"}, {"slug": LUNA}]})
        self.assertEqual(self.status(), "ok")
        self.assertEqual((self.calls[0]["method"], self.calls[0]["url"]),
                         ("GET", CODEX_URL + "/models?client_version=99.0.0"))
        self.response = _Response(body={"models": [{"slug": "gpt-5.6-luna"}]})
        self.assertEqual(self.status(), "missing")
        self.response = _Response(status=401)
        self.assertEqual(self.status(), "failed")

    def test_signed_out_fails_without_contacting_anyone(self):
        self.assertEqual(self.status(), "failed")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
