"""Issue #84: "no error" alone is not proof that an approved action took effect."""
import argparse
import asyncio
import contextlib
import io
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import sarah_ctl
from modules import operator_stop
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import active_character_id
from modules.soul.reflection_log import _clear_reflection_log_store_cache, get_reflection_log_store
from modules.system import containers
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry

try:
    from modules.soul.experience import postconditions
except ImportError:  # the old code: the behaviour tests below must still run there
    postconditions = None

ACTIVE = (0, "LoadState=loaded\nActiveState=active\nType=simple\n", "")
INACTIVE = (0, "Type=simple\nLoadState=loaded\nActiveState=inactive\n", "")
ACTIVATING = (0, "LoadState=loaded\nActiveState=activating\nType=simple\n", "")
UNKNOWN = (0, "LoadState=not-found\nActiveState=inactive\nType=\n", "")
RUNNING = (0, "true false\n", "")
STOPPED = (0, "false false\n", "")
NO_GROUP = (1, "", "error: group 'nginx' was not found\n")


def absent(name):
    return 1, "", f"error: package '{name}' was not found\n"


class Fake:
    """Answers each command with the next canned reply; the last one repeats."""
    def __init__(self, *replies):
        self.replies, self.calls, self.sleeps = list(replies), [], []

    async def run(self, argv):
        self.calls.append(argv)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    async def sleep(self, seconds):
        self.sleeps.append(seconds)

    async def spawn(self, *argv, **_):
        code, out, err = await self.run(list(argv))

        async def communicate():
            return out.encode(), err.encode()

        return SimpleNamespace(communicate=communicate, returncode=code)


class Isolated(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root, HOME=root))
        for clear in (_clear_goal_store_cache, _clear_reflection_log_store_cache):
            clear()
            self.addCleanup(clear)
        self.addCleanup(active_character_id.reset, active_character_id.set("sarah"))
        self.enterContext(patch.object(containers, "_binary", return_value="docker"))


@unittest.skipIf(postconditions is None, "no checks in this code")
class TestCheck(Isolated):
    async def check(self, tool, args, *replies):
        self.fake = Fake(*replies)
        return await postconditions.check(tool, args, run=self.fake.run, sleep=self.fake.sleep)

    async def test_each_row_asks_a_fixed_question_and_gives_both_verdicts(self):
        unit = ["systemctl", "show", "--property=LoadState,ActiveState,Type", "--no-pager", "--", "nginx"]
        box = ["docker", "inspect", "--type", "container", "--format",
               "{{.State.Running}} {{.State.Restarting}}", "--", "nginx"]
        package = ["pacman", "-Q", "--", "nginx"]
        installed, missing = (0, "nginx 1.0-1\n", ""), absent("nginx")
        rows = [("start_service", "service", unit, ACTIVE, INACTIVE),
                ("restart_service", "service", unit, ACTIVE, INACTIVE),
                ("stop_service", "service", unit, INACTIVE, ACTIVE),
                ("start_container", "name", box, RUNNING, STOPPED),
                ("restart_container", "name", box, RUNNING, STOPPED),
                ("stop_container", "name", box, STOPPED, RUNNING),
                ("install_package", "package", package, installed, missing),
                ("remove_package", "package", package, missing, installed)]
        self.assertEqual({row[0] for row in rows}, set(postconditions.TABLE))
        for tool, argument, argv, good, bad in rows:
            for reply, verdict in ((good, "confirmed"), (bad, "contradicted")):
                with self.subTest(tool=tool, verdict=verdict):
                    replies = (reply, NO_GROUP) * postconditions.TRIES if reply == missing else (reply,)
                    self.assertEqual(await self.check(tool, {argument: "nginx"}, *replies), verdict)
                    self.assertEqual(self.fake.calls[0], argv)

    async def test_an_option_like_name_stays_an_operand_and_answers_nothing(self):
        for tool, argument, reply in (("start_service", "service", UNKNOWN),
                                      ("install_package", "package", absent("--now")),
                                      ("start_container", "name", (1, "", "no such container"))):
            with self.subTest(tool=tool):
                self.assertIsNone(await self.check(tool, {argument: "--now"}, reply, NO_GROUP))
                self.assertEqual(self.fake.calls[0][-2:], ["--", "--now"])

    async def test_no_answer_is_neither_verdict(self):
        replies = [UNKNOWN, (1, "", "Failed to connect to bus"), (0, "garbage", ""),
                   TimeoutError(), FileNotFoundError("systemctl")]
        for reply in replies:
            with self.subTest(reply=reply):
                self.assertIsNone(await self.check("stop_service", {"service": "nginx"}, reply))
        self.assertIsNone(await self.check("start_container", {"name": "x"}, (1, "", "no such container")))
        self.assertIsNone(await self.check("install_package", {"package": "x"}, (1, "", "database locked")))
        self.assertIsNone(await self.check("run_command", {"command": "true"}, ACTIVE))
        self.assertIsNone(await self.check("start_service", {}, ACTIVE))
        self.assertEqual(self.fake.calls, [])
        with patch.object(containers, "_binary", return_value=None):
            self.assertIsNone(await self.check("stop_container", {"name": "x"}, STOPPED))

    async def test_oneshot_units_groups_and_providers_are_not_contradicted(self):
        oneshot = (0, "Type=oneshot\nLoadState=loaded\nActiveState=inactive\n", "")
        self.assertIsNone(await self.check("start_service", {"service": "once"}, oneshot))
        for tool in ("install_package", "remove_package"):
            replies = (absent("tools"), (0, "tools make\n", "")) * postconditions.TRIES
            self.assertIsNone(await self.check(tool, {"package": "tools"}, *replies))
        provided = await self.check("remove_package", {"package": "sh"}, (0, "bash 5.0-1\n", ""))
        self.assertIsNone(provided)

    async def test_every_name_must_hold(self):
        both = {"service": "a b"}
        self.assertEqual(await self.check("start_service", both, ACTIVE, ACTIVE), "confirmed")
        self.assertEqual(await self.check("start_service", both, ACTIVE, INACTIVE), "contradicted")
        self.assertEqual([call[-1] for call in self.fake.calls[:2]], ["a", "b"])

    async def test_settling_stops_at_confirmation_and_gives_up_after_three(self):
        service = {"service": "nginx"}
        self.assertEqual(await self.check("restart_service", service, ACTIVATING, ACTIVE), "confirmed")
        self.assertEqual((len(self.fake.calls), self.fake.sleeps), (2, [1.0]))
        self.assertIsNone(await self.check("restart_service", service, INACTIVE, INACTIVE, ACTIVATING))
        self.assertEqual((len(self.fake.calls), self.fake.sleeps), (3, [1.0, 1.0]))

    async def test_operator_stop_means_no_check(self):
        operator_stop.stop("halt")
        self.assertIsNone(await self.check("start_service", {"service": "nginx"}, ACTIVE))
        self.assertEqual(self.fake.calls, [])

    async def test_the_real_runner_uses_no_shell_and_a_fixed_locale(self):
        seen = {}

        async def spawn(*argv, **kwargs):
            seen.update(kwargs, argv=argv)
            return await Fake(ACTIVE).spawn(*argv)

        with patch.object(asyncio, "create_subprocess_exec", spawn):
            self.assertEqual(await postconditions.check("start_service", {"service": "a;b"}), "confirmed")
        self.assertEqual((seen["argv"][-1], seen["env"]["LC_ALL"]), ("a;b", "C"))


class TestRunPaths(Isolated):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(registry.get_all_tools()))

        def start_service(service: str):
            return "ok"

        registry.register("start_service", start_service, "fixture")
        if postconditions:
            self.enterContext(patch.object(postconditions, "SETTLE_SECONDS", 0))
        self.store = ActionProposalStore("sarah")
        self.goals = get_goal_store("sarah")
        self.gid = self.goals.create_goal("web server up")
        self.args = {"service": "nginx"}
        self.pid = self.store.propose("start_service", self.args, goal_id=self.gid)
        self.store.approve(self.pid)
        self.needs = SimpleNamespace(morale=0.5)

    def system(self, reply):
        return patch.object(asyncio, "create_subprocess_exec", Fake(reply).spawn)

    async def orchestrate(self, reply, local=True):
        agent = SimpleNamespace(soul=SimpleNamespace(mental_state=SimpleNamespace(needs=self.needs)))
        orchestrator = ToolOrchestrator(SimpleNamespace(is_local=local), agent=agent, character_id="sarah")
        with self.system(reply):
            return await orchestrator._execute_gated("start_service", dict(self.args), self.pid)

    async def ctl(self, command, reply=ACTIVE):
        out = io.StringIO()
        args = argparse.Namespace(character="sarah", proposal_id=self.pid)
        with self.system(reply), patch.object(sarah_ctl, "register_all_tools"), contextlib.redirect_stdout(out):
            code = await sarah_ctl._run(args) if command == "run" else sarah_ctl.cmd_show(args)
        self.assertEqual(code, 0)
        return out.getvalue()

    def journal(self):
        return get_reflection_log_store("sarah").list()[0]

    async def test_contradicted_success_blocks_the_goal_and_lowers_morale(self):
        heard = await self.orchestrate(INACTIVE)
        self.assertEqual(self.goals.get_goal(self.gid)["status"], "blocked")
        self.assertLess(self.needs.morale, 0.5)
        self.assertEqual((self.journal()["outcome"], self.journal()["verification"]), ("failure", "contradicted"))
        self.assertIn("reported no error", self.journal()["content"])
        self.assertIn("did NOT take effect", heard)
        entry = self.store.get(self.pid)
        self.assertEqual((entry["status"], entry["verification"]), ("executed", "contradicted"))

    async def test_confirmed_success(self):
        self.assertEqual(await self.orchestrate(ACTIVE), "ok A check confirmed the effect.")
        self.assertGreater(self.needs.morale, 0.5)
        self.assertEqual((self.journal()["outcome"], self.journal()["verification"]), ("success", "confirmed"))

    async def test_unanswered_check_keeps_todays_behaviour_and_says_so(self):
        self.assertEqual(await self.orchestrate(UNKNOWN), "ok")
        self.assertGreater(self.needs.morale, 0.5)
        self.assertEqual(self.journal()["outcome"], "success")
        self.assertIn("was not checked", self.journal()["content"])
        self.assertNotIn("verification", self.store.get(self.pid))

    async def test_operator_run_reports_and_stores_the_verdict(self):
        self.assertIn("the check shows it did NOT take effect", await self.ctl("run", INACTIVE))
        self.assertEqual(self.goals.get_goal(self.gid)["status"], "blocked")
        self.assertIn("the check shows it did NOT take effect", await self.ctl("show"))

    async def test_show_on_a_record_without_a_verdict(self):
        self.store.validate_and_consume(self.pid, "start_service", self.args)
        self.store.record_outcome(self.pid, "ok", success=True)
        self.assertNotIn("verification", ActionProposalStore("sarah").get(self.pid))
        self.assertIn("effect not checked", await self.ctl("show"))

    async def test_a_failed_run_is_not_checked(self):
        registry.register("start_service", lambda service: "Error: no", "fixture")
        with patch.object(asyncio, "create_subprocess_exec", side_effect=AssertionError("checked")) as spawn:
            orchestrator = ToolOrchestrator(SimpleNamespace(is_local=True), character_id="sarah")
            self.assertEqual(await orchestrator._execute_gated("start_service", dict(self.args), self.pid),
                             "Error: no")
        spawn.assert_not_called()
        self.assertEqual(self.store.get(self.pid)["status"], "failed")

    async def test_a_check_cancelled_midway_still_records_the_outcome(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.orchestrate(asyncio.CancelledError())
        self.assertEqual(self.store.get(self.pid)["outcome"], "ok")


if __name__ == "__main__":
    unittest.main()
