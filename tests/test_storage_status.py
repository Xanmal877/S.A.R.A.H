"""OPS-12: `sarah_ctl.py status` says how much space is free where the state
lives and how old the newest backup is, without creating or contacting
anything."""
import contextlib
import io
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules import backup
from modules.hive import config


def _tree(root):
    return {str(p.relative_to(root)): p.lstat().st_mtime_ns for p in root.rglob("*")}


class StorageStatus(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home / ".sarah"
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), SARAH_STATE_DIR=str(self.root)))
        self.enterContext(patch.object(config, "CONFIG_PATH", str(self.root / "hive_config.json")))

    def storage(self):
        before = _tree(self.home)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch("sys.argv", ["sarah_ctl", "status"]):
            sarah_ctl.main()
        self.assertEqual(_tree(self.home), before)
        return dict(line.split(": ", 1) for line in out.getvalue().splitlines())["storage"]

    def test_a_fresh_install_has_no_backups(self):
        line = self.storage()
        self.assertRegex(line, rf"^\d+\.\d GB free at {self.root}; no backups in {self.root}/backups$")
        self.assertFalse(self.root.exists())

    def test_the_newest_backup_age_is_shown(self):
        now = datetime.now(timezone.utc)
        for days in (9, 3):
            (self.root / "backups" / backup._stamp(now - timedelta(days=days, minutes=5))).mkdir(parents=True)
        (self.root / "backups" / "by-hand").mkdir()
        self.assertTrue(self.storage().endswith("; newest backup 3 days old"))

    def test_ages_read_plainly(self):
        self.assertEqual([sarah_ctl._age(s) for s in (30, 600, 7200, 200000)],
                         ["0 min", "10 min", "2 h", "2 days"])


if __name__ == "__main__":
    unittest.main()
