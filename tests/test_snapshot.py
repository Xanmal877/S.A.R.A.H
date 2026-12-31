from contextlib import closing, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import sarah_ctl
from modules import backup
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.snapshot import Refused, actions, archive, install
from modules.soul import personality_growth as growth
from modules.soul.goals.goals import GoalStore

REPO = Path(__file__).resolve().parents[1]
STOPPED = (1, "not running", "none recorded")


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


class Forgotten(Case):
    def setUp(self):
        super().setUp()
        self.use(Path(shutil.copytree(self.filled, self.home / ".sarah")))

    def database(self, name):
        return self.root / "state/sarah" / name

    def test_no_free_page_and_no_forgotten_row_carries_old_text(self):
        for name, table, column in (("semantic_memory.sqlite", "facts", "value"),
                                    ("episodes.sqlite", "episodes", "content")):
            with closing(sqlite3.connect(self.database(name))) as conn:
                conn.execute("PRAGMA secure_delete=OFF")
                conn.execute("CREATE TABLE junk (text)")
                conn.execute("INSERT INTO junk VALUES (?)", ("CANARY-FREE-PAGE " * 2000,))
                conn.commit()
                conn.execute("DROP TABLE junk")
                conn.commit()
            self.assertIn(b"CANARY-FREE-PAGE", self.database(name).read_bytes(), name)
        store = SemanticMemoryStore("sarah")
        store.forget_fact(store.add_fact("password_hint", "CANARY-FORGOTTEN blue heron"), "asked")
        self.export()
        self.assertNotIn(b"CANARY", self.file.read_bytes())

    def test_local_only_marks_stay(self):
        with closing(sqlite3.connect(self.database("semantic_memory.sqlite"))) as conn, conn:
            conn.execute("UPDATE facts SET local_only=1 WHERE topic='favourite_tea'")
        (self.database("memory.json.local_only")).write_text('{"made_up_key": true}')
        self.export()
        inside = members(self.file)
        self.assertEqual(json.loads(inside["state/sarah/memory.json.local_only"]), {"made_up_key": True})
        copy = self.home / "facts.sqlite"
        copy.write_bytes(inside["state/sarah/semantic_memory.sqlite"])
        with closing(sqlite3.connect(copy)) as conn:
            marked = conn.execute("SELECT DISTINCT topic FROM facts WHERE local_only=1").fetchall()
        self.assertEqual(marked, [("favourite_tea",)])


def tree(base):
    return {p.relative_to(base).as_posix(): p.read_bytes() if p.is_file() else None
            for p in base.rglob("*")}


def ctl(*words):
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out), patch.object(sys, "argv", ["sarah_ctl", *words]):
        code = sarah_ctl.main()
    return code, out.getvalue()


class Show(Case):
    def test_says_what_is_in_it_and_changes_nothing(self):
        self.export()
        self.use(self.home / "clean")
        before = tree(self.home)
        code, said = ctl("snapshot", "show", str(self.file))
        self.assertEqual(code, 0, said)
        self.assertIn("A snapshot of sarah", said)
        self.assertIn(" facts", said)
        self.assertIn("hive_config.json: model and network settings", said)
        self.assertNotIn("green tea", said)
        self.assertEqual(tree(self.home), before)


class Import(Case):
    def setUp(self):
        super().setUp()
        source = Path(shutil.copytree(self.filled, self.home / "source"))
        self.use(source)
        store = GoalStore("sarah")
        self.own = store.create_goal("Look at the made-up stars", origin="self")
        self.export()
        self.use(self.home / "target")

    def state(self):
        return tree(self.root / "state")

    def test_into_a_clean_root_with_her_own_goals_paused(self):
        with patch("sarah_ctl._daemon_status", return_value=STOPPED):
            code, said = ctl("snapshot", "import", str(self.file))
        self.assertEqual(code, 0, said)
        goals = {goal["goal_id"]: goal for goal in GoalStore("sarah").list_goals()}
        self.assertTrue(goals[self.own]["paused"])
        self.assertEqual([g for g in goals.values() if g["goal_id"] != self.own and g.get("paused")], [])
        self.assertFalse((self.root / "state/sarah/action_proposals.json").exists())
        for path in (self.root / "state").rglob("*"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600, path)
        self.assertEqual(list(self.root.glob(".import-*")), [])

    def test_refused_while_the_daemon_runs(self):
        with patch("sarah_ctl._daemon_status", return_value=(0, "running", "ok")):
            code, said = ctl("snapshot", "import", str(self.file))
        self.assertEqual(code, 1)
        self.assertIn("stop the daemon", said)
        self.assertFalse(self.root.exists())

    def test_her_own_data_needs_replace_which_backs_it_up_first(self):
        SemanticMemoryStore("sarah").add_fact("only_here", "the old computer")
        before = self.state()
        with self.assertRaisesRegex(Refused, "--replace"):
            install.install(self.file, growth)
        self.assertEqual(self.state(), before)
        done = install.install(self.file, growth, replace=True)
        self.assertEqual(backup.verify_backup(done["backup"]), [])
        self.assertEqual(tree(done["previous"]), before)
        self.assertNotIn("only_here", [f["topic"] for f in SemanticMemoryStore("sarah").retrieve(limit=50)])

    def test_an_interruption_leaves_the_old_state_or_the_new_one(self):
        SemanticMemoryStore("sarah").add_fact("only_here", "the old computer")
        old = self.state()
        for broken in ("_write_synced", "_sync_folder", "_exchange"):
            with self.subTest(broken), patch.object(install, broken, side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    install.install(self.file, growth, replace=True)
                self.assertEqual(self.state(), old)
                self.assertEqual(list(self.root.glob(".import-*")), [])
                time.sleep(0.01)
        with patch.object(install.os, "rename", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                install.install(self.file, growth, replace=True)
        self.assertNotEqual(self.state(), old)
        self.assertIn("sarah/goals.json", self.state())
        self.assertEqual([tree(p / "state") for p in self.root.glob(".import-*")], [old])


if __name__ == "__main__":
    unittest.main()
