"""The one append-only audit log (#106)."""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import sarah_ctl
from modules import operator_stop, retention
from modules.memory.conversation import record_turn
from modules.memory.semantic_memory import get_semantic_store
from modules.perception import screen_grant
from modules.soul import personality_growth
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state.identity_state import active_person_id
from modules.tools.executor import executor
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator

REPO = Path(__file__).resolve().parents[1]
SECRET = "plantedsecret0987654321"


class Case(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.home / ".sarah"
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), SARAH_STATE_DIR=str(self.root)))
        self.enterContext(patch("modules.system.notifications.send_notification", return_value="Notification sent."))
        self.log = self.root / "audit.jsonl"
        self.addCleanup(active_person_id.reset, active_person_id.set(None))  # another module may leave one set

    def lines(self):
        paths = [*sorted(self.root.glob("audit-*.jsonl"), key=lambda p: int(p.name.split("-")[1])), self.log]
        return [json.loads(line) for path in paths if path.is_file() for line in path.read_text().splitlines()]

    def events(self):
        return [line["event"] for line in self.lines()]

    def ctl(self, *argv):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), redirect_stdout(out), redirect_stderr(out):
            code = sarah_ctl.main()
        return code, out.getvalue()


class BeforeAndAfter(Case):
    def test_an_approval_edited_into_the_file_is_visible(self):
        store = ActionProposalStore("sarah")
        pid = store.propose("run_command", {"command": "true"})
        saved = json.loads(Path(store.storage_path).read_text())
        saved["proposals"][pid]["status"] = "approved"
        Path(store.storage_path).write_text(json.dumps(saved))
        store.validate_and_consume(pid, "run_command", {"command": "true"})
        self.assertTrue(self.log.is_file(), "an approval edited in the file leaves no trace")
        self.assertEqual(self.events(), ["proposal.created", "proposal.started"])


class Proposals(Case):
    def test_each_step_once_through_the_command_line(self):
        register_all_tools()
        store = ActionProposalStore("sarah")
        ran, rejected, expired = (store.propose("run_command", {"command": f"echo {SECRET} {n}"},
                                                rationale=SECRET, evidence=SECRET) for n in range(3))
        self.assertEqual(self.ctl("approve", ran, "--note", SECRET)[0], 0)
        self.assertEqual(self.ctl("reject", rejected, "--note", SECRET)[0], 0)
        with patch.object(executor, "execute", AsyncMock(return_value=SECRET)), \
                patch.object(sarah_ctl, "register_all_tools"):
            self.assertEqual(self.ctl("run", ran)[0], 0)
        saved = json.loads(Path(store.storage_path).read_text())
        saved["proposals"][expired]["expires_at"] = "2000-01-01T00:00:00"
        Path(store.storage_path).write_text(json.dumps(saved))
        store.count()
        store.count()
        self.assertEqual([(line["event"], line["subject"], line["actor"]) for line in self.lines()], [
            ("proposal.created", ran, "runtime"), ("proposal.created", rejected, "runtime"),
            ("proposal.created", expired, "runtime"), ("proposal.approved", ran, "operator"),
            ("proposal.rejected", rejected, "operator"), ("proposal.started", ran, "operator"),
            ("proposal.finished", ran, "operator"), ("proposal.expired", expired, "runtime")])
        self.assertIn("succeeded, check:", self.lines()[-2]["result"])
        self.assertNotIn(SECRET, self.log.read_text())

    def test_no_started_line_means_no_run_but_a_stop_still_works(self):
        store = ActionProposalStore("sarah")
        pid = store.propose("run_command", {"command": "true"})
        store.approve(pid)
        with patch("modules.audit_log._append", side_effect=OSError("disk full")):
            self.assertIn("audit log", store.validate_and_consume(pid, "run_command", {"command": "true"})["error"])
            operator_stop.stop("now")
        self.assertEqual(store.get(pid)["status"], "approved")
        self.assertTrue(operator_stop.is_stopped())


class Settings(Case):
    def test_stop_screen_folders_and_key(self):
        shared = self.home / f"{SECRET}-folder"
        shared.mkdir()
        self.ctl("stop", "--reason", SECRET)
        self.ctl("resume")
        self.ctl("resume")
        self.ctl("screen", "grant", "--hours", "2")
        self.ctl("screen", "revoke")
        self.ctl("screen", "revoke")
        screen_grant.grant(1)
        screen_grant.active(datetime.now() + timedelta(hours=2))
        self.ctl("files", "share", str(shared), "--cloud")
        self.ctl("files", "unshare", str(shared))
        with patch("modules.llmClient.LLMClient.check_ollama_key", return_value="ok"), \
                patch("getpass.getpass", return_value=SECRET):
            self.assertEqual(self.ctl("ollama-key")[0], 0)
        self.ctl("ollama-key", "--forget")
        self.assertEqual([(line["event"], line["result"], line["actor"]) for line in self.lines()], [
            ("operator.stop", "", "operator"), ("operator.resume", "", "operator"),
            ("screen.granted", "2h", "operator"), ("screen.revoked", "revoked", "operator"),
            ("screen.granted", "1h", "operator"), ("screen.revoked", "expired", "runtime"),
            ("folder.shared", "cloud: yes", "operator"), ("folder.unshared", "cloud: yes", "operator"),
            ("key.saved", "", "operator"), ("key.deleted", "", "operator")])
        self.assertNotIn(SECRET, self.log.read_text())

    def test_personality_and_goals(self):
        personality_growth.experience("sarah", {"energy": 1}, SECRET, "test")
        for argv in (("undo", "1"), ("undo", "1"), ("freeze",), ("unfreeze",), ("reset", "--yes")):
            self.ctl("personality", *argv)
        goal = get_goal_store("sarah").create_goal(SECRET)
        goal = goal if isinstance(goal, str) else goal["goal_id"]
        for argv in (("focus", goal), ("pause", goal), ("resume", goal), ("drop", goal, "--reason", SECRET)):
            self.assertEqual(self.ctl("goals", *argv)[0], 0, argv)
        self.assertEqual(self.events(), [
            "personality.undo", "personality.frozen", "personality.unfrozen", "personality.reset",
            "goal.focus", "goal.pause", "goal.resume", "goal.drop"])
        self.assertNotIn(SECRET, self.log.read_text())


class Memory(Case):
    def test_forgetting_is_counted_and_never_touches_the_log(self):
        fact = get_semantic_store("sarah").add_fact("tea", SECRET)
        record_turn("sarah", "local:operator", "private words", "private reply", local=True)
        operator_stop.stop("x")
        earlier = self.log.read_bytes()
        self.assertEqual(self.ctl("forget-fact", str(fact), "--reason", SECRET)[0], 0)
        self.assertEqual(self.ctl("forget-conversation")[0], 0)
        self.assertEqual(self.ctl("expire", "--older-than", "1", "--yes")[0], 0)
        store = ActionProposalStore("sarah")
        store.reject(store.propose("run_command", {"command": SECRET}))
        retention.sweep("sarah", now=datetime.now() + timedelta(days=200))
        self.assertTrue(self.log.read_bytes().startswith(earlier))
        self.assertEqual([line["subject"] for line in self.lines() if line["event"].startswith("memory.")],
                         ["fact", "conversation", "expire", "retention"])
        self.assertNotIn(SECRET, self.log.read_text())

    def test_a_changed_model_route_is_noted_once(self):
        config = self.home / "node.json"
        self.enterContext(patch("modules.hive.config.CONFIG_PATH", str(config)))
        from modules import audit_log
        audit_log.note_route()
        audit_log.note_route()
        config.write_text('{"model": "other-model", "api_type": "ollama"}')
        audit_log.note_route()
        self.assertEqual(self.events(), ["model.route", "model.route"])
        self.assertEqual(self.lines()[-1]["result"], "ollama:other-model")


class Refusals(Case):
    def ask(self, tool, args, **options):
        class Model:
            is_local = False
            replies = [json.dumps({"tool": tool, "args": args}), '{"final_answer": "done"}']

            async def generate_decision(self, prompt):
                return self.replies.pop(0)

        import asyncio
        asyncio.run(ToolOrchestrator(Model(), **options).process_request(SECRET))

    def test_one_line_a_refusal_with_its_reason_and_caller(self):
        register_all_tools()
        self.enterContext(patch.object(executor, "execute", AsyncMock(return_value="ok")))
        token = active_person_id.set(f"discord:{SECRET}")
        self.addCleanup(active_person_id.reset, token)
        self.ask("get_clipboard", {})
        self.ask("run_command", {"command": SECRET})
        self.ask("run_command", {"command": SECRET, "proposal_id": SECRET})
        self.ask(SECRET, {}, allowed_tools=set())
        self.ask("run_command", {"command": SECRET}, observe_only=True)
        self.ask("get_system_info", {})
        self.assertEqual([(line["subject"], line["result"], line["actor"]) for line in self.lines()], [
            ("get_clipboard", "local only", "chat:discord"), ("run_command", "no approval", "chat:discord"),
            ("run_command", "approval not usable", "chat:discord"),
            ("unregistered", "not permitted here", "chat:discord"),
            ("run_command", "not permitted here", "autonomous")])
        self.assertNotIn(SECRET, self.log.read_text())


class Chain(Case):
    def write(self, count=5):
        from modules import audit_log
        for number in range(count):
            self.assertTrue(audit_log.note("test", str(number)))
        return audit_log

    def test_a_changed_removed_or_swapped_line_is_named(self):
        audit_log = self.write()
        good = self.log.read_bytes().splitlines(keepends=True)
        edited = good[2].replace(b'"subject":"2"', b'"subject":"9"')
        for name, lines, expected in (
                ("changed", [*good[:2], edited, *good[3:]], "line 3: changed"),
                ("unreadable", [*good[:2], good[2][:-9] + b"\n", *good[3:]], "line 3: changed"),
                ("last", [*good[:4], good[4][:-9] + b"\n"], "line 5: changed"),
                ("blank", [*good[:2], b"\n", *good[2:]], "line 3: changed"),
                ("removed", [*good[:2], *good[3:]], "line 3: a line is missing"),
                ("first removed", good[1:], "line 1: lines are missing"),
                ("swapped", [good[0], good[2], good[1], *good[3:]], "line 2: a line is missing or out of order")):
            with self.subTest(name):
                self.log.write_bytes(b"".join(lines))
                self.assertIn(expected, audit_log.verify()[0])
                self.assertEqual(self.ctl("audit", "--verify")[0], 1)

    def test_half_a_line_from_a_killed_writer_is_kept_and_reported(self):
        audit_log = self.write(2)
        half = self.log.read_bytes() + b'{"actor":"runtime","eve'
        self.log.write_bytes(half)
        self.assertEqual(audit_log.verify(), (None, ["audit.jsonl line 3"], 2))
        self.write(2)
        self.assertTrue(self.log.read_bytes().startswith(half + b"\n"))
        self.assertEqual(audit_log.verify(), (None, ["audit.jsonl line 3"], 4))
        code, out = self.ctl("audit", "--verify")
        self.assertEqual(code, 0, out)
        self.assertIn("half a line", out)

    def test_two_processes_at_once(self):
        code = "from modules import audit_log\nfor n in range(40): assert audit_log.note('test', str(n))"
        writers = [subprocess.Popen([sys.executable, "-B", "-c", code], cwd=REPO) for _ in range(2)]
        self.assertEqual([writer.wait(timeout=60) for writer in writers], [0, 0])
        from modules import audit_log
        self.assertEqual(audit_log.verify(), (None, [], 80))

    def test_rotation_keeps_twelve_files_in_one_chain(self):
        self.enterContext(patch("modules.audit_log.MAX_BYTES", 600))
        audit_log = self.write(20)
        self.assertEqual(audit_log.verify(), (None, [], 20))
        oldest = self.root / audit_log.names()[0]
        saved = oldest.read_bytes()
        oldest.unlink()
        self.assertIn("lines are missing", audit_log.verify()[0])
        oldest.write_bytes(saved)
        self.write(60)
        self.assertEqual(len(audit_log.names()), 13)
        self.assertIsNone(audit_log.verify()[0])
        (self.root / audit_log.names()[5]).unlink()
        self.assertIn("missing", audit_log.verify()[0])
        self.assertEqual({p.stat().st_mode & 0o777 for p in self.root.glob("audit*")}, {0o600})

    def test_listing_filters(self):
        self.write(5)
        operator_stop.stop("x")
        self.assertEqual(len(self.ctl("audit", "--limit", "2")[1].splitlines()), 2)
        self.assertIn("operator.stop", self.ctl("audit", "--event", "operator.stop")[1])
        self.assertEqual(self.ctl("audit", "--since", "2999-01-01")[1], "No audit lines.\n")
        self.assertEqual(self.ctl("audit", "--since", "soon")[0], 1)


if __name__ == "__main__":
    unittest.main()
