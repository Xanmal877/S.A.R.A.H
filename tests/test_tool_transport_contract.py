import json
import unittest
from unittest.mock import AsyncMock, patch

from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class ToolTransportContract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        self.calls = []

        def observe(**kwargs):
            self.calls.append(kwargs)
            return 'seen'

        registry.register('get_system_info', observe)
        self.client = AsyncMock()
        self.agent = ToolOrchestrator(self.client, observe_only=True)

    async def turn(self, args):
        self.client.generate_decision.side_effect = [
            json.dumps({'tool': 'get_system_info', 'args': args}),
            '{"final_answer":"done"}',
        ]
        return await self.agent.process_request('fixture')

    async def test_invalid_unicode_or_executor_collision_never_reaches_gate(self):
        for args in ({'topic': '\ud800'}, {'items': [{'term': '\udfff'}]},
                     {'record': {'\ud801': 'value'}}, {'\ud801': 1}, {'self': 'fixture'}):
            with self.subTest(args=args), patch.object(self.agent, '_execute_gated') as gate:
                reply = await self.turn(args)
                gate.assert_not_awaited()
                self.assertEqual(reply, 'Error: Invalid tool arguments.')

    async def test_valid_escaped_pairs_and_multiline_text_survive_dispatch(self):
        args = {'items': [{'title': '🌊\n海'}], 'tool_name': 'fixture'}
        self.assertEqual(await self.turn(args), 'done')
        self.assertEqual(self.calls, [args])
