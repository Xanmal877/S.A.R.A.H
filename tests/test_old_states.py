"""States written by earlier versions load, stay the same on a second start, and damaged
ones are kept (#111). The archives come from tests/fixtures/make_states.py."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[1]
STATES = REPO / "tests" / "fixtures" / "states"
PROBE = REPO / "tests" / "fixtures" / "probe_state.py"
COMMITS = sorted(path.name for path in STATES.iterdir() if path.is_dir())
# These move on by themselves while she runs; their contents are checked by meaning instead.
MOVING = {"mental_state.json", "inner_world.json", "usage.json", "commitment.json"}


def unpack(commit, home):
    root = Path(home, ".sarah")
    with tarfile.open(STATES / commit / "state.tar.gz") as tar:
        tar.extractall(root, filter="data")
    root.chmod(0o700)
    return root


def probe(home, *args):
    """(problems, everything printed) of today's code on the state under `home`."""
    env = {**os.environ, "HOME": str(home), "SARAH_STATE_DIR": str(Path(home, ".sarah")),
           "PYTHONPATH": os.pathsep.join(filter(None, [str(REPO), os.environ.get("PYTHONPATH")]))}
    done = subprocess.run([sys.executable, "-B", str(PROBE), *args], cwd=REPO, env=env,
                          capture_output=True, text=True, timeout=120)
    lines = [line for line in done.stdout.splitlines() if line.startswith("PROBLEMS ")]
    printed = done.stdout + done.stderr
    if done.returncode or not lines:
        return [f"the probe ended with {done.returncode}"], printed
    return json.loads(lines[-1].removeprefix("PROBLEMS ")), printed


def rows(path):
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {name: [dict(r) for r in conn.execute(f"SELECT * FROM {name}")]
                for name in names if not name.startswith("sqlite_")}


def records(root, names):
    """The content of each named state file."""
    return {name: rows(root / name) if name.endswith(".sqlite") else json.loads((root / name).read_text())
            for name in names}


def kept(old, new) -> bool:
    """Everything in `old` is still in `new`; additions are allowed, changes are not."""
    if isinstance(old, dict):
        return isinstance(new, dict) and all(k in new and kept(v, new[k]) for k, v in old.items())
    if isinstance(old, list):
        return isinstance(new, list) and all(any(kept(item, other) for other in new) for item in old)
    return type(old) is type(new) and old == new


def archived(root):
    return sorted(path.relative_to(root).as_posix() for path in root.rglob("*")
                  if path.is_file() and path.suffix != ".lock" and path.name not in MOVING)


def files(root):
    """Every byte under the state root, lock files aside."""
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*")
            if path.is_file() and path.suffix != ".lock"}


def before_upgrade(root):
    return sorted(root.glob("backups/*-before-upgrade"))


def ctl(home, *args, code=REPO):
    env = {**os.environ, "HOME": str(home), "SARAH_STATE_DIR": str(Path(home, ".sarah"))}
    return subprocess.run([sys.executable, "-B", *args], cwd=code, env=env,
                          capture_output=True, text=True, timeout=120)


class Probing(unittest.TestCase):
    def check(self, home, *args):
        problems, printed = probe(home, *args)
        self.assertEqual(problems, [], printed[-4000:])
        return printed

    def assert_kept(self, before, after):
        for name, content in before.items():
            self.assertTrue(kept(content, after[name]), f"{name} changed:\n{content}\n{after[name]}")


class OldStates(Probing):
    def assert_one_backup(self, root, names, written):
        """One verified backup, holding the state as the old version left it."""
        made = before_upgrade(root)
        self.assertEqual(len(made), 1)
        saved = [name for name in names if (made[0] / name).is_file()]
        self.assertTrue(set(saved) >= {name for name in names if name.startswith("state/")})
        self.assert_kept({name: written[name] for name in saved}, records(made[0], saved))
        verified = ctl(root.parent, "sarah_ctl.py", "verify-backup", str(made[0]))
        self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)

    def test_there_are_states_from_several_versions(self):
        self.assertGreaterEqual(len(COMMITS), 6)
        for commit in COMMITS:
            self.assertLess((STATES / commit / "state.tar.gz").stat().st_size, 200_000)

    def test_each_old_state_loads_starts_twice_and_keeps_every_record(self):
        for commit in COMMITS:
            with self.subTest(commit=commit), tempfile.TemporaryDirectory() as home:
                root = unpack(commit, home)
                names = archived(root)
                written = records(root, names)
                expected = str(STATES / commit / "expected.json")
                self.check(home, "load", expected)
                self.check(home, "start")
                first = records(root, names)
                self.assert_kept(written, first)
                self.assert_one_backup(root, names, written)
                self.check(home, "start")
                self.assertEqual(len(before_upgrade(root)), 1, "one backup per upgrade")
                self.assert_kept(first, records(root, names))
                self.check(home, "load", expected, "--ran")


DAMAGE = {
    "cut": lambda data: data[:len(data) // 2],
    "wrong type": lambda data: b'["not", "a", "store"]',
    "newer version": lambda data: json.dumps(
        {**json.loads(data), "version": 99, "schema_version": 99, "from_the_future": True}).encode(),
}


class DamagedStates(unittest.TestCase):
    """The newest archive has every store."""

    def surviving(self, root, name, bytes_):
        path = root / name
        return any(other.read_bytes() == bytes_ for other in path.parent.glob(path.name + "*"))

    def test_a_damaged_file_is_never_emptied_or_replaced(self):
        with tempfile.TemporaryDirectory() as home:
            names = [n for n in archived(unpack("42b8cae", home))]
        names += sorted("state/sarah/" + name for name in MOVING - {"usage.json"}) + ["usage.json"]
        for how, damage in DAMAGE.items():
            with self.subTest(how=how), tempfile.TemporaryDirectory() as home:
                root = unpack("42b8cae", home)
                damaged = {}
                for name in names:
                    if how == "cut" or name.endswith(".json") and self.takes(root / name, how):
                        damaged[name] = damage((root / name).read_bytes())
                        (root / name).write_bytes(damaged[name])
                problems, printed = probe(home, "start")
                lost = [n for n, data in damaged.items() if not self.surviving(root, n, data)]
                self.assertEqual(lost, [], printed[-4000:])

    @staticmethod
    def takes(path, how):
        return how != "newer version" or isinstance(json.loads(path.read_text()), dict)


class NewerStates(Probing):
    def make_newer(self, path):
        if path.suffix == ".sqlite":
            with sqlite3.connect(path) as conn:
                conn.execute("PRAGMA user_version = 99")
            conn.close()
        else:
            path.write_bytes(DAMAGE["newer version"](path.read_bytes()))

    def assert_refused(self, home, root, named):
        there = files(root)
        problems, printed = probe(home, "start")
        self.assertNotEqual(problems, [], printed[-3000:])
        self.assertIn("a newer S.A.R.A.H wrote this state", printed)
        self.assertIn(named, printed)
        self.assertEqual(files(root), there, "a refused start must change nothing")

    def test_one_newer_store_stops_the_start(self):
        for name in ("mental_state.json", "goals.json", "semantic_memory.sqlite",
                     "personality_growth.json", "inner_world.json", "identity_state.json"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as home:
                root = unpack("42b8cae", home)
                self.make_newer(root / "state" / "sarah" / name)
                self.assert_refused(home, root, name)

    def test_a_newer_record_stops_the_start(self):
        with tempfile.TemporaryDirectory() as home:
            root = unpack("42b8cae", home)
            record = {"code": "f" * 12, "schema": {"mental_state.json": 2}}
            (root / "state" / "written_by.json").write_text(json.dumps(record))
            self.assert_refused(home, root, "mental_state.json is at schema 2")


class Upgrading(Probing):
    def test_no_backup_no_start(self):
        with tempfile.TemporaryDirectory() as home:
            root = unpack("2376783", home)
            (root / "backups").write_text("not a folder")
            there = files(root)
            problems, printed = probe(home, "start")
            self.assertNotEqual(problems, [])
            self.assertIn("backup before the upgrade failed", printed)
            self.assertIn("upgrade --check", printed)
            self.assertEqual(files(root), there)

    def test_a_later_code_version_backs_up_once_more(self):
        with tempfile.TemporaryDirectory() as home:
            root = unpack("2376783", home)
            self.check(home, "start")
            record = root / "state" / "written_by.json"
            older = {**json.loads(record.read_text()), "code": "an-older-one"}
            record.write_text(json.dumps(older))
            time.sleep(1.1)  # backup folders are named to the second
            self.check(home, "start")
            self.assertEqual(len(before_upgrade(root)), 2)
            self.assertNotEqual(json.loads(record.read_text())["code"], "an-older-one")
            pruned = ctl(home, "sarah_ctl.py", "prune-backups", "--keep", "1")
            self.assertEqual((pruned.returncode, len(before_upgrade(root))), (0, 2), pruned.stderr)

    def test_an_empty_state_needs_no_backup(self):
        with tempfile.TemporaryDirectory() as home:
            self.check(home, "start")
            root = Path(home, ".sarah")
            self.assertEqual(before_upgrade(root), [])
            self.assertTrue((root / "state" / "written_by.json").is_file())

    def test_check_reports_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as home:
            root = unpack("4c31591", home)
            there = files(root)
            done = ctl(home, "sarah_ctl.py", "upgrade", "--check")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            for wanted in ("state/sarah/goals.json (version 1)", "column source_kind in facts",
                           "-before-upgrade"):
                self.assertIn(wanted, done.stdout)
            self.assertEqual(files(root), there)
            (root / "state" / "sarah" / "goals.json").write_text("{cut")
            done = ctl(home, "sarah_ctl.py", "upgrade", "--check")
            self.assertEqual(done.returncode, 1)
            self.assertIn("PROBLEM: unreadable", done.stdout)


class GoingBack(Probing):
    """The released version before the upgrade loads what the restore brings back."""

    def old_code(self, commit, folder):
        archive = Path(folder, "old.tar")
        made = subprocess.run(["git", "-C", str(REPO), "archive", "-o", str(archive), commit],
                              capture_output=True, text=True, timeout=120)
        if made.returncode:
            self.skipTest(f"no git history for {commit}: {made.stderr.strip()}")
        code = Path(folder, "code")
        with tarfile.open(archive) as tar:
            tar.extractall(code, filter="data")
        return code

    def old_load(self, home, code):
        done = ctl(home, "-m", "modules.restore_drill", code=code)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def test_upgrade_use_restore_and_the_old_code_loads_it_again(self):
        for commit in ("f9e2812", "2376783"):
            with self.subTest(commit=commit), tempfile.TemporaryDirectory() as home, \
                    tempfile.TemporaryDirectory() as folder:
                root, code = unpack(commit, home), self.old_code(commit, folder)
                names = [name for name in archived(root) if name.startswith("state/")]
                written = records(root, names)
                before = self.old_load(home, code)
                self.check(home, "start")
                self.check(home, "use")
                self.assertNotEqual(records(root, names), written)
                done = ctl(home, "sarah_ctl.py", "restore", str(before_upgrade(root)[0]), "--yes")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(self.old_load(home, code), before)
                self.assertEqual(records(root, names), written)
                self.assertFalse((root / "state" / "written_by.json").exists(),
                                 "so the next upgrade backs up again")


if __name__ == "__main__":
    unittest.main()
