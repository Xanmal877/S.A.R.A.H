"""What she was told to forget stays forgotten after an old backup or snapshot comes back (#194)."""
import contextlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from modules import backup
from modules.context import assemble_character_context
from modules.inbox import store as inbox_store
from modules.memory.conversation import recent_turns, record_turn
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.mind import keep
from modules.snapshot import actions, install
from modules.soul import personality_growth
from modules.soul.goals.commitment import edit_state
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state import get_identity_state
from modules.soul.identity_state.identity_state import active_character_id, active_person_id
from modules.soul.person_profiles import get_person_profile_store
from modules.soul.reflection_log.reflection_log import get_reflection_log_store
import sarah_ctl

REPO = Path(__file__).resolve().parents[1]
OWNER = "local:operator"
WORD = "Zorblax"
SAID = f"My cat is called {WORD}."


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / ".sarah"
        env = patch.dict(os.environ, SARAH_STATE_DIR=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.fresh()
        for var, value in ((active_character_id, "sarah"), (active_person_id, None)):
            self.addCleanup(var.reset, var.set(value))

    def fresh(self):
        for clear in (_clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)

    def ctl(self, *argv):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            try:
                code = sarah_ctl.main()
            except SystemExit as e:
                code = e.code
        self.assertFalse(code, out.getvalue())
        return out.getvalue()

    def facts(self):
        return get_semantic_store("sarah").retrieve(person_id=OWNER, active_only=False, limit=50, max_limit=50)

    def episodes(self):
        return get_episodic_store("sarah").retrieve(person_id=OWNER, limit=50, max_limit=50)

    def restore(self, made):
        said = []
        self.fresh()
        backup.restore_backup(made, say=said.append)
        self.fresh()
        return " ".join(said)

    def backup(self, name="old"):
        return backup.create_backup(self.home / name)

    def assert_gone(self, word=WORD):
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(word.lower().encode(), path.read_bytes().lower(), str(path.relative_to(self.root)))
        with contextlib.redirect_stdout(io.StringIO()):
            sheet = assemble_character_context(local_model=True, request=f"what is my cat called {word}")
        for seen in (str(sheet), str(keep.remembers("sarah", "my cat called", "what is my cat called")),
                     str(recent_turns("sarah", OWNER, local_model=True))):
            self.assertNotIn(word.lower(), seen.lower())


class SaidAndForgotten(Case):
    """One talk reaches every kind of record; forgetting, then the old backup."""

    def say(self):
        kept = keep.after({"text": SAID, "character": "sarah", "person": OWNER})
        self.assertIn("fact", [row.what for row in kept])
        record_turn("sarah", OWNER, SAID, f"{WORD}. Of course it is.")
        get_reflection_log_store("sarah").append(kind="autonomous", content=f"He told me: {SAID}")
        with edit_state("sarah") as state:
            state["to_tell"] = [["cats", f"Found it: {SAID}", False]]
        get_episodic_store("sarah").record("conversation", SAID, source="operator", person_id=OWNER)

    def forget(self):
        fact = next(row for row in self.facts() if WORD in row["value"])
        self.ctl("forget-fact", str(fact["fact_id"]), "--reason", "asked")
        for row in self.episodes():
            if WORD in row["content"]:
                self.ctl("forget-episode", str(row["id"]), "--reason", "asked")

    def test_the_old_backup_does_not_bring_it_back(self):
        self.say()
        made = self.backup()
        self.forget()
        self.assert_gone()
        told = self.restore(made)
        self.assertIn("forgetting(s)", told)
        self.assert_gone()

    def test_the_same_through_a_snapshot(self):
        self.say()
        file = self.home / "old.tar"
        actions.export(file, personality_growth)
        self.forget()
        self.fresh()
        done = install.install(file, personality_growth, replace=True)
        self.fresh()
        self.assertGreater(done["forgotten"], 0)
        shutil.rmtree(self.root / "backups")  # of the state before the import: post-forget anyway
        self.assert_gone()

    def test_a_snapshot_carries_the_record_to_another_computer(self):
        self.say()
        old = self.backup()
        self.forget()
        file = self.home / "after.tar"
        actions.export(file, personality_growth, ["memories"])
        with patch.dict(os.environ, SARAH_STATE_DIR=str(self.home / "other")):
            self.root = self.home / "other"
            self.restore(old)
            install.install(file, personality_growth, replace=True)
            self.fresh()
            self.assertEqual([row for row in self.facts() if WORD in row["value"]], [])

    def test_the_record_holds_no_words(self):
        self.say()
        self.forget()
        data = (self.root / "state/sarah/forgotten.json").read_text().lower()
        self.assertNotIn(WORD.lower(), data)
        self.assertNotIn("cat", data.replace("category", ""))

    def test_told_again_is_new_and_kept(self):
        self.say()
        self.forget()
        keep.after({"text": SAID, "character": "sarah", "person": OWNER})
        again = self.backup("again")
        self.assertEqual(self.restore(again), "")
        self.assertIn(SAID.rstrip("."), " ".join(row["value"] for row in self.facts()))

    def test_a_backup_without_a_record_still_restores(self):
        self.say()
        made = self.backup()
        self.assertEqual(self.restore(made), "")
        self.assertTrue([row for row in self.facts() if WORD in row["value"]])

    def test_what_cannot_be_applied_stops_before_the_swap(self):
        self.say()
        made = self.backup()
        self.forget()
        path = self.root / "state/sarah/forgotten.json"
        path.write_text(path.read_text().replace('"kind": "fact"', '"kind": "unheard-of"'))
        before = {p: p.read_bytes() for p in (self.root / "state").rglob("*") if p.is_file()}
        with self.assertRaisesRegex(ValueError, "could not be applied"):
            backup.restore_backup(made)
        self.assertEqual({p: p.read_bytes() for p in (self.root / "state").rglob("*") if p.is_file()}, before)
        self.assertEqual(list(self.root.glob("state.restoring-*")), [])

    def test_a_kill_at_each_step_leaves_the_old_state_or_the_new_one(self):
        self.say()
        made = self.backup()
        self.forget()
        script = ("import os, signal, sys\n"
                  "from modules import backup\n"
                  "owner = {'os': backup.os, 'backup': backup, 'replay': backup.forget_replay}[sys.argv[2]]\n"
                  "real = getattr(owner, sys.argv[3])\n"
                  "def killed(*args):\n"
                  "    sys.argv[4] == 'after' and real(*args)\n"
                  "    os.kill(os.getpid(), signal.SIGKILL)\n"
                  "setattr(owner, sys.argv[3], killed)\n"
                  "backup.restore_backup(sys.argv[1])\n")
        for step in (("backup", "_stage", "after"), ("replay", "apply", "before"), ("replay", "apply", "after"),
                     ("backup", "exchange", "before"), ("backup", "exchange", "after"), ("os", "rename", "after")):
            with self.subTest(step):
                time.sleep(1.1)  # a restore is named by its second
                done = subprocess.run([sys.executable, "-B", "-c", script, str(made), *step], cwd=REPO,
                                      capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, -9, done.stderr)
                self.fresh()
                self.assertEqual([row for row in self.facts() if WORD in row["value"]], [])
                for path in (self.root / "state").rglob("*"):
                    if path.is_file():
                        self.assertNotIn(WORD.encode(), path.read_bytes(), path.name)
        time.sleep(1.1)
        self.restore(made)
        self.assert_gone()


class OtherKinds(Case):
    def roundtrip(self, forget):
        made = self.backup()
        forget()
        told = self.restore(made)
        self.assertIn("forgetting(s)", told)

    def test_goal_text(self):
        goal = get_goal_store("sarah").create_goal(f"Buy food for {WORD}", source="user", person_id=OWNER)
        self.roundtrip(lambda: self.ctl("goals", "erase", goal))
        self.assert_gone()

    def test_inbox_item(self):
        item, _ = inbox_store.add("sarah", OWNER, f"Buy food for {WORD}", source="operator")
        self.roundtrip(lambda: self.ctl("inbox", "erase", str(item["id"])))
        self.assert_gone()

    def test_everywhere_rewrites_his_goals_again(self):
        get_goal_store("sarah").create_goal(f"{SAID} Buy it food.", source="user", person_id=OWNER)
        number = get_semantic_store("sarah").add_fact("pet", SAID, person_id=OWNER)
        self.roundtrip(lambda: self.ctl("forget-fact", str(number), "--reason", "x", "--everywhere", "--yes"))
        self.assert_gone()

    def test_her_open_question(self):
        store = get_semantic_store("sarah")
        value = f"he keeps talking about {WORD}"
        number = store.wonder(f"about him: {WORD}", value, person_id=OWNER, source_note="her own rule",
                              metadata={"words": [WORD.lower()]}, created_at="2026-12-30T10:00:00")
        made = self.backup()
        self.ctl("forget-fact", str(number), "--reason", "x")
        self.restore(made)
        self.assertNotIn(value, [row["value"] for row in self.facts()])

    def test_opinion(self):
        state = get_identity_state("sarah")
        state.add_interest(f"{WORD} the cat", dated=True)
        self.roundtrip(lambda: self.ctl("identity", "remove", f"{WORD} the cat", "--field", "interest",
                                        "--reason", "x"))
        self.assertNotIn(f"{WORD} the cat", get_identity_state("sarah").to_dict()["interests"])

    def test_conversation(self):
        record_turn("sarah", OWNER, SAID, "Noted.")
        self.roundtrip(lambda: self.ctl("forget-conversation"))
        self.assert_gone()

    def test_expired_memories(self):
        get_episodic_store("sarah").record("conversation", SAID, source="operator", person_id=OWNER,
                                           recorded_at="2020-01-01T00:00:00")
        self.roundtrip(lambda: self.ctl("expire", "--older-than", "30", "--yes"))
        self.assert_gone()

    def test_a_person_with_her_moments_and_questions(self):
        people = get_person_profile_store("sarah")
        people.upsert_profile("discord:7", display_name=WORD, source="operator")
        get_episodic_store("sarah").record("conversation", f'He said: "{WORD} borrowed my drill."',
                                           source="his words", person_id=OWNER)
        get_semantic_store("sarah").wonder(f"about him: {WORD}", f"he keeps talking about {WORD}",
                                           person_id=OWNER, source_note="her own rule",
                                           metadata={}, created_at="2026-12-30T10:00:00")
        made = self.backup()
        self.assertIn("2 moment(s)", self.ctl("profiles", "--person", "discord:7", "--forget"))
        self.assert_gone()
        self.restore(made)
        self.assert_gone()
        self.assertIsNone(get_person_profile_store("sarah").get_profile("discord:7"))


class OneTruth(Case):
    def two_sides(self):
        store = get_semantic_store("sarah")
        store.add_fact("dentist", "The dentist is on Monday.", person_id=OWNER, source_kind="user_stated")
        store.assert_fact("dentist", "The dentist is on Tuesday.", person_id=OWNER, source_kind="inferred",
                          keep_stated=True)
        self.assertEqual(len(store.contradictions()), 1)

    def test_a_contradiction_is_one_row_with_both_and_his_word_first(self):
        self.two_sides()
        found = keep.remembers("sarah", "dentist")
        self.assertEqual(len(found), 1, found)
        self.assertLess(found[0].index("Monday"), found[0].index("Tuesday"))
        self.assertIn("he said so", found[0])
        self.assertIn("unconfirmed", found[0])
        self.assertIn(found[0].sides[1].at[:4], found[0].sides[1].at)
        self.assertIn(keep._day(found[0].sides[1].at), found[0])

    def test_she_asks_only_when_a_deed_hangs_on_it(self):
        self.two_sides()
        found = keep.remembers("sarah", "dentist")
        asked = keep.which_to_ask("create_goal", {"title": "remind him of the dentist"}, found)
        self.assertIn("Monday, or", asked)
        self.assertIn("Tuesday", asked)
        self.assertEqual(keep.which_to_ask("create_goal", {"title": "water the plants"}, found), "")
        self.assertEqual(keep.which_to_ask("retrieve_facts", {"about": "dentist"}, found), "")

    def test_the_same_thing_comes_back_once(self):
        store = get_semantic_store("sarah")
        store.add_fact("cat", SAID, person_id=OWNER, source_kind="user_stated")
        get_episodic_store("sarah").record("conversation", f'He said: "{SAID}"', source="his words",
                                           person_id=OWNER, metadata={"words": SAID, "pain": False})
        store.wonder(f"about him: {WORD}", f"he keeps talking about {WORD.lower()}", person_id=OWNER, source_note="x",
                     metadata={"words": [WORD.lower()]}, created_at="2026-12-30T10:00:00")
        found = keep.remembers("sarah", f"my cat {WORD}")
        self.assertEqual(len(found), 1, found)


if __name__ == "__main__":
    unittest.main()
