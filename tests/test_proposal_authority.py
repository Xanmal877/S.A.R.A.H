import asyncio
import json
import multiprocessing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.action_proposals import ActionProposalStore
from modules.soul.identity_state.identity_state import active_person_id


def _compete(path, pid, barrier, results):
    store = ActionProposalStore(storage_path=path)
    barrier.wait(timeout=8)
    receipt = store.validate_and_consume(pid, 'add_interest', {'interest': 'fixture'})
    results.put('error' not in receipt)


class ProposalAuthority(unittest.TestCase):
    def setUp(self):
        token = active_person_id.set(None)
        self.addCleanup(active_person_id.reset, token)
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = str(Path(root.name) / 'proposals.json')
        self.store = ActionProposalStore(storage_path=self.path)
        self.args = {'interest': 'fixture'}
        self.pid = self.store.propose('add_interest', self.args)

    def test_two_processes_cannot_both_spend_one_approval(self):
        self.store.approve(self.pid)
        ctx = multiprocessing.get_context('spawn')
        barrier, results = ctx.Barrier(2), ctx.Queue()
        workers = [ctx.Process(target=_compete, args=(self.path, self.pid, barrier, results)) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=12)
            if worker.is_alive():
                worker.kill()
                worker.join(timeout=2)
            self.assertEqual(worker.exitcode, 0)
        self.assertEqual(sorted(results.get(timeout=2) for _ in workers), [False, True])
        self.assertEqual(self.store.count('executed'), 1)

    def test_stale_client_observes_revocation_without_erasing_other_work(self):
        self.store.approve(self.pid)
        operator = ActionProposalStore(storage_path=self.path)
        operator.reject(self.pid)
        second = operator.propose('add_interest', {'interest': 'second'})
        self.assertIn('error', self.store.validate_and_consume(self.pid, 'add_interest', self.args))
        self.assertEqual([p['id'] for p in self.store.list_pending()], [second])
        self.assertEqual(self.store.get(self.pid)['status'], 'rejected')

    def test_exact_arguments_distinguish_boolean_and_number(self):
        pid = self.store.propose('add_interest', {'nested': [1]})
        self.store.approve(pid)
        self.assertIn('error', self.store.validate_and_consume(pid, 'add_interest', {'nested': [True]}))
        self.assertEqual(self.store.get(pid)['status'], 'approved')

    def test_storage_failure_does_not_release_execution(self):
        self.store.approve(self.pid)
        with patch('json.dump', side_effect=OSError('fixture disk full')):
            with self.assertRaises(OSError):
                self.store.validate_and_consume(self.pid, 'add_interest', self.args)
        fresh = ActionProposalStore(storage_path=self.path)
        self.assertEqual(fresh.get(self.pid)['status'], 'approved')

    def test_unknown_schema_is_not_overwritten(self):
        before = json.dumps({'version': 999, 'proposals': {}})
        Path(self.path).write_text(before)
        with self.assertRaises(ValueError):
            self.store.approve(self.pid)
        self.assertEqual(Path(self.path).read_text(), before)

    def test_bad_expiry_is_not_an_unlimited_grant(self):
        self.store.approve(self.pid)
        data = json.loads(Path(self.path).read_text())
        data['proposals'][self.pid]['expires_at'] = 'invalid'
        Path(self.path).write_text(json.dumps(data))
        self.assertIn('error', self.store.validate_and_consume(self.pid, 'add_interest', self.args))
        self.assertEqual(self.store.list_pending(), [])

    def test_model_registry_cannot_make_operator_decisions(self):
        from modules.tools.init_tools import register_all_tools
        from modules.tools.executor import executor
        from modules.tools.tool_registry import registry
        with patch.dict(registry.get_all_tools(), clear=True), patch(
            'modules.soul.action_proposals.action_proposal_tools._active_store', return_value=self.store
        ):
            register_all_tools()
            self.assertIn('propose_action', registry.list_tools())
            for tool in ('approve_action', 'reject_action'):
                asyncio.run(executor.execute(tool, proposal_id=self.pid))
                self.assertEqual(self.store.get(self.pid)['status'], 'proposed')
                self.assertNotIn(tool, registry.list_tools())
