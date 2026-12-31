"""The catalogue of what she can do (#136)."""
import os
import tempfile
import unittest
from unittest.mock import patch

from modules.tools import skill_catalogue as catalogue
from modules.tools.init_tools import registry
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


if __name__ == "__main__":
    unittest.main()
