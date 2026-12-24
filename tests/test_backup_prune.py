"""`sarah_ctl.py prune-backups --keep N` deletes only old default backups."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules import backup


class PruneBackups(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        (self.root / "state" / "sarah").mkdir(parents=True)
        (self.root / "state" / "sarah" / "conversations.json").write_text('{"version": 1, "people": {}}')
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.folder = self.root / "backups"

    def fake(self, name, manifest=True):
        path = self.folder / name
        path.mkdir(parents=True)
        if manifest:
            (path / backup.MANIFEST).write_text("{}")
        return path

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue(), err.getvalue()

    def test_only_the_oldest_default_backups_go(self):
        old, middle, new = (self.fake(f"2026122{d}T120000Z") for d in (1, 2, 3))
        stray = self.fake("notes")
        unmarked = self.fake("20261220T120000Z", manifest=False)
        elsewhere = Path(self.enterContext(tempfile.TemporaryDirectory())) / "20261219T120000Z"
        elsewhere.mkdir()
        (elsewhere / backup.MANIFEST).write_text("{}")
        (self.folder / "20261218T120000Z").symlink_to(elsewhere)
        code, out, err = self.ctl("prune-backups", "--keep", "2")
        self.assertEqual(code, 0, err)
        self.assertIn(f"Removed {old}", out)
        self.assertIn("Removed 1 backup(s), kept the newest 2.", out)
        self.assertFalse(old.exists())
        for path in (middle, new, stray, unmarked, elsewhere):
            self.assertTrue(path.exists(), path)

    def test_a_real_backup_counts(self):
        self.fake("20000101T000000Z")
        made = backup.create_backup()
        self.assertEqual(backup.prune_backups(1), [self.folder / "20000101T000000Z"])
        self.assertTrue((made / backup.MANIFEST).is_file())

    def test_keeping_nothing_is_refused(self):
        self.fake("20261221T120000Z")
        for keep in ("0", "-1"):
            code, _, err = self.ctl("prune-backups", "--keep", keep)
            self.assertEqual(code, 1)
            self.assertIn("--keep must be 1 or more", err)
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_no_backups_folder_is_fine(self):
        self.assertEqual(backup.prune_backups(3), [])


if __name__ == "__main__":
    unittest.main()
