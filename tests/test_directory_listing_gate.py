"""Luna approval review AH-1: diff_directory lists any path the model picks
and saves a snapshot, so it needs an approved proposal for that exact path;
check_new_downloads (fixed to ~/Downloads) still runs on request."""
import asyncio
import json
import unittest
from unittest.mock import patch

from modules.soul.action_proposals.action_proposals import get_risk_category
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class _LocalModel:
    is_local = True

    def __init__(self, decisions):
        self._decisions = [json.dumps(d) for d in decisions]

    async def generate_decision(self, prompt):
        return self._decisions.pop(0)


class DirectoryListingGate(unittest.TestCase):
    def run_tool(self, name, args):
        calls = []
        with patch.dict(registry.get_all_tools()):
            registry.register(name, lambda **kw: calls.append(kw) or "listing", "fixture")
            llm = _LocalModel([{"tool": name, "args": args}, {"final_answer": "done"}])
            asyncio.run(ToolOrchestrator(llm, character_id="sarah").process_request("what changed?"))
        return calls

    def test_a_chosen_directory_needs_approval(self):
        self.assertEqual(self.run_tool("diff_directory", {"path": "~/.ssh"}), [])
        self.assertEqual(get_risk_category("diff_directory"), "approval_required")

    def test_downloads_still_runs_on_request(self):
        self.assertEqual(get_risk_category("check_new_downloads"), "ordinary")
        self.assertEqual(self.run_tool("check_new_downloads", {}), [{}])


if __name__ == "__main__":
    unittest.main()
