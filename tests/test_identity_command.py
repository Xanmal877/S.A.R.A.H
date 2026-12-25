"""SOUL-09: the operator can read Sarah's identity in full (`sarah_ctl.py
identity`): interests, dislikes, every opinion with when and why, and her
notes. Read-only: nothing is created or changed."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.soul.identity_state.identity_state import IdentityState, _clear_identity_state_cache


class IdentityCommand(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        _clear_identity_state_cache()
        self.addCleanup(_clear_identity_state_cache)

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue(), err.getvalue()

    def test_a_fresh_install(self):
        code, out, err = self.ctl("identity")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "identity: sarah, revision 0\ninterests: none\ndislikes: none\n")
        self.assertFalse(self.root.exists())

    def test_everything_she_holds_is_shown(self):
        state = IdentityState(str(self.root / "state" / "sarah" / "identity_state.json"), "sarah")
        state.add_interest("astronomy")
        state.add_interest("tea")
        state.add_dislike("loud fans")
        state.form_opinion("rust", "worth learning", reasoning="memory safety")
        state.add_relationship_note("Xan works late")
        state.add_goal("Ship phase 1")
        path = Path(state.storage_path)
        before = path.read_bytes()
        code, out, err = self.ctl("identity")
        self.assertEqual(code, 0, err)
        self.assertEqual(path.read_bytes(), before)
        self.assertIn("identity: sarah, revision 6\n", out)
        self.assertIn("interests: astronomy, tea\n", out)
        self.assertIn("dislikes: loud fans\n", out)
        self.assertRegex(out, r"opinion rust: worth learning  \(\d{4}-\d\d-\d\dT[\d:]{8}; why: memory safety\)")
        self.assertRegex(out, r"note: Xan works late  \(\d{4}-")
        self.assertIn("legacy goals: 1 active, 0 other", out)

    def test_an_unreadable_identity_is_reported(self):
        path = self.root / "state" / "sarah" / "identity_state.json"
        path.parent.mkdir(parents=True)
        path.write_text("[]")
        code, _, err = self.ctl("identity")
        self.assertEqual(code, 1)
        self.assertIn("Could not read the identity: Identity state must be a JSON object", err)


if __name__ == "__main__":
    unittest.main()
