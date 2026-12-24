"""Owner ruling 2026-12-24 (#15): "Cloud is fine for chat and goals, screen stays local."."""
import asyncio
import json
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from mainAgent import SarahStateMachine
from modules.health import RuntimeHealth
from modules.hive.core import HiveCore
from modules.llmClient import LLMClient
from modules.tools.tool_orchestrator import SCREEN_REFUSAL, ToolOrchestrator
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


class Health(unittest.IsolatedAsyncioTestCase):
    async def test_a_cloud_model_listed_by_local_ollama_is_ok(self):
        health = RuntimeHealth(LLMClient(model=CLOUD), "audit")
        listed = {"models": [{"name": CLOUD}]}
        with patch("modules.health._storage_status", return_value="ok"), \
                patch.object(LLMClient, "_request_local", return_value=listed) as request:
            health.poll()
            await health._task
        self.assertEqual(health.status["model_status"], "ok")
        self.assertEqual(request.call_args.args[:2], ("GET", "http://127.0.0.1:11434/api/tags"))


class ScreenTools(unittest.TestCase):
    def setUp(self):
        import modules.tools.init_tools  # noqa: F401
        self.calls = []

        def fake_list_windows():
            self.calls.append(1)
            return "SECRET WINDOW TITLE"

        self.enterContext(patch.dict(registry.get_tool("list_windows"), func=fake_list_windows))
        self.enterContext(patch.dict("os.environ", SARAH_STATE_DIR=self.enterContext(tempfile.TemporaryDirectory())))

    def run_list_windows(self, llm):
        orchestrator = ToolOrchestrator(llm, character_id="audit")
        reply = asyncio.run(orchestrator.process_request("which windows are open?"))
        return orchestrator, self.calls, reply

    def test_cloud_model_is_never_offered_or_given_the_window_list(self):
        for llm in (_Decisions({"tool": "list_windows", "args": {}}, {"final_answer": "done"}, is_local=False),
                    _Decisions({"tool": "list_windows", "args": {}}, {"final_answer": "done"})):
            with self.subTest(is_local=getattr(llm, "is_local", "missing")):
                orchestrator, calls, reply = self.run_list_windows(llm)
                self.assertFalse(orchestrator.screen_allowed)
                self.assertNotIn("- list_windows:", llm.prompts[0])
                self.assertIn(SCREEN_REFUSAL, llm.prompts[1])
                self.assertNotIn("SECRET WINDOW TITLE", "".join(llm.prompts))
                self.assertEqual(calls, [])
                self.assertEqual(reply, "done")

    def test_local_model_gets_the_window_list(self):
        llm = _Decisions({"tool": "list_windows", "args": {}}, {"final_answer": "done"}, is_local=True)
        _, calls, _ = self.run_list_windows(llm)
        self.assertIn("- list_windows:", llm.prompts[0])
        self.assertIn("SECRET WINDOW TITLE", llm.prompts[1])
        self.assertEqual(calls, [1])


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
