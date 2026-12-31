"""Forgetting says what still holds the words and can finish the job (#149)."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.inbox import store as inbox
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.action_proposals import _clear_action_proposal_store_cache
from modules.soul.goals.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.soul.reflection_log.reflection_log import _clear_reflection_log_store_cache

CANARY = "the plover nests behind the shed"
ME = "local:operator"


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_semantic_store_cache, _clear_episodic_store_cache, _clear_goal_store_cache,
                      _clear_action_proposal_store_cache, _clear_reflection_log_store_cache):
            clear()
            self.addCleanup(clear)
        for var, value in ((active_character_id, "sarah"), (active_person_id, None)):
            self.addCleanup(var.reset, var.set(value))
        self.goals = get_goal_store("sarah")

    def ctl(self, *argv, typed=None):
        out, err = io.StringIO(), io.StringIO()
        answer = patch("builtins.input", side_effect=EOFError) if typed is None else patch(
            "builtins.input", return_value=typed)
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), answer, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()

    def fact(self):
        return str(get_semantic_store("sarah").add_fact("birds", CANARY))

    def forget(self, *flags, typed=None):
        code, out = self.ctl("forget-fact", self.fact(), "--reason", "private", *flags, typed=typed)
        self.assertEqual(code, 0, out)
        self.assertNotIn(CANARY, out)
        return out

    def holding(self):
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*")
                      if path.is_file() and CANARY.encode() in path.read_bytes().lower())


class Listing(Case):
    def test_his_work_is_listed_with_a_command_and_left_as_it_is(self):
        goal = self.goals.create_goal(f"Check that {CANARY}", status="active", person_id=ME)
        item = inbox.add("sarah", ME, f"Tell Bo {CANARY}", source="operator")[0]
        later = get_episodic_store("sarah").record("task", f"Said {CANARY}", source="cli")
        out = self.forget()
        for command in (f"goals erase {goal}", f"inbox erase {item['id']}", f"forget-episode {later}"):
            self.assertIn(command, out)
        self.assertEqual(out.count("paraphrase"), 1)
        self.assertEqual(self.goals.get_goal(goal)["title"], f"Check that {CANARY}")
        self.assertEqual(inbox.get("sarah", ME, item["id"])["text"], f"Tell Bo {CANARY}")

    def test_her_own_goal_is_closed_and_erased(self):
        goal = self.goals.create_goal(f"Look whether {CANARY}", status="active", origin="self",
                                      rationale=f"I heard it. {CANARY.upper()}. Odd.")
        out = self.forget()
        saved = self.goals.get_goal(goal)
        self.assertEqual((saved["status"], saved["title"], saved["rationale"]),
                         ("abandoned", "[forgotten]", "I heard it. [forgotten] Odd."))
        self.assertEqual(self.holding(), [])
        self.assertIn("Nothing else here holds the words.", out)

    def test_backups_and_earlier_folders_are_named(self):
        for name in ("backups/20260101T000000Z/a.json", "backups/20260101T000000000000Z-before-import/a.json",
                     "state.before-import-20260101T000000000000Z/sarah/a.json"):
            path = self.root / name
            path.parent.mkdir(parents=True)
            path.write_text(CANARY.upper())
        out = self.forget()
        self.assertIn("prune-backups --keep", out)
        self.assertIn("rm -r --", out)
        self.assertIn("snapshot kept --remove state.before-import-20260101T000000000000Z", out)

    def test_the_named_commands_erase_without_the_words(self):
        goal = self.goals.create_goal(f"Check that {CANARY}", status="active", person_id=ME)
        item = inbox.add("sarah", ME, f"Tell Bo {CANARY}", source="operator")[0]
        inbox.change("sarah", ME, item["id"], {"text": f"{CANARY} again"}, by="operator")
        self.forget()
        for argv in (("goals", "erase", goal), ("inbox", "erase", str(item["id"]))):
            code, out = self.ctl(*argv)
            self.assertEqual(code, 0, out)
        self.assertEqual(self.holding(), [])
        self.assertEqual(self.goals.get_goal(goal)["status"], "abandoned")


class Everywhere(Case):
    def test_only_the_quoting_sentence_is_replaced(self):
        goal = self.goals.create_goal(f"Tidy up. Then see if {CANARY}! Then rest.", status="active",
                                      person_id=ME, rationale=CANARY.upper())
        item = inbox.add("sarah", ME, f"Ring Bo.  Say {CANARY}.", source="operator")[0]
        out = self.forget("--everywhere", "--yes")
        saved = self.goals.get_goal(goal)
        self.assertEqual((saved["status"], saved["title"], saved["rationale"]),
                         ("active", "Tidy up. [forgotten] Then rest.", "[forgotten]"))
        self.assertEqual(inbox.get("sarah", ME, item["id"])["text"], "Ring Bo. [forgotten]")
        self.assertIn("Rewrote 1 goal(s) and 1 inbox item(s)", out)
        self.assertEqual(self.holding(), [])

    def test_a_goal_that_was_only_that_is_dropped(self):
        goal = self.goals.create_goal(f"{CANARY}.", status="active", person_id=ME)
        self.forget("--everywhere", typed="y")
        self.assertEqual(self.goals.get_goal(goal)["status"], "abandoned")
        self.assertEqual(self.holding(), [])

    def test_it_asks_first_and_no_leaves_his_work(self):
        goal = self.goals.create_goal(f"Check that {CANARY}", status="active", person_id=ME)
        for typed in (None, "", "no"):
            out = self.forget("--everywhere", typed=typed)
            self.assertIn("left as they are", out)
            self.assertIn(f"goals erase {goal}", out)
        self.assertEqual(self.goals.get_goal(goal)["title"], f"Check that {CANARY}")

    def test_another_persons_work_is_neither_shown_nor_rewritten(self):
        goal = self.goals.create_goal(f"Check that {CANARY}", status="active", person_id="discord:7")
        item = inbox.add("sarah", "discord:7", f"Tell Bo {CANARY}", source="chat")[0]
        out = self.forget("--everywhere", "--yes")
        self.assertNotIn(goal, out)
        self.assertNotIn("Rewrote", out)
        self.assertIn("goals.json: no command removes it", out)
        self.assertEqual(inbox.get("sarah", "discord:7", item["id"])["text"], f"Tell Bo {CANARY}")


class Kept(Case):
    NAME = "state.before-import-20260101T000000000000Z"

    def test_folders_are_listed_and_only_a_named_one_is_removed(self):
        folder = self.root / self.NAME / "sarah"
        folder.mkdir(parents=True)
        (folder / "a.json").write_text("x" * 2048)
        other = self.root / "state"
        other.mkdir(exist_ok=True)
        code, out = self.ctl("snapshot", "kept")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, rf"{self.NAME}  \d+ day\(s\) old  2 KiB")
        for bad in ("state", "../x", self.NAME + "/sarah", "state.before-import-nope", ""):
            self.assertEqual(self.ctl("snapshot", "kept", "--remove", bad)[0], 1, bad)
        self.assertTrue(folder.exists() and other.exists())
        code, out = self.ctl("snapshot", "kept", "--remove", self.NAME)
        self.assertEqual(code, 0, out)
        self.assertFalse((self.root / self.NAME).exists())
        self.assertIn("No folder", self.ctl("snapshot", "kept")[1])


if __name__ == "__main__":
    unittest.main()
