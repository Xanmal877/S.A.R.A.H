"""Owner ruling 2026-12-24 (#15): "Cloud is fine for chat and goals, screen stays local."."""
import asyncio
import functools
import json

import requests
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine
from modules.health import RuntimeHealth
from modules.hive.core import HiveCore
from modules.llmClient import LLMClient
from modules.context import character_scope
from modules.soul.action_proposals import get_action_proposal_store
from modules.tools.tool_orchestrator import (COMMAND_TOOLS, LOCAL_ONLY_TOOLS, LOCAL_PAGE_REFUSAL, ToolOrchestrator,
                                             command_output_withheld, local_only_refusal)
from modules.tools.tool_registry import registry

CLOUD = "deepseek-v4-flash:cloud"


class _Decisions:
    def __init__(self, *decisions, is_local=None):
        self.prompts = []
        self._decisions = [json.dumps(d) for d in decisions]
        if is_local is not None:
            self.is_local = is_local

    async def generate_decision(self, prompt):
        self.prompts.append(prompt)
        return self._decisions.pop(0)


class Routes(unittest.TestCase):
    def test_each_configuration_has_one_route(self):
        cases = {
            ("http://localhost:11434", "gemma4:e4b", "ollama"): "local",
            ("http://localhost:11434", CLOUD, "ollama"): "cloud",
            ("http://127.0.0.1:11434", "x-cloud", "ollama"): "cloud",
            ("http://192.0.2.1:11434", CLOUD, "ollama"): "unsupported",
            ("http://192.0.2.1:11434", "gemma4:e4b", "ollama"): "unsupported",
            ("http://localhost:8080", "x:cloud", "openai"): "unsupported",
        }
        for (base, model, api), route in cases.items():
            with self.subTest(base=base, model=model, api=api):
                client = LLMClient(base, model, api_type=api)
                self.assertEqual(client.route, route)
                self.assertEqual(client.is_local, route == "local")

    def test_cloud_text_goes_to_this_machines_ollama_and_images_never_leave(self):
        client = LLMClient(model=CLOUD)
        with patch.object(LLMClient, "_request_local", return_value={"response": "hi"}) as request:
            self.assertEqual(asyncio.run(client.generate_decision("fixture")), "hi")
            with self.assertRaisesRegex(RuntimeError, "not local"):
                asyncio.run(client.describe_image("aW1hZ2U=", "fixture"))
        self.assertEqual(request.call_count, 1)
        method, url = request.call_args.args[:2]
        self.assertEqual((method, url), ("POST", "http://127.0.0.1:11434/api/generate"))
        self.assertEqual(request.call_args.kwargs["payload"]["model"], CLOUD)

    def test_runtime_line_states_the_scope(self):
        self.assertIn("chat and goals only, screen stays local", LLMClient(model=CLOUD).describe_runtime())


class ModelErrors(unittest.TestCase):
    def reply_for(self, status):
        response = requests.Response()
        response.status_code = status
        error = requests.exceptions.HTTPError(f"{status} Client Error", response=response)
        client = LLMClient(model=CLOUD)
        with patch.object(LLMClient, "_request_local", side_effect=error), \
                patch.dict("os.environ", SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())):
            return asyncio.run(ToolOrchestrator(client, character_id="audit").process_request("fixture"))

    def test_an_unsigned_cloud_route_says_how_to_fix_it(self):
        reply = self.reply_for(401)
        self.assertTrue(reply.startswith("Error: Model request failed:"))
        self.assertIn("ollama signin", reply)

    def test_a_usage_limit_is_named(self):
        self.assertIn("usage limit", self.reply_for(429))

    def test_other_failures_stay_generic(self):
        self.assertEqual(self.reply_for(500), "Error: Model request failed. Check the local inference route.")


class Health(unittest.IsolatedAsyncioTestCase):
    async def test_a_cloud_model_listed_by_local_ollama_is_ok(self):
        health = RuntimeHealth(LLMClient(model=CLOUD), "audit")
        listed = {"models": [{"name": CLOUD}]}
        with patch("modules.health._storage_status", return_value="ok"), \
                patch.object(LLMClient, "_request_local", return_value=listed) as request:
            health.poll()
            await health._task
        self.assertEqual(health.status["model_status"], "ok")
        self.assertEqual(request.call_args_list[0].args[:2], ("GET", "http://127.0.0.1:11434/api/tags"))

    async def status_with(self, model, *replies):
        health = RuntimeHealth(LLMClient(model=model), "audit")
        with patch("modules.health._storage_status", return_value="ok"), \
                patch.object(LLMClient, "_request_local", side_effect=list(replies)) as request:
            health.poll()
            await health._task
        return health.status["model_status"], [c.args[:2] for c in request.call_args_list]

    @staticmethod
    def refused(status):
        response = requests.Response()
        response.status_code = status
        return requests.exceptions.HTTPError(f"{status} Client Error", response=response)

    async def test_an_ollama_that_is_not_signed_in_is_named(self):
        """#27 follow-up: KDXDesktop listed the cloud tag but refused every request with 401."""
        status, calls = await self.status_with(CLOUD, {"models": [{"name": CLOUD}]}, self.refused(401))
        self.assertEqual(status, "signed_out")
        self.assertEqual(calls[1], ("POST", "http://127.0.0.1:11434/api/me"))

    async def test_an_ollama_without_the_sign_in_check_stays_ok(self):
        status, _ = await self.status_with(CLOUD, {"models": [{"name": CLOUD}]}, self.refused(404))
        self.assertEqual(status, "ok")

    async def test_a_local_model_never_asks_about_the_sign_in(self):
        status, calls = await self.status_with("gemma4:e4b", {"models": [{"name": "gemma4:e4b"}]})
        self.assertEqual((status, len(calls)), ("ok", 1))

    def test_the_watchdog_counts_signed_out_as_broken(self):
        from modules.watchdog import component_outcomes
        degraded, line = component_outcomes({"model_status": "signed_out"})
        self.assertTrue(degraded)
        self.assertIn("model=signed_out", line)


class LocalOnlyTools(unittest.TestCase):
    """Owner rulings 2026-12-24: screen (#15), clipboard and files (#26), logs (#30) stay local."""

    def setUp(self):
        import modules.tools.init_tools  # noqa: F401
        self.calls = []
        for name in LOCAL_ONLY_TOOLS:
            entry = registry.get_tool(name)
            self.enterContext(patch.dict(entry, func=self.fake(name, entry["func"])))
        self.enterContext(patch.dict("os.environ", SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())))

    def fake(self, name, original):
        @functools.wraps(original)
        def fake(*args, **kwargs):
            self.calls.append(name)
            return f"PRIVATE {name} OUTPUT"
        return fake

    def ask(self, llm, name):
        args = {"repo_path": "/fixture"} if name.startswith("git_") else {}
        if name == "git_commit":
            args["message"] = "fixture"
        llm._decisions = [json.dumps({"tool": name, "args": args}), json.dumps({"final_answer": "done"})]
        orchestrator = ToolOrchestrator(llm, character_id="audit")
        return orchestrator, asyncio.run(orchestrator.process_request("fixture request"))

    def test_every_local_only_tool_is_registered(self):
        self.assertEqual(set(LOCAL_ONLY_TOOLS) - set(registry.list_tools()), set())
        self.assertLessEqual({"list_windows", "get_clipboard", "check_new_downloads", "git_diff",
                              "get_recent_logs", "container_logs"}, set(LOCAL_ONLY_TOOLS))

    def test_a_cloud_or_unknown_model_is_never_offered_or_given_them(self):
        for name in LOCAL_ONLY_TOOLS:
            for llm in (_Decisions(is_local=False), _Decisions()):
                with self.subTest(tool=name, is_local=getattr(llm, "is_local", "missing")):
                    self.calls.clear()
                    orchestrator, reply = self.ask(llm, name)
                    self.assertFalse(orchestrator.local_data_allowed)
                    self.assertNotIn(f"- {name}:", llm.prompts[-2])
                    self.assertIn(local_only_refusal(name), llm.prompts[-1])
                    self.assertNotIn("PRIVATE", "".join(llm.prompts))
                    self.assertEqual(self.calls, [])
                    self.assertEqual(reply, "done")

    def test_a_local_model_gets_them(self):
        for name in ("list_windows", "get_clipboard", "check_new_downloads"):
            with self.subTest(tool=name):
                llm = _Decisions(is_local=True)
                self.calls.clear()
                self.ask(llm, name)
                self.assertIn(f"- {name}:", llm.prompts[-2])
                self.assertIn(f"PRIVATE {name} OUTPUT", llm.prompts[-1])
                self.assertEqual(self.calls, [name])


class ServiceStatus(unittest.TestCase):
    """Owner 2026-12-24 (#30): "keep logs local too". systemctl status prints journal lines."""

    def test_status_carries_no_log_lines_and_takes_no_flags(self):
        from modules.system.services import ServiceManager
        with patch("modules.system.services.shell.run_argv", return_value="ok") as run:
            ServiceManager().status("sshd -n 50")
        self.assertEqual(run.call_args.args[0],
                         ["systemctl", "status", "--lines=0", "--no-pager", "--", "sshd", "-n", "50"])


class CommandOutput(unittest.IsolatedAsyncioTestCase):
    """Live chat 2026-12-24: with the file tools withheld, Luna proposed `find ~/Downloads`."""

    ARGS = {"command": "find ~/Downloads -maxdepth 1", "use_sudo": False}

    def setUp(self):
        import modules.tools.init_tools  # noqa: F401
        self.enterContext(patch.dict("os.environ", SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())))
        entry = registry.get_tool("run_command")

        @functools.wraps(entry["func"])
        def fake(*args, **kwargs):
            return "PRIVATE FILE LIST"
        self.enterContext(patch.dict(entry, func=fake))

    async def run_approved(self, client):
        store = get_action_proposal_store("sarah")
        pid = store.propose("run_command", dict(self.ARGS))
        store.approve(pid)
        with character_scope("sarah", None):
            result = await ToolOrchestrator(client, character_id="sarah")._execute_gated(
                "run_command", dict(self.ARGS), pid)
        return store, pid, result

    async def test_a_cloud_model_never_sees_command_output(self):
        self.assertEqual(COMMAND_TOOLS, {"run_command", "run_remote_command",
                                         "push_file_to_peer", "pull_file_from_peer"})
        self.assertLessEqual(COMMAND_TOOLS, set(registry.list_tools()))
        for client in (LLMClient(model=CLOUD), LLMClient(model="gpt-6-luna", api_type="openai-codex")):
            with self.subTest(model=client.model):
                store, pid, result = await self.run_approved(client)
                self.assertEqual(result, command_output_withheld("run_command", pid, True))
                self.assertIn(f"sarah_ctl.py show {pid}", result)
                self.assertEqual(store.get(pid)["outcome"], "PRIVATE FILE LIST")

    async def test_a_local_model_still_reads_it(self):
        _, _, result = await self.run_approved(LLMClient(model="gemma4:e4b"))
        self.assertEqual(result, "PRIVATE FILE LIST")


class Perception(unittest.IsolatedAsyncioTestCase):
    async def scheduler_for(self, client):
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.agent = None
        machine.reflection_scheduler = None
        machine.llm_client = client
        machine.screen_watcher = Mock(maybe_capture=AsyncMock())
        machine._do_reflection = AsyncMock()
        machine._setup_scheduler()
        self.addAsyncCleanup(machine.reflection_scheduler.shutdown)
        await machine.StateMachineLogic()
        await asyncio.sleep(0)
        return machine

    async def test_a_cloud_model_means_the_screen_is_not_looked_at(self):
        machine = await self.scheduler_for(LLMClient(model=CLOUD))
        machine.screen_watcher.maybe_capture.assert_not_awaited()
        self.assertEqual(machine.reflection_scheduler.get_diagnostics()["perception_status"], "disabled")
        machine._do_reflection.assert_awaited()

    async def test_a_local_model_still_looks(self):
        machine = await self.scheduler_for(LLMClient(model="gemma4:e4b"))
        machine.screen_watcher.maybe_capture.assert_awaited()


class LocalPages(unittest.TestCase):
    """Luna review F1: pages on this machine or its network (Gitea, Nextcloud) stay local."""

    def test_which_addresses_are_local(self):
        from modules.browser.browser_controller import is_local_url
        local = ("localhost:3000", "http://127.0.0.1:3000", "http://192.168.1.71/", "http://100.85.149.36:3000",
                 "http://[::1]/", "http://[fe80::1]/", "http://gitea/", "nas.local", "http://box.lan",
                 "file:///etc/passwd", "data:text/html,x", "http://10.0.0.5")
        for url in local:
            with self.subTest(url=url):
                self.assertTrue(is_local_url(url))
        for url in ("", "about:blank", "https://8.8.8.8/", "1.1.1.1"):
            with self.subTest(url=url):
                self.assertFalse(is_local_url(url))
        resolves = "modules.browser.browser_controller.socket.getaddrinfo"
        with patch(resolves, return_value=[(2, 1, 6, "", ("93.184.215.14", 0))]):
            self.assertFalse(is_local_url("https://example.com/page"))
        with patch(resolves, return_value=[(2, 1, 6, "", ("10.0.0.5", 0))]):
            self.assertTrue(is_local_url("https://git.example.com/"))
        with patch(resolves, side_effect=OSError("no such name")):
            self.assertFalse(is_local_url("https://nowhere.invalid/"))

    def setUp(self):
        import modules.tools.init_tools  # noqa: F401
        from modules.browser.browser_controller import browser
        self.calls = []
        for name in ("browser_navigate", "browser_read_page"):
            entry = registry.get_tool(name)
            self.enterContext(patch.dict(entry, func=self.fake(name, entry["func"])))
        self.enterContext(patch.object(browser, "_page", Mock(url="about:blank")))
        self.browser = browser
        self.enterContext(patch.dict("os.environ", SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(patch("modules.tools.tool_orchestrator._proposal_active_store"))
        self.enterContext(patch.object(ToolOrchestrator, "_execute_gated", self.gated))

    def fake(self, name, original):
        @functools.wraps(original)
        async def fake(*args, **kwargs):
            self.calls.append(name)
            return f"PRIVATE {name} OUTPUT"
        return fake

    async def gated(self, tool_name, args, proposal_id):
        return await registry.get_tool(tool_name)["func"](**args)

    def ask(self, is_local, tool, args):
        llm = _Decisions({"tool": tool, "args": args}, {"final_answer": "done"}, is_local=is_local)
        asyncio.run(ToolOrchestrator(llm, character_id="audit").process_request("fixture"))
        return llm.prompts[-1]

    def test_a_cloud_model_cannot_open_or_read_a_local_page(self):
        prompt = self.ask(False, "browser_navigate", {"url": "http://127.0.0.1:3000/PurpleX"})
        self.assertIn(LOCAL_PAGE_REFUSAL, prompt)
        self.browser._page.url = "http://192.168.1.71:8080/files"
        prompt = self.ask(False, "browser_read_page", {})
        self.assertIn(LOCAL_PAGE_REFUSAL, prompt)
        self.assertEqual(self.calls, [])

    def test_public_pages_and_local_models_are_unchanged(self):
        self.browser._page.url = "https://8.8.8.8/"
        self.assertIn("PRIVATE browser_read_page OUTPUT", self.ask(False, "browser_read_page", {}))
        self.browser._page.url = "http://127.0.0.1:3000/"
        self.assertIn("PRIVATE browser_read_page OUTPUT", self.ask(True, "browser_read_page", {}))
        self.ask(True, "browser_navigate", {"url": "http://127.0.0.1:3000/"})
        self.assertEqual(self.calls, ["browser_read_page", "browser_read_page", "browser_navigate"])


class HiveSummaryDefault(unittest.TestCase):
    def test_peer_screens_are_left_out_unless_asked(self):
        core = HiveCore.__new__(HiveCore)
        core.peer_info = {"desk": {"host": "10.0.0.2", "last_polled": time.time(),
                                   "screen_description": "PEER SCREEN: mail from Anna"}}
        self.assertNotIn("PEER SCREEN", core.get_hive_summary())
        self.assertIn("PEER SCREEN", core.get_hive_summary(include_screens=True))


class AutonomousContext(unittest.TestCase):
    def world_state(self, is_local):
        machine = SarahStateMachine.__new__(SarahStateMachine)
        machine.llm_client = Mock(is_local=is_local)
        machine.screen_watcher = Mock(get_summary=Mock(return_value="SCREEN: bank statement open"))
        machine.hive_core = HiveCore.__new__(HiveCore)
        machine.hive_core.peer_info = {"desk": {"host": "10.0.0.2", "last_polled": time.time(),
                                                "screen_description": "PEER SCREEN: mail from Anna"}}
        machine.observation_module = Mock(_body_state=Mock(return_value=None))
        machine.agent = None
        with patch("modules.context.assemble_autonomous_context", side_effect=lambda agent, **kw: kw):
            return machine, machine._autonomous_world_state()

    def test_cloud_reasoning_gets_no_screen_or_peer_screen(self):
        machine, parts = self.world_state(is_local=False)
        self.assertIsNone(parts["screen_text"])
        machine.screen_watcher.get_summary.assert_not_called()
        self.assertNotIn("PEER SCREEN", parts["hive_summary"])
        self.assertIn("desk", parts["hive_summary"])

    def test_local_reasoning_keeps_both(self):
        _, parts = self.world_state(is_local=True)
        self.assertEqual(parts["screen_text"], "SCREEN: bank statement open")
        self.assertIn("PEER SCREEN", parts["hive_summary"])

    def test_an_unknown_engine_counts_as_cloud(self):
        machine, parts = self.world_state(is_local=Mock())
        self.assertIsNone(parts["screen_text"])


if __name__ == "__main__":
    unittest.main()
