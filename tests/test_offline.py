"""#122: plain recovery for every model failure, work without a model, a model change
by command, and the same Sarah across a swap. No model or network is used."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import requests

from modules import audit_log, llmClient, operator_stop, recovery, usage
from modules.files import shared
from modules.hive import config as hive_config
from modules.inbox import store as inbox
from modules.llmClient import LLMClient
from modules.soul.action_proposals import get_action_proposal_store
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


class WithoutModel(Home):
    def cli(self, *lines, reply=requests.exceptions.ConnectionError()):
        """Run the interactive CLI on `lines`; returns (what it printed, model requests)."""
        import io
        import sarah_cli

        behaviour = {"side_effect": reply} if isinstance(reply, BaseException) else {"return_value": reply}
        printed = io.StringIO()
        with patch.object(LLMClient, "from_node_config", return_value=LLMClient(model=LOCAL)), \
                patch.object(LLMClient, "_request_local", **behaviour) as request, \
                patch("builtins.input", side_effect=[*lines, "quit"]), \
                patch.object(sarah_cli.tts, "speak", AsyncMock()), patch("sys.stdout", printed):
            asyncio.run(sarah_cli.run_interactive())
        return printed.getvalue(), request.call_count

    def items(self):
        return inbox.items("sarah", inbox.OPERATOR)

    def test_fixed_phrases_work_and_say_there_is_no_model(self):
        out, asked = self.cli("note buy milk", "task call Ada", "idea a red door", "my list", "done 2")
        self.assertEqual([(i["kind"], i["text"], i["state"]) for i in self.items()],
                         [("note", "buy milk", "open"), ("task", "call Ada", "done"),
                          ("idea", "a red door", "open")])
        self.assertEqual(out.count("I am answering without my model. "), 5)
        self.assertEqual(asked, 5)

    def test_brief_files_and_status_answer(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        Path(folder, "plan.txt").write_text("the blue kettle\n")
        shared.share(folder, False)
        out, _ = self.cli("brief", "find plan", "search kettle", "status")
        for part in ("plan.txt", "plan.txt:1: the blue kettle", "model route:"):
            self.assertIn(part, out)

    def test_a_working_model_is_never_bypassed(self):
        reply = {"response": '{"final_answer": "the model speaks"}'}
        out, _ = self.cli("note buy milk", "my list", reply=reply)
        self.assertEqual(out.count("the model speaks"), 2)
        self.assertEqual(self.items(), [])

    def test_approval_and_memory_are_not_done_without_the_model(self):
        store = get_action_proposal_store("sarah")
        proposal = store.propose("restart_service", {"service": "x"}, rationale="why", evidence="seen")
        out, _ = self.cli(f"approve {proposal}", "remember I like tea")
        self.assertEqual(store.get(proposal)["status"], "proposed")
        self.assertNotIn("I am answering without my model", out)
        self.assertEqual(self.items(), [])

    def test_lost_words_are_offered_as_a_note_and_never_sent_later(self):
        out, asked = self.cli("tell me about owls", "yes")
        self.assertIn("I have not kept what you said, and I will not send it later.", out)
        self.assertEqual([i["text"] for i in self.items()], ["tell me about owls"])
        self.assertEqual(asked, 1)
        out, _ = self.cli("tell me about bats", "no")
        self.assertIn("Not kept.", out)
        self.assertEqual(len(self.items()), 1)

    def test_a_stop_is_said_and_nothing_is_done_in_its_place(self):
        operator_stop.stop("test", by="operator")
        out, asked = self.cli("note buy milk")
        self.assertIn(recovery.say("stopped"), out)
        self.assertEqual((asked, self.items()), (0, []))


class ModelChange(Home):
    def setUp(self):
        super().setUp()
        self.config = Path(self.root, "hive_config.json")
        self.config.write_text(json.dumps({"model": CLOUD, "api_type": "ollama", "port": 9999}))
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", str(self.config)))

    def ctl(self, *argv, installed=(LOCAL, CLOUD)):
        import io
        import sarah_ctl

        out = io.StringIO()
        tags = {"models": [{"name": name} for name in installed]}
        with patch.object(LLMClient, "_request_local", return_value=tags), \
                patch("sys.argv", ["sarah_ctl", *argv]), patch("sys.stdout", out), patch("sys.stderr", out):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def saved(self):
        return json.loads(self.config.read_text())

    def test_use_checks_keeps_records_and_back_returns(self):
        code, out = self.ctl("model", "use", LOCAL, "--api-type", "ollama")
        self.assertEqual((code, self.saved()["model"], self.saved()["port"]), (0, LOCAL, 9999))
        self.assertEqual(self.saved()["previous_model"]["model"], CLOUD)
        self.assertIn("runs on this computer", out)
        self.assertIn("sarah_ctl.py model back", out)
        code, out = self.ctl("model", "back")
        self.assertEqual((code, self.saved()["model"]), (0, CLOUD))
        self.assertIn("CLOUD model", out)
        self.assertIn("stay on this computer", out)
        changes = [r["result"] for r in audit_log.records() if r["subject"] == "model"]
        self.assertEqual(changes, [f"ollama:{LOCAL}", f"ollama:{CLOUD}"])

    def test_a_route_that_does_not_pass_the_check_changes_nothing(self):
        before = self.config.read_text()
        for argv, kind in ((("use", "absent:1b", "--api-type", "ollama"), "model_missing"),
                           (("use", LOCAL, "--api-type", "ollama", "--base-url", "http://192.0.2.1:1"), "blocked")):
            code, out = self.ctl("model", *argv)
            self.assertEqual(code, 1)
            self.assertIn(recovery.ROWS[kind].sentence, out)
        self.assertEqual(self.ctl("model", "back")[0], 1)
        self.assertEqual(self.config.read_text(), before)

    def test_show_names_the_present_model_and_a_broken_file_is_left(self):
        self.assertIn(CLOUD, self.ctl("model")[1])
        self.config.write_text("{")
        self.assertEqual(self.ctl("model", "use", LOCAL, "--api-type", "ollama")[0], 1)
        self.assertEqual(self.config.read_text(), "{")


if __name__ == "__main__":
    unittest.main()
