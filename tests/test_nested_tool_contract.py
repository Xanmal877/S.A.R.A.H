from __future__ import annotations

import json
import unittest
from unittest.mock import AsyncMock, patch

from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


class NestedToolContract(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        self.calls = []
        registry.register('get_system_info', self.read_fixture, 'fixture')
        self.client = AsyncMock()
        self.agent = ToolOrchestrator(self.client, observe_only=True)

    def read_fixture(self, groups: dict[str, list[int | None]],
                     labels: list[str] | None = None, **flags: bool):
        self.calls.append((groups, labels, flags))
        return 'fixture'

    async def turn(self, **args):
        self.client.generate_decision.side_effect = [
            json.dumps({'tool': 'get_system_info', 'args': args}), '{"final_answer":"ok"}']
        return await self.agent.process_request('fixture')

    async def test_wrong_nested_values_never_reach_approval(self):
        for args in [dict(groups={'a': [True]}), dict(groups={'a': 'wrong'}),
                     dict(groups={'a': [1, '2']}), dict(groups={}, labels=[None]),
                     dict(groups={}, verbose='false')]:
            with self.subTest(args=args), patch.object(self.agent, '_execute_gated') as gate:
                result = await self.turn(**args)
                gate.assert_not_awaited()
                self.assertEqual(result, 'Error: Invalid tool arguments.')

    async def test_nested_schema_reaches_prompt_and_valid_arguments_are_preserved(self):
        groups = {'one': [1, None], 'two': []}
        self.assertEqual(await self.turn(groups=groups, labels=['a'], verbose=False), 'ok')
        self.assertEqual(await self.turn(groups={}, labels=None), 'ok')
        self.assertEqual(self.calls, [(groups, ['a'], {'verbose': False}), ({}, None, {})])
        prompt = self.client.generate_decision.await_args_list[0].args[0]
        line = next(row for row in prompt.splitlines() if row.startswith('- get_system_info:'))
        schema = json.loads(line.split('args_schema=', 1)[1])
        self.assertEqual(schema['additionalProperties'], {'type': 'boolean'})
        props = schema['properties']
        self.assertEqual(props['labels']['items'], {'type': 'string'})
        values = props['groups']['additionalProperties']
        self.assertEqual(values['type'], 'array')
        self.assertCountEqual(values['items']['type'], ['integer', 'null'])
