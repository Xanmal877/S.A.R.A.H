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
from modules.memory import conversation
from modules.memory.change_history import ChangeHistory
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.persistent_memory import PersistentMemory
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.panel import views
from modules.panel.actions import ACTIONS
from modules.soul.action_proposals import _clear_action_proposal_store_cache, get_action_proposal_store
from modules.soul.goals import step_edits
from modules.soul.goals.goals import _clear_goal_store_cache, get_goal_store
from modules.soul.identity_state.identity_state import active_character_id, active_person_id, get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.soul.reflection_log.reflection_log import (
    ENTRY_AUTONOMOUS, _clear_reflection_log_store_cache, get_reflection_log_store)
from modules.system import notifications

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


class Panel(Case):
    def setUp(self):
        super().setUp()
        self.number = get_semantic_store("sarah").add_fact(
            "birds", CANARY, person_id=ME, source_kind="user_stated")
        self.fact = get_semantic_store("sarah").get_fact(self.number)
        saved = patch("modules.memory.remember.saved_unasked", return_value=True)
        saved.start()
        self.addCleanup(saved.stop)

    def press(self, do, **args):
        return ACTIONS[do](sarah_ctl, "sarah", {"id": str(self.number), **args})

    def test_the_second_button_appears_only_when_his_work_quotes_it(self):
        self.assertEqual([a["do"] for a in views._saved_actions("sarah", self.fact)], ["memory.forget"])
        self.goals.create_goal(f"Check that {CANARY}", status="active", person_id=ME)
        everywhere = views._saved_actions("sarah", self.fact)[1]
        self.assertEqual(everywhere["do"], "memory.forget_everywhere")
        self.assertIn("1 goal(s) and 0 inbox item(s)", everywhere["confirm"])

    def test_yes_covers_only_what_was_shown(self):
        self.goals.create_goal(f"Check that {CANARY}", status="active", person_id=ME)
        seen = views._saved_actions("sarah", self.fact)[1]["args"]["seen"]
        inbox.add("sarah", ME, f"Tell Bo {CANARY}", source="operator")
        ok, said = self.press("memory.forget_everywhere", seen=seen)
        self.assertFalse(ok, said)
        self.assertTrue(self.holding())
        seen = views._saved_actions("sarah", self.fact)[1]["args"]["seen"]
        ok, said = self.press("memory.forget_everywhere", seen=seen)
        self.assertTrue(ok, said)
        self.assertNotIn(CANARY, said)
        self.assertEqual(self.holding(), [])

    def test_the_plain_button_lists_what_is_left(self):
        goal = self.goals.create_goal(f"Check that {CANARY}", status="active", person_id=ME)
        ok, said = self.press("memory.forget")
        self.assertTrue(ok, said)
        self.assertIn(f"goals erase {goal}", said)
        self.assertEqual(self.goals.get_goal(goal)["title"], f"Check that {CANARY}")


class Canary(Case):
    """The words in every store that takes text: what stays behind is exactly what was named."""

    def records(self):
        said = f"Note that {CANARY}."
        get_reflection_log_store("sarah").append(kind=ENTRY_AUTONOMOUS, content=said)
        conversation.record_turn("sarah", ME, said, said)
        conversation.save_checkpoint("sarah", ME, said, [], "answer it")
        get_action_proposal_store("sarah").propose("add_semantic_fact", {"topic": "t", "value": said})
        notifications._hold("note", said)
        identity = get_identity_state("sarah")
        identity.add_relationship_note(said)
        identity.add_interest(said)
        identity.add_dislike(said)
        identity.add_goal(said)
        get_person_profile_store("sarah").add_relationship_note(ME, said)
        PersistentMemory(character_id="sarah").store("note", said)
        ChangeHistory(character_id="sarah").record(said, said, said)

    def his_work(self):
        get_episodic_store("sarah").record("task", f"Said {CANARY}", source="cli")
        get_semantic_store("sarah").add_fact("other", f"Also {CANARY}")
        inbox.add("sarah", ME, f"Tell Bo. {CANARY}", source="operator", project=CANARY,
                  next_step=CANARY)
        goal = self.goals.create_goal(f"Fix the shed. {CANARY}", status="active", person_id=ME,
                                      rationale=CANARY, next_action=CANARY, blocker=CANARY)
        step_edits.apply("sarah", "add", goal, text=CANARY)
        self.goals.create_goal(f"Ponder whether {CANARY}", status="active", origin="self")
        for name in ("backups/20260101T000000Z/a.json", "state.before-import-20260101T000000000000Z/a.json"):
            path = self.root / name
            path.parent.mkdir(parents=True)
            path.write_text(CANARY)

    def test_what_still_holds_the_words_is_named(self):
        self.records()
        self.his_work()
        out = self.forget("--everywhere", "--yes")
        stores = {"semantic_memory.sqlite": "forget-fact ", "episodes.sqlite": "forget-episode "}
        for held in self.holding():
            path = Path(held)
            folder = {"backups": 1, "state.before-import-20260101T000000000000Z": 0}.get(path.parts[0])
            name = stores.get(path.name, path.name) if folder is None else path.parts[folder]
            self.assertIn(name, out, held)
        self.assertEqual([p for p in self.holding() if p.startswith("state/") and ".sqlite" not in p], [])
        self.assertNotIn(CANARY, (self.root / "audit.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
