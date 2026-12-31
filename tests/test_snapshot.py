import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.snapshot import Refused, actions, archive
from modules.soul import personality_growth as growth

REPO = Path(__file__).resolve().parents[1]


def fill(root):
    """Made-up data in every store, written by the current code (tests/fixtures/fill_state.py)."""
    env = {**os.environ, "HOME": str(root.parent), "SARAH_STATE_DIR": str(root)}
    subprocess.run([sys.executable, "-B", str(REPO / "tests/fixtures/fill_state.py"),
                    str(root.parent / "kept.json")],
                   cwd=REPO, env=env, check=True, capture_output=True, timeout=120)


def members(path):
    with open(path, "rb") as stream:
        return archive.read(stream)


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.filled = Path(folder.name).resolve() / ".sarah"
        fill(cls.filled)

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.home / "she.tar"
        self.use(self.filled)

    def use(self, root):
        self.root = root
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "SARAH_STATE_DIR": str(root)}))

    def export(self, *without, file=None):
        return actions.export(file or self.file, growth, without)


class Export(Case):
    def test_holds_her_and_no_setting_proposal_or_conversation(self):
        manifest = self.export()
        names = {name.rsplit("/", 1)[-1] for name in members(self.file)}
        self.assertEqual(names, {"MANIFEST.json", "identity_state.json", "mental_state.json",
                                 "person_profiles.json", "semantic_memory.sqlite", "episodes.sqlite",
                                 "memory.json", "history.json", "reflection_log.json", "lessons.json",
                                 "goals.json", "inbox.json", "inner_world.json", growth.path_of("sarah").name})
        why = {row["name"] for row in manifest["left_out"]}
        self.assertLessEqual({"conversations.json", "action_proposals.json", "hive_config.json",
                              "screen_grant.json", "shared_folders.json", "usage.json"}, why)
        self.assertEqual(manifest["format"], 1)

    def test_is_private_and_never_replaces_a_file(self):
        self.addCleanup(os.umask, os.umask(0))
        self.export()
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        before = self.file.read_bytes()
        with self.assertRaisesRegex(Refused, "exists already"):
            self.export()
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(os.listdir(self.home), ["she.tar"])

    def test_without_drops_the_named_parts(self):
        manifest = self.export("memories,people", "home")
        self.assertEqual(manifest["parts"], ["goals", "identity", "inbox", "mood", "personality"])
        identity = json.loads(members(self.file)["state/sarah/identity_state.json"])
        self.assertNotIn("relationship_notes", identity)
        with self.assertRaisesRegex(ValueError, "unknown part"):
            self.export("nonsense", file=self.home / "other.tar")


if __name__ == "__main__":
    unittest.main()
