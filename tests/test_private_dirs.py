"""On a fresh install every directory Sarah creates is private (0700), not just
the last one: `mkdir(parents=True)` gave `~/.sarah/state` the umask's 0775."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.memory.conversation import record_turn
from modules.memory.json_file_store import private_dirs, write_json_atomic


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class PrivateDirs(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        previous = os.umask(0o002)
        self.addCleanup(os.umask, previous)

    def test_a_fresh_state_tree_is_private_all_the_way_down(self):
        root = self.base / "fresh" / ".sarah"
        with patch.dict(os.environ, SARAH_STATE_DIR=str(root)):
            record_turn("sarah", "local:operator", "hello", "hi", local=False)
        for path in (root.parent, root, root / "state", root / "state" / "sarah"):
            with self.subTest(path=str(path.relative_to(self.base))):
                self.assertEqual(mode(path), 0o700)
        self.assertEqual(mode(root / "state" / "sarah" / "conversations.json"), 0o600)

    def test_existing_directories_are_left_alone(self):
        shared = self.base / "shared"
        shared.mkdir(mode=0o755)
        os.chmod(shared, 0o755)
        write_json_atomic(shared / "a" / "b" / "file.json", {})
        self.assertEqual(mode(shared), 0o755)
        self.assertEqual((mode(shared / "a"), mode(shared / "a" / "b")), (0o700, 0o700))

    def test_other_creators_use_it(self):
        from modules.system import file_watcher
        watch = self.base / "home" / ".sarah" / "watch"
        with patch.object(file_watcher, "SNAPSHOT_DIR", str(watch)):
            file_watcher._snapshot_path("/tmp")
        self.assertEqual((mode(watch.parent), mode(watch)), (0o700, 0o700))
        private_dirs(self.base / "x" / "y")
        self.assertEqual(mode(self.base / "x"), 0o700)


if __name__ == "__main__":
    unittest.main()
