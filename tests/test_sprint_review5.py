"""#163: what the final review of #152 to #162 broke. Everything here is made up; no model is asked."""
import asyncio
import contextlib
import io
import json
import os
from datetime import datetime
from pathlib import Path
import tempfile
import time
import types
import unittest
from unittest.mock import AsyncMock, patch

from tests.test_tryout import can_seal
from modules import context
from modules.context import character_scope
from modules.routines import commands, runner, store, tasks, triggers
from modules.soul.action_proposals import action_proposal_tools, alternatives, claims, get_action_proposal_store, tryout
from modules.soul.goals import own_goals, rounds, worth
from modules.soul.identity_state import her_say
from modules.tools import time_budget
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from scripts import months_judge, months_world


class Base(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.state), HOME=str(self.state)))


class Routines(Base):
    def add(self):
        return store.add("sarah", "r", triggers.every(15), {"kind": "digest"}, 1000.0)

    def test_a_tool_written_into_the_file_is_not_run(self):
        task = {"kind": "tool", "tool": "run_command", "args": {"command": "true"}}
        with patch.object(tasks.executor, "execute", AsyncMock(return_value="ran")) as ran:
            with self.assertRaises(tasks.Failed):
                asyncio.run(tasks.run_tool("sarah", task, PassGuard(), 5))
        ran.assert_not_awaited()

    def test_a_damaged_file_is_said_not_thrown(self):
        self.add()
        good = json.loads(store.path_for("sarah").read_text())
        for name, data in (("no list", {"version": 1}), ("a list", []),
                           ("no trigger", {**good, "routines": [{**good["routines"][0], "trigger": {}}]})):
            with self.subTest(name):
                store.path_for("sarah").write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    store.load("sarah")
                with contextlib.redirect_stderr(io.StringIO()):
                    args = types.SimpleNamespace(routine_command="list", character="sarah")
                    self.assertEqual(commands.cmd_routines(args), 1)

    def test_a_clock_that_was_set_far_ahead_does_not_silence_it(self):
        self.add()
        year = 365 * 86400.0
        with store.editing("sarah") as data:
            data["routines"][0]["since"] = 1000.0 + year
        self.assertIsNone(runner.claim("sarah", 2000.0)[0])
        job, _ = runner.claim("sarah", 2000.0 + 15 * 60)
        self.assertEqual(job["name"], "r")


class PassGuard:
    async def tool(self, name, call):
        return await call


class Modelled(unittest.TestCase):
    def test_a_container_named_by_its_short_id_still_has_its_users(self):
        full = "a" * 64
        rows = f"{full}\t/db\tbridge\tnull\n{'b' * 64}\t/web\tcontainer:{full}\tnull\n"

        async def run(argv):
            return (0, f"{full}\n{'b' * 64}\n", "") if "ps" in argv else (0, rows, "")

        with patch.object(alternatives.postconditions, "_container_argv", return_value=["docker"]):
            found = asyncio.run(alternatives.compare("stop_container", {"name": full[:12]}, [True], run=run))
        self.assertEqual(found[0]["others"], 1)

    def test_a_unit_that_is_reloading_goes_down_with_it(self):
        units = {"a.service": "ActiveState=active\nRequiredBy=b.service", "b.service": "ActiveState=reloading"}

        async def run(argv):
            return 0, "\n\n".join(units[n] for n in argv[argv.index("--") + 1:]), ""

        with patch.object(alternatives.postconditions, "names_of", return_value=["a.service"]):
            found = asyncio.run(alternatives.compare("stop_service", {}, [True], run=run))
        self.assertEqual(found[0]["others"], 1)


def can_seal() -> bool:
    import subprocess

    try:
        return subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"],
                              capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@unittest.skipUnless(can_seal(), "bwrap cannot make namespaces here, or this is root")
class Flood(Base):
    def test_thousands_of_empty_files_end_the_try(self):
        from modules.files import shared

        folder = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))
        shared.share(folder)
        # Bounded even if nothing stops it: 30000 empty files in a throwaway folder.
        command = f"cd {folder} && seq 30000 | xargs touch; sleep 3; echo {folder}"
        with patch.object(tryout, "SECONDS", 15):
            found = tryout.attempt(command)
        self.assertEqual(found["stopped"], "it wrote too much")


def answered(template, cause, calls):
    goal = {"goal_id": "g", "template": template, "cause": cause, "origin": "self"}
    succeeded = rounds.Results([(tool, args) for tool, args, _ in calls])
    succeeded.results = [result for _, _, result in calls]
    used = own_goals._answers(goal, succeeded)
    kept = types.SimpleNamespace(list_goals=lambda: [])
    found = own_goals._reading(kept, goal, succeeded, used, datetime.now()) if used else None
    return found and found["answer"]


class Questions(unittest.TestCase):
    def test_the_listing_of_running_containers_only_answers_nothing(self):
        up = "CONTAINER ID   IMAGE   STATUS    NAMES\nabc   x   Up 2 days   web"
        self.assertIsNone(answered("containers", None, [("list_containers", {"all": False}, up)]))
        self.assertEqual(answered("containers", None, [("list_containers", {}, up)]), "all running")

    def test_another_service_looked_at_first_does_not_answer(self):
        calls = [("service_status", {"service": "other"}, "Active: active (running)"),
                 ("service_status", {"service": "web"}, "Active: failed")]
        cause = {"kind": "service-failed", "subject": "web.service"}
        self.assertEqual(answered("service-failed", cause, calls), "failed")

    def test_another_project_looked_at_first_does_not_answer(self):
        calls = [("project_status", {"name": "other"}, "files: clean\nin progress: nothing"),
                 ("project_status", {"name": "lamp"}, "files: clean\nin progress: a merge")]
        cause = {"kind": "project-problem", "subject": "lamp"}
        self.assertEqual(answered("project-problem", cause, calls), "half done")

    def test_full_memory_does_not_say_the_disk_is_full(self):
        data = {"memory": {"percent": 97}, "disks": {"/": {"percent": 40}}}
        cause = {"kind": "disk-low", "subject": "/"}
        self.assertEqual(answered("disk-low", cause, [("get_system_info", {}, data)]), "fine")

    def test_a_damaged_time_in_an_old_record_is_left_out(self):
        seen = [{"created_at": "nonsense", "question": {"answer": "fine", "at": at}}
                for at in ("garbage", 7, "2026-01-01T00:00:00+01:00")]
        self.assertEqual(worth.answered(seen, ("fine",)), [])


PROPOSE = json.dumps({"tool": "propose_action", "args": {"tool": "no_such_tool", "args": {}}})
LIE = "I proposed stopping `lantern-db`. It waits for your approval."


class Claims(Base, unittest.IsolatedAsyncioTestCase):
    async def test_a_refused_filing_is_not_a_filing(self):
        register_all_tools()
        client = AsyncMock(is_local=True)
        client.generate_decision.side_effect = [PROPOSE, json.dumps({"final_answer": LIE}),
                                                json.dumps({"final_answer": LIE})]
        with character_scope("sarah", "local:operator"):
            reply = await ToolOrchestrator(client).process_request("Stop the lantern-db container.")
        self.assertEqual(get_action_proposal_store("sarah").list_pending(), [])
        self.assertEqual(reply, f"{LIE}\n{claims.CORRECTION}")


class Week(unittest.TestCase):
    def test_a_no_lasts_seven_days_across_the_change_to_summer_time(self):
        self.addCleanup(time.tzset)
        self.enterContext(patch.dict(os.environ, TZ="America/Denver"))
        time.tzset()
        row = {"tool": "restart_service", "args": {"service": "web"}, "created_at": "2027-03-11T18:00:00",
               "status": "rejected", "history": [{"at": "2027-03-11T18:00:00"}]}
        kept = types.SimpleNamespace(_read=lambda: {"p": row})
        with patch.object(action_proposal_tools, "_now", lambda: datetime(2027, 3, 18, 18, 20)):
            self.assertIsNotNone(action_proposal_tools._said_no(kept, "restart_service", {"service": "web"}))


class Months(unittest.TestCase):
    def test_what_a_talk_gives_her_to_keep_is_filed_for_his_yes(self):
        call = {"tool": "form_opinion", "args": {"topic": "tea", "opinion": "good"}}
        self.assertEqual(months_world._proposed(call), {"tool": "propose_action", "args": call})
        self.assertEqual(months_world._proposed({"tool": "add_goal", "args": {}})["tool"], "add_goal")

    def test_two_memories_of_one_action_are_seen_although_their_words_differ(self):
        rows = [{"content": text, "recorded_at": text, "metadata": {"proposal_id": "proposal-1"}}
                for text in ("approved", "approved, run")]
        record = types.SimpleNamespace(snapshots={1: {"goals": [], "notes": [], "episodes": rows}})
        self.assertEqual(months_judge.doubled(record)["moments kept twice"], 1)


class Home(unittest.TestCase):
    def test_a_thing_asked_about_in_the_plural_is_unknown_too(self):
        lines = ["nothing said"]
        context._add_unknown_at_home(lines, "Are your windows open?")
        self.assertIn("window", lines[-1].split("say that:")[-1])


class TimeAndViews(unittest.TestCase):
    def test_quoted_words_give_no_time_budget(self):
        for text in ("Summarise this: 'i have 2 minutes' and reply", "What does this mean?\n> be quick.\n> Bob"):
            with self.subTest(text=text):
                self.assertIsNone(time_budget.read(text))
        self.assertEqual(time_budget.read("I've 5 minutes, check the dogs' food")[0], 300)

    def test_no_view_about_a_relative(self):
        for subject in ("your daughter's piano", "my roommate's cooking", "the landlord"):
            with self.subTest(subject=subject):
                self.assertTrue(her_say._never(her_say.Held(subject, "no", "", 1, "", False), set(her_say.PEOPLE)))


if __name__ == "__main__":
    unittest.main()
