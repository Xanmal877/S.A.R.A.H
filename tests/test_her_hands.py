"""#187: in folders shared for writing she writes new files, and moves or bins them with a yes and an undo."""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.files import shared
from modules.memory.json_file_store import state_root


class Hands(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home, self.notes = root / "home", root / "home" / "notes"
        self.notes.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), SARAH_STATE_DIR=str(root / "state"),
                                     XDG_DATA_HOME=""))

    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl.py", "files", *args]), redirect_stdout(out), redirect_stderr(out):
            try:
                code = sarah_ctl.main()
            except SystemExit as e:
                code = e.code
        return code or 0, out.getvalue()


class Sharing(Hands):
    def test_only_write_shares_for_writing_and_read_only_takes_it_back(self):
        notes = str(self.notes)
        self.ctl("share", notes)
        self.assertEqual(shared.writable(), set())
        self.ctl("share", notes, "--write")
        self.assertEqual(shared.writable(), {self.notes})
        self.assertIn("she may write", self.ctl("list")[1])
        self.ctl("share", notes, "--cloud")
        self.assertEqual((shared.writable(), shared.load()), ({self.notes}, {self.notes: True}))
        self.ctl("share", notes, "--read-only")
        self.assertEqual(shared.writable(), set())
        self.assertNotIn("she may write", self.ctl("list")[1])

    def test_an_old_share_file_reads_only(self):
        state_root().mkdir(mode=0o700, parents=True)
        (state_root() / "shared_folders.json").write_text(
            '{"folders": [{"path": "%s", "cloud": false}]}' % self.notes)
        self.assertEqual((shared.load(), shared.writable()), ({self.notes: False}, set()))

    def test_the_refusals_hold_for_writing(self):
        (self.home / ".hidden").mkdir()
        for folder in (self.home, self.home / ".hidden", state_root(), Path("/")):
            with self.subTest(folder=str(folder)), self.assertRaises(ValueError):
                shared.share(str(folder), write=True)
        self.assertEqual(shared.writable(), set())


if __name__ == "__main__":
    unittest.main()
