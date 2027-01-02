"""After an uncertain action she looks before anything is repeated (#196)."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from modules.context import character_scope
from modules.files import changes, hands, shared
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.action_proposals.action_proposal_tools import list_pending_actions, propose_action
from modules.soul.experience import postconditions
from modules.soul.identity_state.identity_state import active_character_id
from modules import audit_log
from modules.tools import init_tools  # noqa: F401 - registers the tools
from modules.tools.executor import executor
from modules.tools.tool_orchestrator import ToolOrchestrator

REPO = Path(__file__).resolve().parents[1]
CRASH = """import os, sys, json
from modules.soul.action_proposals import get_action_proposal_store
tool, args = sys.argv[2], json.loads(sys.argv[3])
r = get_action_proposal_store("sarah").validate_and_consume(sys.argv[1], tool, args)
assert "error" not in r, r
exec(sys.argv[4])
os._exit(0)
"""


class Isolated(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root / "state"), HOME=str(self.root)))
        self.addCleanup(active_character_id.reset, active_character_id.set("sarah"))
        self.store = get_action_proposal_store("sarah")

    def approved(self, tool, args):
        pid = self.store.propose(tool, args)
        self.store.approve(pid)
        return pid

    def crash(self, tool, args, then=""):
        """Approved and spent by a real process that dies after running `then`."""
        pid = self.approved(tool, args)
        subprocess.run([sys.executable, "-B", "-c", CRASH, pid, tool, json.dumps(args), then],
                       cwd=REPO, timeout=20, check=True)
        return pid

    def entry(self, pid):
        return self.store.get(pid)

    def state(self, verdict):
        return patch.object(postconditions, "check", AsyncMock(return_value=verdict))


class Programs(Isolated):
    def test_what_happened_is_recorded_as_done(self):
        pid = self.crash("start_service", {"service": "nginx"})
        with self.state("confirmed"):
            self.assertIn("it did happen", list_pending_actions())
        self.assertEqual((self.entry(pid)["status"], self.entry(pid)["verification"]), ("executed", "confirmed"))
        self.assertEqual(self.store.list_interrupted(), [])

    def test_what_did_not_happen_may_be_asked_once(self):
        args = {"service": "nginx"}
        token = audit_log.acting.set("autonomous")
        self.addCleanup(audit_log.acting.reset, token)
        with self.state("contradicted"):
            first = self.crash("start_service", args)
            self.assertIn("Proposed action id=", propose_action("start_service", args))
            self.assertEqual(self.entry(first)["status"], "failed")
            second = next(p["id"] for p in self.store.list_pending())
            self.store.reject(second)
            third = self.crash("start_service", args)
            self.assertIn("twice", propose_action("start_service", args))
        self.assertEqual(self.entry(third)["status"], "failed")

    def test_what_cannot_be_told_stays_with_him_and_is_never_repeated(self):
        pid = self.crash("restart_service", {"service": "nginx"})
        with self.state("confirmed"):  # running proves no restart
            listed = list_pending_actions()
        self.assertIn("cannot tell whether it happened, look at when that unit last started", listed)
        self.assertEqual(self.store.list_interrupted()[0]["id"], pid)
        token = audit_log.acting.set("autonomous")
        self.addCleanup(audit_log.acting.reset, token)
        self.assertIn("stays with him", propose_action("restart_service", {"service": "nginx"}))

    def test_a_tool_without_a_check_names_what_to_look_at(self):
        self.crash("run_command", {"command": "true"})
        self.assertIn("look at whatever that command changes", list_pending_actions())

    async def test_a_program_cut_off_by_its_time_limit_is_not_recorded_as_failed(self):
        args = {"service": "nginx"}
        pid = self.approved("start_service", args)
        gate = ToolOrchestrator(AsyncMock(), character_id="sarah")
        with patch.object(executor, "execute", AsyncMock(return_value="Error: Command timed out.")), \
                character_scope("sarah", None):
            said = await gate._execute_gated("start_service", args, pid)
        self.assertIn("checked before anything is repeated", said)
        self.assertEqual([p["id"] for p in self.store.list_interrupted()], [pid])
        again = self.approved("start_service", args)
        with self.state(None), patch.object(executor, "execute", AsyncMock()) as ran, character_scope("sarah", None):
            self.assertIn("interrupted", await gate._execute_gated("start_service", args, again))
        ran.assert_not_awaited()

    async def test_a_tool_that_may_still_run_is_not_called_not_done(self):
        pid = self.approved("start_service", {"service": "nginx"})
        self.store.validate_and_consume(pid, "start_service", {"service": "nginx"})
        self.store.release(pid, running=True)
        with self.state("contradicted"):
            list_pending_actions()
        self.assertEqual([p["id"] for p in self.store.list_interrupted()], [pid])


class Files(Isolated):
    def setUp(self):
        super().setUp()
        self.folder = self.root / "notes"
        self.folder.mkdir()
        shared.share(str(self.folder), write=True)
        self.args = {"folder_or_path": str(self.folder), "name": "a.txt", "text": "tea"}

    def settle(self, then=""):
        pid = self.crash("write_new_file", self.args, then)
        list_pending_actions()
        return self.entry(pid)

    def test_written_before_it_died(self):
        entry = self.settle("from modules.files import hands; hands.write(args['folder_or_path'], "
                            "args['name'], args['text'])")
        self.assertEqual((entry["found"], entry["status"]), ("happened", "executed"))

    def test_died_before_writing_and_an_older_file_does_not_count(self):
        with patch.object(changes, "datetime") as clock:
            clock.now.return_value.astimezone.return_value.isoformat.return_value = "2000-01-01T00:00:00+00:00"
            hands.write(str(self.folder), "a.txt", "older")
        os.unlink(self.folder / "a.txt")
        hands.write(str(self.folder), "other.txt", "x")
        self.assertEqual(self.settle()["found"], "did_not")

    def test_a_half_written_file_cannot_be_told(self):
        entry = self.settle("import hashlib; from modules.files import changes; import pathlib\n"
                            "p = pathlib.Path(args['folder_or_path'], 'a.txt')\n"
                            "changes.add('wrote', '', str(p), hashlib.sha256(b'tea').hexdigest()); p.write_text('t')")
        self.assertNotIn("found", entry)
        self.assertIn("files changes", entry["look"])


class Jobs(Isolated):
    def setUp(self):
        super().setUp()
        from modules.hive import config as hive_config
        from modules.workers import store
        self.spec = {"run": [sys.executable, "-c", "pass"], "in": "/", "minutes": 1, "what": "a test"}
        self.enterContext(patch.object(hive_config, "load_config", lambda: {"workers": {"ok": self.spec}}))
        self.jobs = store

    def test_the_job_record_answers(self):
        never = self.crash("start_worker", {"worker": "ok"})
        list_pending_actions()
        self.assertEqual(self.entry(never)["found"], "did_not")
        started = self.crash("start_worker", {"worker": "ok"}, (
            "from unittest import mock; from modules.hive import config; from modules.workers import store\n"
            f"with mock.patch.object(config, 'load_config', lambda: {{'workers': {{'ok': {self.spec!r}}}}}):\n"
            "    store.start('ok')"))
        list_pending_actions()
        self.assertEqual(self.entry(started)["found"], "happened")
        for _ in range(200):
            if all(job["state"] not in self.jobs.LIVE for job in self.jobs.jobs()):
                break
            time.sleep(0.05)


if __name__ == "__main__":
    unittest.main()
