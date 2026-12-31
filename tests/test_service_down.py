"""#159: systemctl exits 3 for a stopped or failed unit. That is the answer, not an error."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from modules.soul.goals import answers
from modules.system.packages import pkg_manager, search_packages
from modules.system.services import service_status

FAILED = """× lantern.service - Lantern
     Loaded: loaded (/etc/systemd/system/lantern.service; enabled)
     Active: failed (Result: exit-code) since Thu 2026-12-31 13:33:55 MST; 3min ago"""


class Down(unittest.TestCase):
    def systemctl(self, code, out="", err=""):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "out").write_text(out)
        (folder / "err").write_text(err)
        fake = folder / "systemctl"
        fake.write_text(f"#!/bin/sh\n/bin/cat {folder}/out; /bin/cat {folder}/err >&2; exit {code}\n")
        fake.chmod(0o755)
        self.enterContext(patch.dict(os.environ, PATH=str(folder)))

    def test_a_failed_or_stopped_service_is_told_and_answers_her_question(self):
        stopped = FAILED.replace("failed (Result: exit-code)", "inactive (dead)")
        for out, answer in ((FAILED, "failed"), (stopped, "stopped")):
            with self.subTest(answer=answer):
                self.systemctl(3, out)
                said = service_status("lantern")
                self.assertIn("lantern.service - Lantern", said)
                self.assertEqual(answers.service(said, [], {})[0], answer)

    def test_a_unit_that_is_not_there_stays_an_error(self):
        self.systemctl(4, err="Unit nothere.service could not be found.")
        said = service_status("nothere")
        self.assertTrue(said.startswith("Error (code 4)"), said)
        self.assertIsNone(answers.service(said, [], {}))

    def test_a_search_without_a_hit_is_not_an_error(self):
        with patch.object(pkg_manager, "mgr", "/bin/false"):
            self.assertEqual(search_packages("nothing-like-it"), "No package matches.")


if __name__ == "__main__":
    unittest.main()
