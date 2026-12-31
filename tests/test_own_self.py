"""Reasons and sources for interests, waiting preferences, a mood the owner corrects (#139)."""
import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.forget_quotes import erase_quotes
from modules.memory.identity_tools import add_dislike, add_interest
from modules.memory.provenance import caller_words
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.identity_state import opinions as rules
from modules.soul.identity_state.identity_state import _clear_identity_state_cache, get_identity_state

REPO = Path(__file__).parents[1]


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)

    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def processes(self, *scripts):
        env = dict(os.environ, PYTHONPATH=str(REPO))
        running = [subprocess.Popen([sys.executable, "-B", "-c", code], cwd=REPO, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) for code in scripts]
        for process in running:
            out, err = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, err.decode())


class Reasons(Case):
    def known(self, value, field="interests"):
        return rules.provenance_of(get_identity_state("sarah").to_dict(), field, value)

    def test_why_and_a_checked_source_are_kept_and_shown(self):
        fact = get_semantic_store("sarah").add_fact("sky", "has many stars")
        add_interest("astronomy", why="the night was clear", rests_on=f"fact:{fact}")
        add_dislike("loud fans", why="they drown speech", rests_on="a book")
        self.assertEqual((self.known("astronomy")["basis"], self.known("astronomy")["who"]),
                         (f"fact:{fact}", "hers"))
        self.assertEqual(self.known("loud fans", "dislikes")["basis"], "unknown")
        _, out = self.ctl("identity")
        self.assertIn("why: the night was clear", out)
        self.assertIn(f"[hers, source: fact:{fact}]", out)

    def test_what_the_caller_said_rests_on_this_talk(self):
        token = caller_words.set(("I love sourdough",))
        self.addCleanup(caller_words.reset, token)
        add_interest("sourdough")
        self.assertEqual(self.known("sourdough")["basis"], "conversation")

    def test_an_old_entry_reads_unknown(self):
        get_identity_state("sarah").add_interest("tea")
        self.assertEqual(self.known("tea"), {"at": None, "who": "unknown", "why": "unknown", "basis": "unknown"})
        self.assertIn("[unknown, source: unknown]", self.ctl("identity")[1])

    def test_forgetting_reaches_the_reason(self):
        add_interest("boats", why="the harbour in Tromso")
        erase_quotes("sarah", ["the harbour in Tromso"])
        self.assertEqual(self.known("boats")["why"], "unknown")

    def test_two_processes_keep_both_reasons(self):
        code = "from modules.memory.identity_tools import add_interest\nadd_interest('maps', why='{}')"
        self.processes(code.format("first reason"), code.format("second reason"))
        why = self.known("maps")["why"]
        self.assertIn("first reason", why)
        self.assertIn("second reason", why)


if __name__ == "__main__":
    unittest.main()
