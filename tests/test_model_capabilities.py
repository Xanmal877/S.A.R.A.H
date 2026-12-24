import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules import model_capabilities
from modules.health import RuntimeHealth
from modules.llmClient import DECISION_SCHEMA, LLMClient
from modules.model_capabilities import capabilities_for

REPLY = {'response': 'plan</think>ok', 'choices': [{'message': {'content': '', 'reasoning_content': 'thought'}}]}


class Registry(unittest.TestCase):
    def registry(self, data):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'registry.json'
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        self.enterContext(patch.object(model_capabilities, 'PATH', path))

    def test_the_shipped_registry_is_valid_and_holds_only_evidenced_models(self):
        data = model_capabilities.load()
        self.assertEqual([row['match'] for row in data['models']], ['gemma4:e4b', 'ornith-1.5:9b', 'smolswarm-9b'])

    def test_a_bad_file_is_an_error_not_a_default(self):
        good = model_capabilities.load()
        row = good['models'][0]
        bad = ['{', [], {**good, 'schema_version': 2}, {**good, 'models': {}},
               {**good, 'api_types': {'ollama': {}}},
               {**good, 'models': [{**row, 'modalities': 'text'}]},
               {**good, 'models': [{**row, 'default_num_ctx': '4096'}]},
               {**good, 'models': [{**row, 'api_type': 'other'}]},
               {**good, 'models': [{**row, 'cost': 1}]}]
        for data in bad:
            with self.subTest(data=data):
                self.registry(data)
                with self.assertRaisesRegex(ValueError, 'Invalid model capability registry'):
                    LLMClient(model='local')

    def test_the_first_matching_entry_of_the_same_api_type_wins(self):
        data = model_capabilities.load()
        row = data['models'][0]
        data['models'] = [{**row, 'match': 'fam*', 'default_num_ctx': 1}, {**row, 'match': 'fam:1', 'default_num_ctx': 2}]
        self.registry(data)
        self.assertEqual(capabilities_for('ollama', 'fam:1')['default_num_ctx'], 1)
        self.assertIsNone(capabilities_for('openai', 'fam:1')['default_num_ctx'])

    def test_an_unknown_model_is_text_only_and_nothing_else_is_assumed(self):
        caps = capabilities_for('ollama', 'nobody:1b')
        self.assertEqual(caps['modalities'], ['text'])
        for field in ('reasoning_output', 'default_num_ctx', 'max_output_tokens'):
            self.assertIsNone(caps[field])
        client = LLMClient(model='nobody:1b')
        self.assertEqual(client.capability_gaps('vision'), ['image'])
        self.assertEqual(client.capability_gaps('decide'), [])


class Requests(unittest.TestCase):
    def send(self, client, reply=REPLY):
        with patch.object(LLMClient, '_request_local', return_value=reply) as request:
            answer = asyncio.run(client.generate_decision('fixture'))
        return answer, request.call_args.kwargs['payload']

    def test_gemma_gets_its_context_window_unless_the_caller_passed_one(self):
        _, payload = self.send(LLMClient(model='gemma4:e4b'))
        self.assertEqual(payload['options'], {'num_ctx': 4096})
        self.assertEqual(payload['format'], DECISION_SCHEMA)
        _, payload = self.send(LLMClient(model='gemma4:e4b', num_ctx=8192))
        self.assertEqual(payload['options'], {'num_ctx': 8192})
        with patch.object(LLMClient, '_request_local', return_value=REPLY) as request:
            asyncio.run(LLMClient(model='gemma4:e4b').describe_image('aW1hZ2U=', 'fixture'))
        self.assertEqual(request.call_args.kwargs['payload']['options'], {'num_ctx': 4096})

    def test_ornith_thoughts_are_dropped(self):
        answer, payload = self.send(LLMClient(model='ornith-1.5:9b'))
        self.assertEqual(answer, 'ok')
        self.assertEqual(payload['format'], DECISION_SCHEMA)
        self.assertNotIn('options', payload)

    def test_smolswarm_reads_the_reasoning_field_and_sends_its_token_limit(self):
        answer, payload = self.send(LLMClient(model='smolswarm-9b', api_type='openai'))
        self.assertEqual(answer, 'thought')
        self.assertEqual(payload['max_tokens'], 1024)
        self.assertEqual(payload['response_format']['json_schema']['schema'], DECISION_SCHEMA)

    def test_the_registry_values_drive_the_payload(self):
        data = model_capabilities.load()
        data['api_types']['openai']['structured_output'] = None
        data['models'][2].update(max_output_tokens=77, reasoning_output='think_tags')
        data['models'][1]['reasoning_output'] = 'none'
        with patch.object(model_capabilities, 'load', return_value=data):
            swarm = LLMClient(model='smolswarm-9b', api_type='openai')
            ornith = LLMClient(model='ornith-1.5:9b')
        answer, payload = self.send(swarm)
        self.assertEqual((answer, payload['max_tokens']), ('', 77))
        self.assertNotIn('response_format', payload)
        self.assertEqual(self.send(ornith)[0], 'plan</think>ok')

    def test_the_runtime_report_summarises_capabilities(self):
        report = LLMClient(model='gemma4:e4b').describe_runtime()
        self.assertIn('input=text+image, structured_output=format, reasoning=unknown', report)

    def test_a_cloud_model_is_refused_images_for_locality_first(self):
        client = LLMClient(model='x:cloud')
        with patch.object(LLMClient, '_request_local') as request:
            with self.assertRaisesRegex(RuntimeError, 'not local'):
                asyncio.run(client.describe_image('aW1hZ2U=', 'fixture'))
        request.assert_not_called()
        remote = LLMClient('http://192.0.2.1:11434', 'x')
        with patch.object(LLMClient, '_request_local') as request:
            self.assertIn('local-only', asyncio.run(remote.generate_decision('fixture')))
        request.assert_not_called()


class Health(unittest.IsolatedAsyncioTestCase):
    async def model_status(self, **client):
        health = RuntimeHealth(LLMClient(**client), 'audit')
        with patch('modules.health._storage_status', return_value='ok'), \
                patch.object(LLMClient, '_request_local') as request:
            health.poll()
            await health._task
        request.assert_not_called()
        return health.status['model_status']

    async def test_a_model_that_cannot_decide_is_unsupported_without_a_probe(self):
        data = model_capabilities.load()
        data['api_types']['ollama']['structured_output'] = None
        with patch.object(model_capabilities, 'load', return_value=data):
            self.assertEqual(await self.model_status(model='local'), 'unsupported')
            self.assertEqual(await self.model_status(model='x:cloud'), 'unsupported')
            self.assertEqual(await self.model_status(base_url='http://192.0.2.1:11434', model='x'), 'blocked')

    def test_the_status_command_counts_unsupported_as_degraded(self):
        import contextlib
        import io
        from modules import watchdog
        record = {'model_status': 'unsupported'}
        with patch.object(watchdog, '_recent_heartbeat', return_value=record), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(watchdog._report_status(1), 3)
        self.assertIn('model=unsupported', out.getvalue())


if __name__ == '__main__':
    unittest.main()
