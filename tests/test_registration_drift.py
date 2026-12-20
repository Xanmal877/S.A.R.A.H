import unittest
from unittest.mock import AsyncMock, patch

from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class RegistrationDrift(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tools = registry.get_all_tools()
        self.enterContext(patch.dict(self.tools, clear=True))
        self.client = AsyncMock()
        self.agent = ToolOrchestrator(self.client, observe_only=True)
        self.calls = []

        def read(limit: int):
            self.calls.append(limit)
            return 'fixture'

        registry.register('list_pending_actions', read, 'fixture')
        registry.register('get_system_info', lambda: 'fixture', 'other')

    async def test_broken_entry_does_not_poison_other_tools(self):
        original = self.tools['list_pending_actions']
        for broken in (None, {'func': original['func']}, dict(original, args_schema={})):
            with self.subTest(broken=broken):
                self.tools['list_pending_actions'] = broken
                self.client.generate_decision.return_value = '{"final_answer":"ok"}'
                self.assertEqual(await self.agent.process_request('fixture'), 'ok')
                prompt = self.client.generate_decision.await_args.args[0]
                self.assertNotIn('- list_pending_actions:', prompt)
                self.assertIn('- get_system_info:', prompt)

    async def test_schema_loss_between_prompt_and_reply_fails_before_gate(self):
        info = self.tools['list_pending_actions']
        schema = info['args_schema']

        async def reply(prompt):
            if 'TOOL:' in prompt:
                return '{"final_answer":"done"}'
            info['args_schema'] = {}
            return '{"tool":"list_pending_actions","args":{"limit":"wrong"}}'

        self.client.generate_decision.side_effect = reply
        with patch.object(self.agent, '_execute_gated', wraps=self.agent._execute_gated) as gate:
            result = await self.agent.process_request('fixture')
            print('schema lost:', result, 'calls:', self.calls)
            gate.assert_not_awaited()
            self.assertEqual(result, 'Error: Invalid tool arguments.')
        info['args_schema'] = schema
        self.client.generate_decision.side_effect = [
            '{"tool":"list_pending_actions","args":{"limit":2}}', '{"final_answer":"ok"}']
        self.assertEqual(await self.agent.process_request('fixture'), 'ok')
        self.assertEqual(self.calls, [2])
        print('restored:', self.calls)
