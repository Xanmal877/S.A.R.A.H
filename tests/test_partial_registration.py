import unittest
from unittest.mock import patch

from modules.tools.executor import probe_tool_dispatch, tool_dispatch_check
from modules.tools.tool_registry import registry


class PartialRegistration(unittest.IsolatedAsyncioTestCase):
    async def test_core_read_contracts_recover_without_invocation(self):
        invoked = []

        def read(limit: int = 1):
            invoked.append(limit)

        tools = registry.get_all_tools()
        self.enterContext(patch.dict(tools, clear=True))
        registry.register('tool_dispatch_check', tool_dispatch_check)
        names = ('list_active_goals', 'list_pending_actions')
        for name in names:
            registry.register(name, read)
        for name in names:
            with self.subTest(name=name):
                original = tools.pop(name)
                results = [await probe_tool_dispatch()]
                registry.register(name, lambda required: invoked.append(required))
                results.append(await probe_tool_dispatch())
                tools[name] = {'func': read}
                results.append(await probe_tool_dispatch())
                tools[name] = dict(original, args_schema={})
                results.append(await probe_tool_dispatch())
                tools[name] = original
                results.append(await probe_tool_dispatch())
                print(name, results, 'read calls:', invoked)
                self.assertEqual(results, ['failed'] * 4 + ['ok'])
                self.assertEqual(invoked, [])
