"""#144: what a proposed action would meet is read, never run, and shown with the proposal."""
import asyncio
import contextlib
from datetime import datetime, timedelta
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules import audit_log
from modules.context import character_scope
from modules.memory import local_mark
from modules.panel import views
from modules.soul.action_proposals import get_action_proposal_store, rehearsal, render_proposals
from modules.soul.action_proposals import action_proposal_tools as tools
from modules.soul.action_proposals.action_proposals import APPROVAL_REQUIRED_TOOLS
from modules.soul.experience import lessons
from modules.tools import skill_catalogue
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_registry import registry
import sarah_ctl

OWNER = "local:operator"
ACTIVE = "LoadState=loaded\nActiveState=active\nType=simple\n"
INACTIVE = "LoadState=loaded\nActiveState=inactive\nType=simple\n"
READS = (("systemctl", "show"), ("docker", "inspect"), ("pacman", "-Q"), ("pacman", "-Sg"))
ARGS = {"service": "bluetooth", "name": "web", "package": "htop", "command": "true"}


class Answer:
    def __init__(self, out, code=0):
        self.out, self.returncode = out, code

    async def communicate(self):
        return self.out.encode(), b""


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.enterContext(tempfile.TemporaryDirectory())}))
        register_all_tools()
        self.store = get_action_proposal_store("sarah")
        self.out, self.asked, self.changed, self.lacking = ACTIVE, [], [], []
        self.enterContext(patch.object(asyncio, "create_subprocess_exec", self.spawn))
        for name in ("run", "Popen"):
            self.enterContext(patch.object(subprocess, name, self.forbidden))
        self.enterContext(patch.object(os, "system", self.forbidden))
        self.enterContext(patch.object(skill_catalogue, "needs", lambda tool: [(w, False) for w in self.lacking]))

    async def spawn(self, *argv, **options):
        if argv[:2] not in READS:
            self.changed.append(argv)
            raise AssertionError(argv)
        self.asked.append(argv)
        return Answer(self.out)

    def forbidden(self, *args, **options):
        self.changed.append(args)
        raise AssertionError(args)

    def ask(self, tool="restart_service", **args):
        with character_scope("sarah", OWNER):
            return tools.propose_action(tool, args or {"service": "bluetooth"})

    def alone(self, tool="restart_service", **args):
        token = audit_log.acting.set("autonomous")
        try:
            with character_scope("sarah", None):
                return tools.propose_action(tool, args or {"service": "bluetooth"})
        finally:
            audit_log.acting.reset(token)

    def only(self):
        (entry,) = self.store.list_pending(limit=None)
        return entry


class Rehearsed(Base):
    def test_no_approval_required_tool_is_run_to_rehearse_it(self):
        def never(**args):
            self.changed.append(args)

        for tool in sorted(APPROVAL_REQUIRED_TOOLS):
            info = registry.get_tool(tool)
            if info is None:
                continue
            with patch.dict(info, {"func": never}):
                self.store.propose(tool, {key: value for key, value in ARGS.items()
                                          if key in info["args_schema"]["properties"]})
        self.assertEqual(self.changed, [])
        rows = self.store.list(limit=10 ** 6)
        self.assertGreater(len(rows), 30)
        self.assertTrue(all(row["rehearsal"]["at"] for row in rows))
        self.assertTrue(self.asked)

    def test_what_is_there_now_is_kept_with_the_proposal(self):
        self.ask()
        self.assertEqual(self.only()["rehearsal"]["states"], [True])

    def test_a_reader_that_hangs_is_given_up_on(self):
        async def hang(*argv, **options):
            await asyncio.sleep(30)

        with patch.object(asyncio, "create_subprocess_exec", hang), patch.object(rehearsal, "LOOK_SECONDS", 0.05):
            self.ask()
        self.assertEqual(self.only()["rehearsal"]["states"], [None])


class Shown(Base):
    LINE = "bluetooth is running now; afterwards it should be running again"

    def test_the_proposer_the_list_the_operator_and_the_panel_read_one_line(self):
        said = self.ask()
        self.assertIn(self.LINE, said)
        with character_scope("sarah", OWNER):
            self.assertIn(self.LINE, tools.list_pending_actions())
        shown = self.shown()
        self.assertIn(f"as it is now  : {self.LINE}", shown)
        self.assertNotIn("looked again", shown)
        panel = views._proposal("sarah", self.only(), "tag")
        self.assertIn(self.LINE, json.dumps(panel))

    def test_an_old_look_says_so_and_show_looks_again(self):
        self.ask()
        self.out = INACTIVE
        later = datetime.now() + timedelta(minutes=11)
        with patch.object(rehearsal, "_now", lambda: later):
            shown = self.shown()
        self.assertIn("may be out of date", shown)
        self.assertIn("looked again  : bluetooth is not running now; afterwards it should be running", shown)
        self.assertEqual(self.only()["rehearsal"]["states"], [True])

    def test_a_damaged_look_stops_nothing(self):
        self.ask()
        entry = self.only()
        for bad in ([1], {"states": "yes"}, {"missing": 3}, {"at": "2026-12-30T10:00:00+00:00", "states": [True]}):
            with self.subTest(bad=bad):
                self.assertIsInstance(rehearsal.line({**entry, "rehearsal": bad}), str)
                self.assertFalse(rehearsal._named_lately([{**entry, "rehearsal": bad}], "start_service", "bluetooth"))

    def test_an_action_without_a_check_and_an_old_proposal(self):
        self.assertIn("its effect cannot be checked beforehand", self.ask("run_command", command="true"))
        entry = dict(self.only())
        del entry["rehearsal"]
        self.assertEqual(rehearsal.line(entry), "")
        self.assertNotIn("tried", render_proposals([entry]))

    def test_it_changes_neither_the_need_for_approval_nor_what_was_approved(self):
        self.ask()
        pid = self.only()["id"]
        refused = self.store.validate_and_consume(pid, "restart_service", {"service": "bluetooth"})
        self.assertIn("has not been approved", refused["error"])
        self.store.approve(pid)
        self.assertIn("error", self.store.validate_and_consume(pid, "restart_service", {"service": "cups"}))
        self.assertEqual(self.store.validate_and_consume(pid, "restart_service", {"service": "bluetooth"})["id"], pid)
        self.assertIn("error", self.store.validate_and_consume(pid, "restart_service", {"service": "bluetooth"}))

    def shown(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with patch.object(sys, "argv", ["sarah_ctl", "show", self.only()["id"]]):
                sarah_ctl.main()
        return out.getvalue()


class Pointless(Base):
    def test_already_as_wanted_is_said_and_filed_only_when_he_asks(self):
        refused = self.alone("start_service", service="bluetooth")
        self.assertIn("not filed, it is already as wanted", refused)
        self.assertEqual(self.store.list_pending(limit=None), [])
        said = self.ask("start_service", service="bluetooth")
        self.assertIn("Say that it is already as wanted", said)
        self.assertEqual(self.only()["tool"], "start_service")

    def test_a_missing_need_is_said_and_filed_only_when_he_asks(self):
        self.lacking = ["program playerctl"]
        self.assertIn("not filed, it needs program playerctl", self.alone("media_next", player="x"))
        self.assertEqual(self.store.list_pending(limit=None), [])
        self.assertIn("needs program playerctl, which is not here", self.ask("media_next", player="x"))
        self.assertTrue(self.only())

    def test_a_restart_of_a_running_service_is_still_worth_filing(self):
        self.assertIn("Proposed action", self.alone())


class Rather(Base):
    def history(self, tool, worked, runs=5):
        for number in range(runs):
            lessons.record({"tool": tool, "args": {"service": "bluetooth"}, "id": f"{tool}-{number}",
                            "status": "executed", "verification": "confirmed" if number < worked else
                            "contradicted"}, "sarah")

    def test_the_clearly_better_way_is_named_once_and_his_is_still_filed(self):
        self.out = INACTIVE
        self.history("start_service", 1)
        self.history("restart_service", 5)
        said = self.ask("start_service", service="bluetooth")
        self.assertIn("would rather do: restart_service, which has worked 5 of 5 times", said)
        self.assertIn("worked 1 of 5 times", said)
        self.assertEqual(self.only()["tool"], "start_service")
        self.store.reject(self.only()["id"])
        self.assertNotIn("would rather", self.ask("start_service", service="bluetooth"))
        self.store.reject(self.only()["id"])
        later = datetime.now() + timedelta(days=8)
        with patch.object(rehearsal, "_now", lambda: later):
            self.assertIn("would rather", self.ask("start_service", service="bluetooth"))

    def test_too_few_runs_or_too_small_a_difference_names_nothing(self):
        self.out = INACTIVE
        for mine, theirs, runs in ((1, 4, 4), (3, 4, 5)):
            with self.subTest(mine=mine, theirs=theirs):
                lessons.forget("sarah", "start_service")
                lessons.forget("sarah", "restart_service")
                self.history("start_service", mine, runs)
                self.history("restart_service", theirs, runs)
                self.assertIsNone(rehearsal.rather(self.store, "start_service", {"service": "bluetooth"}))

    def test_the_opposite_action_is_never_what_she_would_rather_do(self):
        self.history("stop_service", 5)
        self.history("restart_service", 1)
        self.assertNotIn("would rather", self.ask())


class Kept(Base):
    def test_forgetting_the_target_takes_the_rehearsal_with_it(self):
        self.ask()
        self.ask(service="cups")
        self.assertEqual(self.store.erase_quotes(lambda value: value == "bluetooth"), 1)
        rows = {row["args"]["service"]: row for row in self.store.list(limit=10)}
        self.assertNotIn("rehearsal", rows["[forgotten]"])
        self.assertIn("rehearsal", rows["cups"])

    def test_it_goes_with_its_proposal_and_the_audit_log_never_has_it(self):
        self.ask()
        self.store.reject(self.only()["id"])
        self.assertNotIn("bluetooth", json.dumps(list(audit_log.records())))
        self.assertEqual(self.store.remove_finished((datetime.now() + timedelta(days=1)).isoformat()), 1)
        self.assertEqual(self.store.peek(), [])

    def test_local_only_stays_marked(self):
        with local_mark.scope(True, True):
            self.ask()
        with character_scope("sarah", OWNER):
            self.assertIn("[local only]", tools.list_pending_actions())
        with local_mark.scope(False):
            self.assertNotIn("bluetooth", tools.list_pending_actions())


if __name__ == "__main__":
    unittest.main()
