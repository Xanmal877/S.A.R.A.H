"""#79: provenance is assigned where model-chosen arguments enter a tool call,
never taken from them. She may record inferences and her own ideas; a
"user_stated" claim holds only when the caller's own words contain the text;
tool evidence, execution receipts, approvals and corrections come only from
the runtime and the operator. Checked at filing (what the operator approves),
at execution (old proposals and the in-request path), and in the records she
reads back."""
import ast
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import modules.tools.init_tools  # noqa: F401 - registers the real tools
from modules.memory import provenance
from modules.memory.conversation import record_turn
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.action_proposals import ActionProposalStore
from modules.soul.action_proposals.action_proposal_tools import propose_action
from modules.soul.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.tools.executor import executor
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry

ROOT = Path(__file__).resolve().parents[1]


class _Model:
    is_local = False

    def __init__(self, steps):
        self.steps = [json.dumps(s) for s in steps]

    async def generate_decision(self, prompt):
        return self.steps.pop(0)


class MemorySourceTrust(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root, HOME=root))
        self.addCleanup(active_person_id.reset, active_person_id.set(None))
        self.addCleanup(active_character_id.reset, active_character_id.set("sarah"))
        for clear in (_clear_episodic_store_cache, _clear_semantic_store_cache, _clear_goal_store_cache):
            clear()
            self.addCleanup(clear)

    def propose(self, tool, args):
        reply = propose_action(tool, args)
        pid = reply.split("id=")[1].split()[0]
        return reply, pid, ActionProposalStore("sarah").get(pid)["args"]

    def test_a_proposal_cannot_claim_tool_evidence_or_unsaid_user_words(self):
        for tool, args in (("add_semantic_fact", {"topic": "disk", "value": "healthy"}),
                           ("record_episode", {"kind": "observation", "content": "disk healthy"}),
                           ("set_person_preference", {"person_id": "pat", "pref_key": "tea", "value": "yes"})):
            for claimed, why in (("tool_evidence", "only the runtime records tool evidence"),
                                 ("user_stated", "the caller's own words do not contain it")):
                with self.subTest(tool=tool, claimed=claimed):
                    reply, _, stored = self.propose(tool, dict(args, source_kind=claimed, source=claimed))
                    self.assertIn(f"source_kind '{claimed}' was stored as 'inferred': {why}.", reply)
                    self.assertEqual(stored["source_kind"], "inferred")

    def test_her_own_kinds_pass_and_an_omitted_kind_is_inferred(self):
        for claimed in ("inferred", "generated"):
            self.assertEqual(self.propose("add_semantic_fact", {"topic": "t", "value": "v", "source_kind": claimed})[2]
                             ["source_kind"], claimed)
        reply, _, stored = self.propose("add_semantic_fact", {"topic": "u", "value": "v"})
        self.assertEqual(stored["source_kind"], "inferred")
        self.assertNotIn("Filed with a change", reply)

    def test_consolidation_keeps_the_kind_only_for_words_the_episode_holds(self):
        for kind in ("tool_evidence", "user_stated"):
            episode = get_episodic_store("sarah").record("note", "The disk has 40 GB free.", source_kind=kind)
            for topic, value, expected in ((f"{kind}-quoted", "disk has 40 GB free", kind),
                                           (f"{kind}-hers", "the disk will fail soon", "inferred")):
                with self.subTest(topic=topic):
                    asyncio.run(executor.execute("consolidate_episode", episode_id=episode, topic=topic, value=value))
                    self.assertEqual(get_semantic_store("sarah").retrieve(topic=topic)[0]["source_kind"], expected)

    def test_user_words_hold_when_the_caller_said_them(self):
        active_person_id.set("local:operator")
        token = provenance.caller_words.set(("By the way, my cat is called Mochi!",))
        try:
            said = self.propose("add_semantic_fact", {"topic": "cat", "value": "my cat is called mochi",
                                                      "source_kind": "user_stated"})[2]
            unsaid = self.propose("add_semantic_fact", {"topic": "cat", "value": "my cat is a Maine Coon",
                                                        "source_kind": "user_stated"})[2]
        finally:
            provenance.caller_words.reset(token)
        self.assertEqual((said["source_kind"], unsaid["source_kind"]), ("user_stated", "inferred"))
        record_turn("sarah", "local:operator", "I moved to Calgary last spring.", "Noted.")
        self.assertTrue(provenance.said_by_caller("moved to Calgary"))
        active_person_id.set("discord:9")
        self.assertFalse(provenance.said_by_caller("moved to Calgary"))

    def test_an_autonomous_round_has_no_caller_words(self):
        seen = []

        async def decide(orchestrator, messages):
            seen.append(provenance.caller_words.get())
            return "x"

        with patch.object(ToolOrchestrator, "_run_decisions", decide):
            for observe_only in (True, False):
                asyncio.run(ToolOrchestrator(_Model([]), character_id="sarah", observe_only=observe_only)
                            .process_request("my cat is called Mochi"))
        self.assertEqual(seen, [(), ("my cat is called Mochi",)])
        self.assertEqual(provenance.caller_words.get(), ())

    def test_the_executor_enforces_it_for_old_proposals_too(self):
        result = asyncio.run(executor.execute("add_semantic_fact", topic="disk", value="fine",
                                              source_kind="tool_evidence"))
        self.assertIn("source_kind 'tool_evidence' was stored as 'inferred'", result)
        self.assertEqual(get_semantic_store("sarah").retrieve(topic="disk")[0]["source_kind"], "inferred")
        asyncio.run(executor.execute("create_goal", title="Ship it", source="operator request"))
        goal = get_goal_store("sarah").list_goals()[0]
        self.assertEqual(goal["source"], "sarah (model)")

    def test_her_goal_changes_are_recorded_as_hers(self):
        store = get_goal_store("sarah")
        gid = store.create_goal("Back up the laptop", source="operator", status="active")
        asyncio.run(executor.execute("complete_goal_explicit", goal_id=gid, outcome="done"))
        self.assertEqual(store.get_goal(gid)["history"][-1]["source"], "sarah (model)")

    def test_what_she_wrote_herself_is_labelled_when_read_back(self):
        asyncio.run(executor.execute("store_memory", key="router", value="the router is fixed"))
        self.assertEqual(asyncio.run(executor.execute("retrieve_memory", key="router")),
                         "Your own earlier note (not verified): the router is fixed")
        asyncio.run(executor.execute("record_change", request="r", action="restarted nginx", result="ok"))
        self.assertTrue(asyncio.run(executor.execute("get_recent_changes")).startswith(
            "Changes you recorded yourself: your own account, not execution receipts"))

    def test_the_model_is_not_told_to_claim_tool_evidence(self):
        tools = registry.list_tools()
        for name in ("record_episode", "add_semantic_fact", "consolidate_episode", "upsert_person_profile",
                     "set_person_preference", "set_person_consent_boundary", "add_person_relationship_note"):
            with self.subTest(tool=name):
                self.assertIn("only the runtime records tool evidence", tools[name])
                self.assertNotIn("tool_evidence", tools[name])

    def test_the_runtime_is_the_only_writer_of_tool_evidence(self):
        writers = []
        for path in ROOT.joinpath("modules").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.keyword) and node.arg == "source_kind" \
                        and isinstance(node.value, ast.Constant) and node.value.value == "tool_evidence":
                    writers.append(path.relative_to(ROOT).as_posix())
        self.assertEqual(writers, ["modules/soul/action_proposals/action_proposals.py"])


if __name__ == "__main__":
    unittest.main()
