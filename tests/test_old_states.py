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


class OldStates(unittest.TestCase):
    def check(self, home, *args):
        problems, printed = probe(home, *args)
        self.assertEqual(problems, [], printed[-4000:])
        return printed

    def assert_kept(self, before, after):
        for name, content in before.items():
            self.assertTrue(kept(content, after[name]), f"{name} changed:\n{content}\n{after[name]}")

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
                self.check(home, "start")
                self.assert_kept(first, records(root, names))
                self.check(home, "load", expected, "--ran")


DAMAGE = {
    "cut": lambda data: data[:len(data) // 2],
    "wrong type": lambda data: b'["not", "a", "store"]',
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


if __name__ == "__main__":
    unittest.main()
