"""Luna review F3/F4: what a local model wrote may quote the screen, clipboard,
files or logs, so after a switch to a cloud model it is not recalled."""
import ast
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mainAgent import SarahStateMachine
from modules.context import assemble_autonomous_context, assemble_character_context, character_scope
from modules.memory.conversation import record_turn
from modules.soul.reflection_log.reflection_log import (
    ENTRY_AUTONOMOUS, ENTRY_OUTCOME, _clear_reflection_log_store_cache, get_reflection_log_store)
from modules.tools.tool_orchestrator import ToolOrchestrator

ROOT = Path(__file__).resolve().parents[1]


class _Answer:
    def __init__(self, is_local):
        self.is_local = is_local

    async def generate_decision(self, prompt):
        return json.dumps({"final_answer": f"reply from {'local' if self.is_local else 'cloud'}"})


class RouteSwitch(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=self.root))
        _clear_reflection_log_store_cache()
        self.addCleanup(_clear_reflection_log_store_cache)

    def conversation(self, local_model):
        with character_scope("sarah", "local:operator"):
            return assemble_character_context(None, local_model=local_model)

    def test_turns_carry_who_wrote_them(self):
        for is_local in (True, False):
            with character_scope("sarah", "local:operator"):
                asyncio.run(ToolOrchestrator(_Answer(is_local), character_id="sarah").process_request(
                    f"question for {is_local}"))
        turns = json.loads(Path(self.root, "state", "sarah", "conversations.json").read_text())
        self.assertEqual([t["local"] for t in turns["people"]["local:operator"]], [True, False])

    def test_a_cloud_model_only_recalls_cloud_turns(self):
        record_turn("sarah", "local:operator", "what is on my clipboard?", "CLIPBOARD-FIXTURE", local=True)
        record_turn("sarah", "local:operator", "old question", "LEGACY-FIXTURE")
        record_turn("sarah", "local:operator", "hello", "CLOUD-FIXTURE", local=False)
        cloud = self.conversation(False)
        self.assertIn("CLOUD-FIXTURE", cloud)
        self.assertNotIn("CLIPBOARD-FIXTURE", cloud)
        self.assertNotIn("LEGACY-FIXTURE", cloud)
        local = self.conversation(True)
        self.assertIn("CLIPBOARD-FIXTURE", local)
        self.assertIn("CLOUD-FIXTURE", local)

    def test_a_cloud_model_only_recalls_cloud_reflections(self):
        store = get_reflection_log_store("sarah")
        store.append(kind=ENTRY_AUTONOMOUS, content="SCREEN-FIXTURE: a mail from Anna is open", local=True)
        store.append(kind=ENTRY_AUTONOMOUS, content="LEGACY-REFLECTION")
        store.append(kind=ENTRY_OUTCOME, content="OUTCOME-FIXTURE", local=False)
        store.append(kind=ENTRY_AUTONOMOUS, content="CLOUD-REFLECTION", local=False)
        agent = Mock(character_id="sarah", soul=None, currentTask="Idle", characterName="Sarah")
        cloud = assemble_autonomous_context(agent, local_model=False)
        for text in ("OUTCOME-FIXTURE", "CLOUD-REFLECTION"):
            self.assertIn(text, cloud)
        for text in ("SCREEN-FIXTURE", "LEGACY-REFLECTION"):
            self.assertNotIn(text, cloud)
        self.assertIn("SCREEN-FIXTURE", assemble_autonomous_context(agent, local_model=True))

    def test_the_daemon_tags_its_reflections(self):
        for is_local in (True, False):
            machine = SarahStateMachine.__new__(SarahStateMachine)
            machine.llm_client = Mock(is_local=is_local)
            machine.agent = Mock(character_id="sarah")
            machine._persist_autonomous_reflection(f"reflection {is_local}", None)
        entries = get_reflection_log_store("sarah").list()
        self.assertEqual([e["local"] for e in entries], [False, True])

    def test_every_entry_point_says_which_model_it_uses(self):
        found = 0
        for name in ("sarah_cli.py", "sarah_voice.py", "discord/main.py", "mainAgent.py"):
            for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
                func = getattr(node, "func", None)
                if getattr(func, "id", None) in ("assemble_character_context", "assemble_autonomous_context"):
                    found += 1
                    with self.subTest(file=name, line=node.lineno):
                        self.assertIn("local_model", [k.arg for k in node.keywords])
        self.assertEqual(found, 4)  # Discord builds no model context: her mind answers there


if __name__ == "__main__":
    unittest.main()
