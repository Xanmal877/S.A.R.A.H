"""#142 (MEM-12): the skills list says where a tool comes from and which model routes may use it."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.files import shared
from modules.llmClient import LLMClient
from modules.tools import skill_report
from modules.tools.init_tools import registry
from modules.tools.tool_orchestrator import LOCAL_ONLY_TOOLS, SHARED_FILE_TOOLS


class Origin(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HOME": root, "SARAH_STATE_DIR": root}))
        self.enterContext(patch.object(shared, "any_cloud_folder", return_value=False))

    def lines(self):
        return dict(line.split(": ", 1) for line in skill_report.listing("sarah").splitlines()[1:])

    def test_every_tool_names_the_file_of_this_code_it_comes_from(self):
        listed = skill_report.listing("sarah")
        self.assertIn("nothing is loaded from elsewhere", listed.splitlines()[0])
        root = Path(__file__).resolve().parents[1]
        for name, line in self.lines().items():
            with self.subTest(name):
                file = line.split("; from ")[1].split("; ")[0]
                self.assertTrue((root / file).is_file(), line)
        self.assertIn("comes from: built in, modules/tools/skill_report.py;",
                      skill_report.show("describe_skill", "sarah"))

    def test_the_routes_follow_the_local_only_rules(self):
        lines = self.lines()
        for name in registry.list_tools():
            with self.subTest(name):
                local = name in LOCAL_ONLY_TOOLS and name not in SHARED_FILE_TOOLS
                self.assertEqual(lines[name].split("models: ")[1].startswith("local only"), local)
        self.assertIn("cloud for folders marked cloud", lines["find_files"])
        self.assertIn("cloud sees no output", lines["run_command"])

    def test_the_routes_are_the_ones_the_client_would_take(self):
        page = skill_report.show("get_clipboard", "sarah")
        self.assertIn("models here: only a model on this computer (ollama, openai); no cloud route", page)
        page = skill_report.show("get_system_info", "sarah")
        for api in ("ollama-cloud", "openai-codex", "hermes"):
            self.assertIn(api, page)
            self.assertEqual(LLMClient(api_type=api, model="any").route, "cloud")
        self.assertIn("and you marked none", skill_report.show("find_files", "sarah"))


if __name__ == "__main__":
    unittest.main()
