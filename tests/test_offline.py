"""#122: plain recovery for every model failure, work without a model, a model change
by command, and the same Sarah across a swap. No model or network is used."""
import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

import requests

from modules import llmClient, operator_stop, recovery, usage
from modules.llmClient import LLMClient
from modules.tools.tool_orchestrator import ToolOrchestrator

LOCAL = "gemma4:e4b"
CLOUD = "deepseek-v4-flash:cloud"


class Home(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=self.root))


def _http(status):
    response = requests.Response()
    response.status_code = status
    return requests.exceptions.HTTPError(f"{status} {'Server' if status >= 500 else 'Client'} Error: x",
                                         response=response)


class Table(Home):
    def test_every_named_error_has_a_row(self):
        self.assertEqual(set(llmClient.NAMED_ERRORS) - set(recovery.NAMED), set())
        self.assertEqual(set(recovery.NAMED.values()) - set(recovery.ROWS), set())

    def test_every_row_says_one_sentence_and_whether_to_try_again(self):
        for kind, row in recovery.ROWS.items():
            with self.subTest(kind=kind):
                self.assertTrue(row.sentence.endswith(".") and row.again.endswith("."))
                self.assertEqual(row.step in recovery.say(kind), True)
                self.assertNotIn("`", recovery.say(kind, step=False))

    def failed(self, client, error):
        with patch.object(LLMClient, "_request_local", side_effect=error):
            recovery.forget()
            recovery.watch(client)

            async def ask():
                await ToolOrchestrator(client, character_id="audit").process_request("fixture")
                return recovery.explain(client)
            return asyncio.run(ask())

    def test_real_failures_are_told_apart(self):
        cases = {"timeout": requests.exceptions.Timeout(), "server_down": requests.exceptions.ConnectionError(),
                 "model_missing": _http(404), "server_error": _http(500), "ollama_signed_out": _http(401),
                 "usage_limit": _http(429), "other": _http(418)}
        for kind, error in cases.items():
            with self.subTest(kind=kind):
                self.assertEqual(self.failed(LLMClient(model=LOCAL), error), recovery.say(kind))

    def test_an_unreachable_cloud_names_the_network_the_name_or_the_server(self):
        client = LLMClient(model="gemma4:31b", api_type="ollama-cloud")
        reply = "Error: Failed to connect to the LLM server."
        with patch.object(recovery, "_has_network", return_value=False):
            self.assertEqual(recovery.classify(reply, client), "no_network")
        with patch.object(recovery, "_has_network", return_value=True):
            with patch("socket.getaddrinfo", side_effect=OSError):
                self.assertEqual(recovery.classify(reply, client), "dns")
            with patch("socket.getaddrinfo", return_value=[]):
                self.assertEqual(recovery.classify(reply, client), "unreachable")

    def test_configuration_and_stop_have_rows_too(self):
        self.assertEqual(recovery.classify("Error: local-only", LLMClient(model="")), "no_model")
        self.assertEqual(recovery.classify("Error: x", LLMClient("http://192.0.2.1:1", LOCAL)), "blocked")
        self.assertEqual(recovery.classify(operator_stop.PREFIX + "x", LLMClient(model=LOCAL)), "stopped")
        unfinished = "Error: HTTP request failed: the model did not finish its reply"
        self.assertEqual(recovery.classify(unfinished, LLMClient(model=LOCAL)), "unfinished")
        self.assertEqual(recovery.classify(usage.ALL_LIMIT, LLMClient(model=LOCAL)), "owner_limit")

    def test_status_doctor_and_panel_use_the_table(self):
        import sarah_ctl
        from modules.doctor import reach
        from modules.panel import words

        client = LLMClient(model="gemma4:31b", api_type="ollama-cloud")
        sentence = recovery.ROWS["ollama_key"].sentence
        with patch.object(LLMClient, "from_node_config", return_value=client), \
                patch("modules.ollama_key.read", return_value=None):
            self.assertIn(sentence, sarah_ctl._model_status())
            self.assertIn(sentence, words.model_line(client, False))
            self.assertIn(sentence, [finding.text for finding in reach.model_route(None)])


if __name__ == "__main__":
    unittest.main()
