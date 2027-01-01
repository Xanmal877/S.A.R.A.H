import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from modules.context import character_scope
from modules.mind import decide, talk
from modules.tools.tool_orchestrator import ToolOrchestrator
from test_her_say import Case


def talked(case, request, line, is_local=True):
    """The owner says `request`; the voice answers `line`."""
    async def voice(prompt):
        return "{}" if prompt.startswith("You translate") else line

    model = SimpleNamespace(generate_response=voice, is_local=is_local)
    with character_scope("sarah", "local:operator"):
        hands = ToolOrchestrator(model, character_id="sarah")
        return asyncio.run(talk.answer(None, hands, model, request))


class TerminalChoice(Case):
    def test_correct_a_false_claim_without_reopening_a_closed_request(self):
        for stance in ("no", "later"):
            with self.subTest(stance=stance), patch.object(decide, "_weighed", return_value=(stance, "")):
                reply = talked(self, "restart nginx", "I filed it.")
                self.assertEqual(self.ran, [])
                self.assertNotIn("filed", reply)
