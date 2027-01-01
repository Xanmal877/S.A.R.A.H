import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.context import character_scope
from modules.llmClient import DECISION_SCHEMA, LLMClient
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.action_proposals.action_proposal_tools import propose_action
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry
from modules.tools.tool_orchestrator import ToolOrchestrator

TOOL = '{"tool": "get_system_info", "args": {}}'


class ReasoningModels(unittest.TestCase):
    def reply(self, text, api_type='ollama'):
        body = {'response': text, 'choices': [{'message': {'content': text}}]}
        with patch.object(LLMClient, '_request_local', return_value=body) as request:
            answer = asyncio.run(LLMClient(model='local', api_type=api_type).generate_decision('fixture'))
        self.timeout = request.call_args.kwargs['timeout']
        self.payload = request.call_args.kwargs['payload']
        return answer

    def test_reasoning_before_the_answer_is_dropped(self):
        for api_type in ('ollama', 'openai'):
            for text in ('Let me call {"tool": "run_command"}.\n</think>\n\n' + TOOL,
                         '<think>\nplan\n</think>' + TOOL):
                with self.subTest(api_type=api_type, text=text):
                    self.assertEqual(self.reply(text, api_type), TOOL)

    def test_an_answer_that_mentions_the_tag_is_kept(self):
        for text in (TOOL, '{"final_answer": "the </think> tag"}', 'plain prose', '<think> never finished'):
            with self.subTest(text=text):
                self.assertEqual(self.reply(text), text)

    def test_reasoning_without_an_answer_is_not_a_decision(self):
        client = LLMClient(model='local')
        with patch.object(LLMClient, '_request_local', return_value={'response': 'only thoughts</think>\n'}):
            answer = asyncio.run(ToolOrchestrator(client, observe_only=True).process_request('fixture'))
        self.assertEqual(answer, 'Error: Invalid structured model response.')

    def test_the_backend_is_held_to_the_decision_shape_only_when_deciding(self):
        self.reply(TOOL)
        self.assertEqual(self.payload['format'], DECISION_SCHEMA)
        self.reply(TOOL, 'openai')
        self.assertEqual(self.payload['response_format']['json_schema']['schema'], DECISION_SCHEMA)
        with patch.object(LLMClient, '_request_local', return_value={'response': 'hi'}) as request:
            asyncio.run(LLMClient(model='local').generate_response('chat'))
        self.assertNotIn('format', request.call_args.kwargs['payload'])

    def test_proposed_arguments_may_be_an_object_or_json_text(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.enterContext(patch.dict(registry.get_all_tools(), clear=True))
        register_all_tools()
        store = get_action_proposal_store('sarah')
        # Two interests: what he rejected is not filed again by an unattended round.
        for interest, args in (('chess', {'interest': 'chess'}), ('tea', '{"interest": "tea"}')):
            with self.subTest(args=args):
                call = {'tool': 'propose_action', 'args': {'tool': 'add_interest', 'args': args}}
                replies = [{'response': json.dumps(call)}, {'response': '{"final_answer": "ok"}'}]
                with patch.object(LLMClient, '_request_local', side_effect=replies):
                    gate = ToolOrchestrator(LLMClient(model='local'), observe_only=True)
                    self.assertEqual(asyncio.run(gate.process_request('fixture')), 'ok')
                (row,) = store.list_pending()
                self.assertEqual((row['tool'], row['args']), ('add_interest', {'interest': interest}))
                store.reject(row['id'])

    def test_proposing_again_reuses_the_open_proposal(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        store = get_action_proposal_store('sarah')
        args = {'interest': 'chess'}
        with character_scope('sarah', None):
            first = propose_action('add_interest', args)
            self.assertIn('has not run', first)
            (row,) = store.list_pending()
            self.assertIn(row['id'], propose_action('add_interest', json.dumps(args)))
            self.assertEqual(len(store.list_pending()), 1)
            propose_action('add_interest', {'interest': 'tea'})
            self.assertEqual(len(store.list_pending()), 2)
            store.reject(row['id'])
            self.assertNotIn(row['id'], propose_action('add_interest', args))
        with character_scope('sarah', 'discord:1'):
            self.assertNotIn('Already', propose_action('add_interest', {'interest': 'go'}))
        with character_scope('sarah', 'discord:2'):
            self.assertNotIn('Already', propose_action('add_interest', {'interest': 'go'}))

    def test_an_expired_proposal_is_not_reused(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        store = get_action_proposal_store('sarah')
        old = store.propose('add_interest', {'interest': 'chess'})
        path = Path(store.storage_path)
        saved = json.loads(path.read_text())
        saved['proposals'][old]['expires_at'] = '2001-01-01T00:00:00.000000'
        path.write_text(json.dumps(saved))
        with character_scope('sarah', None):
            self.assertNotIn(old, propose_action('add_interest', {'interest': 'chess'}))

    def test_proposing_a_proposal_is_refused(self):
        with character_scope('sarah', None):
            self.assertIn('Refused', propose_action('propose_action', {'tool': 'add_interest'}))

    def test_unattended_instructions_never_say_to_run_the_action(self):
        for observe_only in (True, False):
            with self.subTest(observe_only=observe_only), patch.object(
                    LLMClient, '_request_local', return_value={'response': '{"final_answer": "ok"}'}) as request:
                gate = ToolOrchestrator(LLMClient(model='local'), observe_only=observe_only)
                asyncio.run(gate.process_request('fixture'))
                prompt = request.call_args.kwargs['payload']['prompt']
                self.assertEqual("INCLUDING the 'proposal_id'" in prompt, not observe_only)
                self.assertIn('propose_action', prompt)

    def test_a_cold_model_gets_time_to_load(self):
        self.reply(TOOL)
        self.assertGreaterEqual(self.timeout, 120)
