import json
import unittest
from unittest.mock import AsyncMock, patch

from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class DecisionEnvelope(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        registry.register('get_system_info', lambda: 'seen')
        registry.register('run_command', lambda command: 'fixture')
        self.client = AsyncMock()
        self.agent = ToolOrchestrator(self.client)
        self.gate = self.enterContext(patch.object(self.agent, '_execute_gated', return_value='fixture'))
        self.done = json.dumps({'final_answer': '🌊\n海'})

    async def turn(self, *responses):
        self.client.generate_decision.reset_mock()
        self.client.generate_decision.side_effect = responses
        return await self.agent.process_request('fixture')

    async def test_unusable_prose_gets_one_clean_retry(self):
        for text in ('\ud800', 'private\x00', 'private\x1b[2J', '   '):
            with self.subTest(text=text):
                result = await self.turn(json.dumps({'final_answer': text}), self.done)
                self.assertEqual(result, '🌊\n海')
                self.assertEqual(self.client.generate_decision.await_count, 2)
                self.assertNotIn('private', self.client.generate_decision.await_args_list[1].args[0])
        self.gate.assert_not_awaited()

    async def test_invalid_name_or_approval_metadata_never_reaches_gate(self):
        for name, args in [('bad\ud800', {}), ('run_command', {'command': 'fixture', 'proposal_id': '\ud800'}),
                           ('get_system_info', {'proposal_id': 'unadvertised'})]:
            with self.subTest(name=name, args=args):
                self.gate.reset_mock()
                result = await self.turn(json.dumps({'tool': name, 'args': args}), self.done)
                self.gate.assert_not_awaited()
                self.assertIn(result, ('🌊\n海', 'Error: Invalid tool arguments.'))

    async def test_unusable_final_after_dispatch_does_not_replay_tool(self):
        call = json.dumps({'tool': 'get_system_info', 'args': {}})
        result = await self.turn(call, json.dumps({'final_answer': '\udfff'}), call, self.done)
        self.assertEqual(result, 'Error: Invalid structured model response.')
        self.assertEqual(self.client.generate_decision.await_count, 2)
        self.gate.assert_awaited_once_with('get_system_info', {}, None)
