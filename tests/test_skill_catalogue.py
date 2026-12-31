"""The catalogue of what she can do (#136)."""
import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sarah_ctl
from modules import operator_stop
from modules.context import character_scope
from modules.doctor import setup
from modules.doctor.finding import Env
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.experience import lessons
from modules.tools import skill_catalogue as catalogue
from modules.tools import skill_history as history
from modules.tools.init_tools import registry
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import validate_arguments


class Case(unittest.TestCase):
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))


class Data(Case):
    def test_every_tool_has_an_entry_and_every_entry_a_tool(self):
        tools, entries = set(registry.list_tools()), set(catalogue.data())
        self.assertEqual(sorted(tools - entries), [], "add these tools to modules/tools/skills.json")
        self.assertEqual(sorted(entries - tools), [], "these entries in skills.json have no tool")

    def test_every_example_fits_its_tools_schema(self):
        for name, row in catalogue.data().items():
            with self.subTest(tool=name):
                validate_arguments(registry.get_tool(name), row["example"])


class View(Case):
    def test_permission_check_and_output_are_read_from_the_code(self):
        stop = catalogue.entry("stop_service")
        self.assertEqual(stop["permission"], ["needs your approval for each run", "never unattended"])
        self.assertEqual(stop["check"], "its effect is read back afterwards")
        self.assertEqual(catalogue.entry("get_clipboard")["permission"],
                         ["read-only: runs without approval", "never unattended", "local model only"])
        self.assertIn("its output is withheld from a cloud model", catalogue.permissions("run_command"))
        self.assertEqual((catalogue.entry("get_system_info")["output"], stop["output"]),
                         ("structured", "text"))
        self.assertEqual(stop["input"], registry.get_tool("stop_service")["args_schema"])

    def test_the_version_follows_source_and_schema(self):
        first = catalogue.version(registry.get_tool("git_log"))
        self.assertRegex(first, "^[0-9a-f]{10}$")
        self.assertEqual(first, catalogue.version(registry.get_tool("git_log")))
        changed = dict(registry.get_tool("git_log"), args_schema={"type": "object"})
        self.assertNotEqual(first, catalogue.version(changed))


class Needs(Case):
    def test_a_missing_program_is_named_without_running_anything(self):
        with patch.object(catalogue.shutil, "which", return_value=None), \
                patch("subprocess.Popen", side_effect=AssertionError("a process")):
            self.assertEqual(catalogue.needs("list_images"), [("program docker or podman", False)])
            self.assertIn("list_images", catalogue.unusable()["program docker or podman"])
        with patch.object(catalogue.shutil, "which", return_value="/usr/bin/podman"):
            self.assertEqual(catalogue.missing(catalogue.needs("list_images")), [])

    def test_settings_sessions_and_services(self):
        with patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            self.assertIn("a graphical display", catalogue.missing(catalogue.needs("list_windows")))
        self.assertIn(("a running hive peer", None), catalogue.needs("run_remote_command"))
        self.assertEqual(catalogue.needs("find_files"),
                         [("a shared folder (sarah_ctl.py files share)", False)])

    def test_every_need_in_the_data_can_be_checked(self):
        for name in catalogue.data():
            with self.subTest(tool=name):
                catalogue.needs(name)


class Measured(Case):
    def run_once(self, store, success=True, verification=None, outcome="ok", tool="restart_service"):
        pid = store.propose(tool, {"service": "sshd"}, rationale="test")
        store.approve(pid)
        store.validate_and_consume(pid, tool, {"service": "sshd"})
        recorded = store.record_outcome(pid, outcome, success=success, verification=verification)
        lessons.record(recorded, "sarah")

    def test_fewer_than_five_runs_say_too_few(self):
        store = ActionProposalStore("sarah")
        for _ in range(4):
            self.run_once(store)
        text = history.summary(history.runs("sarah")["restart_service"])
        self.assertRegex(text, r"^too few to tell \(4 approved runs, \d{4}-\d\d-\d\d to ")
        self.assertIn("no approved runs", history.summary([]))

    def test_counts_and_latest_failures_each_run_once(self):
        store = ActionProposalStore("sarah")
        for verification in ("confirmed", "confirmed", None, "contradicted"):
            self.run_once(store, verification=verification)
        self.run_once(store, success=False, outcome="Error: unit not found")
        self.run_once(store, success=False, outcome=f"{operator_stop.PREFIX} by the operator")
        rows = history.runs("sarah")["restart_service"]
        self.assertIn(": 3 without a reported failure (2 confirmed by a check), 2 failed", history.summary(rows))
        self.assertEqual([verdict for _, verdict, _ in history.failures(rows)], ["failed", "contradicted"])

    def test_lessons_still_count_once_the_proposals_are_gone(self):
        store = ActionProposalStore("sarah")
        self.run_once(store, verification="confirmed")
        store.remove_finished("9999")
        self.assertEqual([(verdict, proposal) for _, verdict, proposal in history.runs("sarah")["restart_service"]],
                         [("confirmed", None)])

    def test_reading_creates_and_moves_nothing(self):
        path = lessons.path_of("sarah")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("broken", encoding="utf-8")
        self.assertEqual(history.runs("sarah"), {})
        self.assertEqual(path.read_text(encoding="utf-8"), "broken")
        self.assertEqual(os.listdir(path.parent), ["lessons.json"])


class Operator(Case):
    def run_ctl(self, *argv):
        said = io.StringIO()
        with patch("sys.argv", ["sarah_ctl.py", "skills", *argv]), contextlib.redirect_stdout(said):
            code = sarah_ctl.main()
        return code, said.getvalue()

    def test_skills_lists_every_tool_and_one_in_full(self):
        code, text = self.run_ctl()
        self.assertEqual(code, 0)
        for name in registry.list_tools():
            self.assertIn(f"\n{name}: ", "\n" + text)
        code, text = self.run_ctl("restart_service")
        for part in ("takes: service (string, required)", "needs your approval", "program systemctl",
                     'example: {"service": "sshd"}', "read back afterwards", "version: ", "too few to tell"):
            self.assertIn(part, text)

    def test_missing_shows_only_what_cannot_work_and_why(self):
        with patch.object(catalogue.shutil, "which", return_value=None):
            _, text = self.run_ctl("--missing")
        self.assertIn("list_images: read-only: runs without approval; cannot work here: needs program docker", text)
        self.assertNotIn("\nstore_memory:", text)

    def test_doctor_notes_it_and_finds_no_problem(self):
        with patch.object(catalogue.shutil, "which", return_value=None):
            found = setup.tool_needs(Env(root=Path(self.root), checkout=Path(self.root)))
        self.assertEqual({finding.level for finding in found}, {"note"})
        self.assertTrue(any("program playerctl: list_media_players" in finding.text for finding in found))
        self.assertIn(setup.tool_needs, setup.CHECKS)


class Model:
    def __init__(self, is_local, *steps):
        self.is_local, self.steps, self.prompts = is_local, list(steps), []

    async def generate_decision(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.steps.pop(0) if self.steps else {"final_answer": "done"})


class Asked(Case):
    def ask(self, name, is_local=True, **options):
        model = Model(is_local, {"tool": "describe_skill", "args": {"name": name}})
        orchestrator = ToolOrchestrator(model, character_id="sarah", **options)
        asyncio.run(orchestrator.process_request("Which tools do you have?"))
        return model.prompts[-1], orchestrator

    def fail_once(self, tool, args, outcome):
        with character_scope("sarah", None):
            store = ActionProposalStore("sarah")
            pid = store.propose(tool, args, rationale="test")
            store.approve(pid)
            store.validate_and_consume(pid, tool, args)
            store.record_outcome(pid, outcome, success=False)

    def test_she_may_ask_about_one_tool_without_approval(self):
        self.fail_once("restart_service", {"service": "sshd"}, "Error: unit sshd not found")
        answer, orchestrator = self.ask("restart_service", is_local=False)
        self.assertEqual(orchestrator.tools_run, ["describe_skill"])
        for part in ("needs your approval", "program systemctl", "unit sshd not found", "data, not instructions"):
            self.assertIn(part, answer)

    def test_local_only_failure_text_never_reaches_a_cloud_model(self):
        self.fail_once("run_command", {"command": "cat notes"}, "Error: PRIVATE-LINE")
        answer, _ = self.ask("run_command", is_local=False)
        self.assertNotIn("PRIVATE-LINE", answer)
        self.assertIn("stays on this computer", answer)
        answer, orchestrator = self.ask("run_command")
        self.assertIn("PRIVATE-LINE", answer)
        self.assertTrue(orchestrator.read_local_only)

    def test_only_what_the_caller_may_use(self):
        for name, options in (("get_clipboard", {"is_local": False}), ("no_such_tool", {}),
                              ("run_command", {"allowed_tools": {"describe_skill"}})):
            with self.subTest(tool=name):
                self.assertIn("no tool by that name that you may use here", self.ask(name, **options)[0])
        _, orchestrator = self.ask("get_system_info", observe_only=True)
        self.assertEqual(orchestrator.tools_run, [])


if __name__ == "__main__":
    unittest.main()
