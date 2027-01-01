"""#189, BRAIN-12: kept model files are recorded, checked and restored. Small stand-in files."""
from collections import namedtuple
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules import backup, upgrade
from modules.snapshot import parts
import sarah_ctl

try:
    from modules import kept_models
except ImportError:  # the old code: every test fails on what it asserts
    kept_models = None


class Kept(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(kept_models, "model files cannot be kept")
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root / "state-root")))
        self.model = self.root / "tiny.gguf"
        self.model.write_bytes(os.urandom(100_000))
        self.safe = self.root / "backup.gguf"
        shutil.copy(self.model, self.safe)
        self.good = self.model.read_bytes()

    def ctl(self, *words):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl.py", "models", *words]), redirect_stdout(out), redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()

    def keep(self, *more):
        return self.ctl("keep", str(self.model), "--from", "https://me:pw@example.org/tiny", "--licence",
                        "Apache-2.0", "--revision", "r7", *more)

    def test_keep_writes_what_it_is_and_copies_nothing(self):
        before = sorted(path.name for path in self.root.iterdir())
        self.assertEqual(self.keep()[0], 0)
        row = kept_models.load()["tiny.gguf"]
        self.assertEqual((row["size"], row["licence"], row["revision"]), (100_000, "Apache-2.0", "r7"))
        self.assertEqual(row["source"], "https://example.org/tiny")
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), sorted([*before, "state-root"]))
        self.assertIn(row["sha256"], self.ctl("list")[1])

    def test_check_shows_progress_and_says_what_differs(self):
        self.keep()
        with patch.object(kept_models, "CHUNK", 10_000):
            code, said = self.ctl("check")
        self.assertEqual(code, 0)
        self.assertIn("tiny.gguf: 50%", said)
        self.assertIn("tiny.gguf: ok", said)
        self.model.write_bytes(self.good[:-1] + bytes([self.good[-1] ^ 1]))
        self.assertIn("differs: same size", self.ctl("check", "tiny.gguf")[1])
        self.model.write_bytes(b"short")
        self.assertIn("differs: 5 bytes, kept as 100000", self.ctl("check")[1])
        self.model.unlink()
        self.assertEqual(self.ctl("check")[0], 1)

    def test_restore_after_a_deleted_and_after_a_damaged_file(self):
        self.keep()
        for damage in (self.model.unlink, lambda: self.model.write_bytes(b"broken")):
            damage()
            self.assertEqual(self.ctl("restore", "tiny.gguf", str(self.safe), str(self.model))[0], 0)
            self.assertEqual(self.model.read_bytes(), self.good)
            self.assertEqual(self.ctl("check")[0], 0)

    def test_a_wrong_backup_full_disk_or_another_file_changes_nothing(self):
        self.keep()
        self.model.write_bytes(b"broken")
        self.safe.write_bytes(os.urandom(100_000))
        self.assertIn("other content", self.ctl("restore", "tiny.gguf", str(self.safe), str(self.model))[1])
        full = namedtuple("usage", "free")(10)
        with patch.object(kept_models.shutil, "disk_usage", return_value=full):
            self.assertIn("not enough room", self.ctl("restore", "tiny.gguf", str(self.safe), str(self.model))[1])
        other = self.root / "notes.txt"
        other.write_text("mine")
        self.assertEqual(self.ctl("restore", "tiny.gguf", str(self.safe), str(other))[0], 1)
        self.assertEqual((self.model.read_bytes(), other.read_text()), (b"broken", "mine"))
        self.assertEqual(list(self.root.glob(".restore-*")), [])

    def test_a_kept_record_is_not_overwritten_by_other_content(self):
        self.keep()
        self.model.write_bytes(b"broken")
        self.assertEqual(self.keep()[0], 1)
        self.assertEqual(kept_models.load()["tiny.gguf"]["size"], 100_000)
        self.assertEqual(self.keep("--replace")[0], 0)
        self.assertEqual(kept_models.load()["tiny.gguf"]["size"], 6)

    def test_the_list_is_backed_up_versioned_and_left_out_of_snapshots(self):
        self.keep()
        saved = backup.create_backup(self.root / "copy")
        self.assertIn("kept_models.json", json.dumps(json.loads((saved / backup.MANIFEST).read_text())))
        self.assertIn("kept_models.json", {row["name"] for row in upgrade.survey()})
        self.assertIn("kept_models.json", parts.OUT)


if __name__ == "__main__":
    unittest.main()
