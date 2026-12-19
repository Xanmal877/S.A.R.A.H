"""Model-facing argument contracts must agree with pre-dispatch checks."""
from __future__ import annotations

import json
import unittest
from unittest.mock import AsyncMock, patch

from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class TypedTools(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        registry.register('get_system_info', self.observe, 'Fixture')
        self.client = AsyncMock()
        self.agent = ToolOrchestrator(self.client, observe_only=True)

    def observe(self, label: str, count: int, verbose: bool = False,
                threshold: float = 0.5, unit: str | None = None):
        self.calls.append((label, count, verbose, threshold, unit))
        return 'seen'

    async def turn(self, **updates):
        args = dict({'label': 'fixture', 'count': 3}, **updates)
        self.client.generate_decision.side_effect = [
            json.dumps({'tool': 'get_system_info', 'args': args}),
            '{"final_answer":"done"}',
        ]
        return await self.agent.process_request('fixture')

    async def test_reject_wrong_types_before_approval_or_dispatch(self):
        for change in ({'count': True}, {'count': '3'}, {'count': 1.5},
                       {'label': None}, {'label': []}, {'verbose': 'false'},
                       {'threshold': False}, {'unit': {}}):
            with self.subTest(change=change):
                with patch.object(self.agent, '_execute_gated', new_callable=AsyncMock) as gate:
                    result = await self.turn(**change)
                    gate.assert_not_awaited()
                    self.assertEqual(result, 'Error: Invalid tool arguments.')

    async def test_schema_in_prompt_and_valid_values_retained(self):
        self.assertEqual(await self.turn(verbose=True, threshold=1, unit=None), 'done')
        self.assertEqual(self.calls, [('fixture', 3, True, 1, None)])
        prompt = self.client.generate_decision.await_args_list[0].args[0]
        line = next(line for line in prompt.splitlines() if line.startswith('- get_system_info:'))
        self.assertIn('args_schema=', line)
        schema = json.loads(line.split('args_schema=', 1)[1])
        self.assertEqual(schema['type'], 'object')
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(schema['required'], ['label', 'count'])
        self.assertEqual(schema['properties']['count'], {'type': 'integer'})
        self.assertEqual(schema['properties']['verbose'], {'type': 'boolean'})
        self.assertEqual(schema['properties']['threshold'], {'type': 'number'})
        self.assertCountEqual(schema['properties']['unit']['type'], ['string', 'null'])
