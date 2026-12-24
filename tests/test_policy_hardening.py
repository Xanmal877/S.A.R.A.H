import ast
import asyncio
import json
import pathlib
import unittest
from unittest.mock import patch

from modules.soul.action_proposals.action_proposals import (
    APPROVAL_REQUIRED_TOOLS,
    ORDINARY_TOOLS,
    READONLY_TOOLS,
    get_risk_category,
)
from modules.soul.identity_state.identity_state import active_character_id
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry

REPO = pathlib.Path(__file__).resolve().parents[1]


def _registered_names(path):
    names = set()
    for node in ast.walk(ast.parse((REPO / path).read_text(encoding="utf-8"))):
        if (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "register"
                and node.args and isinstance(node.args[0], ast.Constant)):
            names.add(node.args[0].value)
    return names


def _discord_allowlist():
    tree = ast.parse((REPO / "discord" / "main.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                getattr(t, "id", None) == "DISCORD_ALLOWED_TOOLS" for t in node.targets):
            return {elt.value for elt in node.value.elts if isinstance(elt, ast.Constant)}
    raise AssertionError("DISCORD_ALLOWED_TOOLS not found")


class _StubLLM:
    def __init__(self, decisions):
        self._decisions = [json.dumps(d) for d in decisions]

    async def generate_decision(self, prompt):
        return self._decisions.pop(0)


class RiskTableTests(unittest.TestCase):
    def test_every_registered_tool_has_one_explicit_class(self):
        names = _registered_names("modules/tools/init_tools.py")
        self.assertGreater(len(names), 50)
        tables = (READONLY_TOOLS, ORDINARY_TOOLS, APPROVAL_REQUIRED_TOOLS)
        for name in sorted(names):
            with self.subTest(tool=name):
                self.assertEqual(sum(name in table for table in tables), 1)

    def test_unclassified_tool_needs_approval(self):
        self.assertEqual(get_risk_category("brand_new_tool"), "approval_required")

    def test_unclassified_tool_is_refused_without_a_proposal(self):
        calls = []
        tools = registry.get_all_tools()
        with patch.dict(tools):
            registry.register("brand_new_tool", lambda: calls.append(1) or "ran", "fixture")
            llm = _StubLLM([{"tool": "brand_new_tool", "args": {}}, {"final_answer": "done"}])
            asyncio.run(ToolOrchestrator(llm, character_id="sarah").process_request("go"))
        self.assertEqual(calls, [])


class UnattendedClipboardTests(unittest.TestCase):
    def test_observe_only_loop_cannot_read_clipboard(self):
        orch = ToolOrchestrator(_StubLLM([]), character_id="sarah", observe_only=True)
        self.assertNotIn("get_clipboard", orch._effective_allowlist)

    def test_observe_only_clipboard_request_does_not_run(self):
        calls = []
        tools = registry.get_all_tools()
        with patch.dict(tools):
            registry.register("get_clipboard", lambda: calls.append(1) or "secret", "fixture")
            llm = _StubLLM([{"tool": "get_clipboard", "args": {}}, {"final_answer": "done"}])
            asyncio.run(ToolOrchestrator(llm, character_id="sarah", observe_only=True)
                        .process_request("look"))
        self.assertEqual(calls, [])


class DiscordSurfaceTests(unittest.TestCase):
    def test_shared_legacy_memory_not_reachable_from_discord(self):
        allowed = _discord_allowlist()
        self.assertNotIn("store_memory", allowed)
        self.assertNotIn("retrieve_memory", allowed)
        self.assertFalse({"store_memory", "retrieve_memory"} & _registered_names("discord/main.py"))

    def test_bot_never_installs_or_downloads_on_its_own(self):
        src = (REPO / "discord" / "main.py").read_text(encoding="utf-8")
        for forbidden in ("ollama.pull(", '"pip", "install"', "os.execv("):
            self.assertNotIn(forbidden, src)


class _Writer:
    def __init__(self, fail=False):
        self.fail, self.sent = fail, []

    def write(self, data):
        if self.fail:
            raise BrokenPipeError("gone")
        self.sent.append(json.loads(data))

    async def drain(self):
        return None


class AvatarDeliveryTests(unittest.TestCase):
    def setUp(self):
        from modules.avatar.avatar_bridge import AvatarBridge, _bridges
        self.bridge = AvatarBridge(character_id="sarah", port=0)
        self.enterContext(patch.dict(_bridges, {"sarah": self.bridge}))
        token = active_character_id.set("sarah")
        self.addCleanup(active_character_id.reset, token)

    def _say(self):
        from modules.avatar.avatar_tools import avatar_say
        return asyncio.run(avatar_say("hi"))

    def test_no_connected_avatar_is_reported(self):
        self.assertIn("nothing was shown", self._say())

    def test_dropped_send_is_reported(self):
        self.bridge._writer = _Writer(fail=True)
        self.assertIn("nothing was shown", self._say())
        self.assertFalse(self.bridge.connected)

    def test_delivered_send_is_reported(self):
        writer = self.bridge._writer = _Writer()
        self.assertEqual(self._say(), "Sent the speech bubble to the avatar.")
        self.assertEqual(writer.sent, [{"type": "cmd", "name": "say", "args": {"text": "hi"}}])


class WindowListTests(unittest.TestCase):
    def test_result_says_it_is_partial(self):
        from modules.system import windows

        class Done:
            returncode, stdout, stderr = 0, "0x01 0 42 host firefox.Firefox Title\n", ""

        with patch.object(windows.shutil, "which", return_value="/usr/bin/wmctrl"), \
                patch.object(windows.subprocess, "run", return_value=Done()):
            out = windows.list_windows()
        self.assertTrue(out.startswith(windows.XWAYLAND_ONLY))
        self.assertIn("firefox.Firefox", out)


if __name__ == "__main__":
    unittest.main()
