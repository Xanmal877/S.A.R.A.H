"""Defects found by the independent review of the sprint (#121)."""
import os
import shutil
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from modules.system import notifications

FORGOTTEN_TEXT = "the spare key is under the blue pot"


class Case(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.sent = []
        for patcher in (
                patch.dict(os.environ, {"SARAH_STATE_DIR": self.root, "HOME": self.root}),
                patch.object(notifications, "_deliver", self.desktop),
                patch.object(notifications.shutil, "which", return_value="/usr/bin/notify-send")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def desktop(self, title, message, urgency):
        self.sent.append((title, message))
        return notifications.SENT


class ForgettingReachesNewStores(Case):
    def test_goal_checkpoint_loses_a_forgotten_quote(self):
        from modules.memory.forget_quotes import erase_quotes
        from modules.soul.goals import get_goal_store
        store = get_goal_store("sarah")
        live, ended = store.create_goal("first"), store.create_goal("second")
        for goal in (live, ended):
            store.set_fields(goal, checkpoint={"rounds": 1, "tools": [], "local": True,
                                               "inference": f"I noted that {FORGOTTEN_TEXT}."})
        store.abandon_goal(ended, "done with it")
        erase_quotes("sarah", [FORGOTTEN_TEXT])
        for goal in (live, ended):
            self.assertNotIn("blue pot", store.get_goal(goal)["checkpoint"]["inference"])

    def test_held_notice_that_quotes_a_forgotten_text_is_not_delivered(self):
        from modules import quiet_hours
        from modules.memory.forget_quotes import erase_quotes
        quiet_hours.focus_on(1)
        notifications.send_notification("Note", f"remember: {FORGOTTEN_TEXT}")
        notifications.send_notification("Other", "the build finished")
        erase_quotes("sarah", [FORGOTTEN_TEXT])
        quiet_hours.focus_off()
        self.assertTrue(notifications.deliver_held())
        self.assertNotIn("blue pot", self.sent[0][1])
        self.assertIn("the build finished", self.sent[0][1])


class NoSecretInNotices(Case):
    def test_briefing_redacts_a_waiting_proposal(self):
        from modules import briefing
        from modules.soul.action_proposals import get_action_proposal_store
        secret = "abcdefghij1234567890abcdefghij"
        get_action_proposal_store("sarah").propose(
            "run_command", {"command": f"deploy --token={secret}"}, rationale="r")
        text = briefing.notice("sarah", datetime.now()) + "\n".join(briefing.build("sarah", datetime.now()))
        self.assertIn("proposal waiting", text)
        self.assertNotIn(secret, text)


class NewerStoresAreRefused(Case):
    def test_newer_briefing_and_projects_files_stop_an_older_daemon(self):
        from modules import upgrade
        from modules.memory.json_file_store import state_dir
        os.makedirs(state_dir("sarah"), exist_ok=True)
        for name in ("briefing.json", "projects.json"):
            path = os.path.join(state_dir("sarah"), name)
            with open(path, "w") as stream:
                stream.write('{"version": 2}')
            with self.assertRaises(upgrade.Refused, msg=name):
                upgrade.refuse_newer()
            os.remove(path)


class ForgettingSurvivesADamagedGoalFile(Case):
    def test_the_other_copies_are_still_erased(self):
        from modules.memory.forget_quotes import erase_quotes
        from modules.memory.json_file_store import state_dir
        from modules.soul.reflection_log.reflection_log import get_reflection_log_store
        journal = get_reflection_log_store("sarah")
        journal.append(kind="autonomous", content=f"I noted that {FORGOTTEN_TEXT}.")
        with open(os.path.join(state_dir("sarah"), "goals.json"), "w") as stream:
            stream.write("{damaged")
        with self.assertRaises(ValueError):
            erase_quotes("sarah", [FORGOTTEN_TEXT])
        self.assertNotIn("blue pot", str(journal.list()))


class UpgradeBackupsStayBounded(Case):
    def test_only_the_newest_stay_and_nothing_else_is_touched(self):
        from pathlib import Path
        from modules import upgrade
        base = Path(self.root, "backups")
        old = [base / f"2026010{day}T000000Z{upgrade.SUFFIX}" for day in range(1, 8)]
        others = [base / "20250101T000000Z", base / f"mine{upgrade.SUFFIX}"]
        for path in old + others:
            path.mkdir(parents=True)
        Path(self.root, "hive_config.json").write_text("{}")
        made = upgrade.prepare()
        self.assertEqual(sorted(base.glob(f"2*{upgrade.SUFFIX}")), [*old[-(upgrade.KEEP - 1):], made])
        self.assertTrue(all(path.is_dir() for path in others))

    def test_a_failed_backup_drops_none(self):
        from pathlib import Path
        from modules import backup, upgrade
        old = [Path(self.root, "backups", f"2026010{day}T000000Z{upgrade.SUFFIX}") for day in range(1, 8)]
        for path in old:
            path.mkdir(parents=True)
        Path(self.root, "hive_config.json").write_text("{}")
        with patch.object(backup, "create_backup", side_effect=OSError("disk full")), \
                self.assertRaises(upgrade.Refused):
            upgrade.prepare()
        self.assertTrue(all(path.is_dir() for path in old))


class ToldInTheTalk(Case):
    def test_what_was_said_is_offered_as_known_before_it_is_saved(self):
        from modules.context import assemble_character_context, character_scope
        from modules.memory.conversation import record_turn
        with character_scope("sarah", "local:operator"):
            record_turn("sarah", "local:operator", "My sister moved to Varnholm.", "Noted.", local=False)
            text = assemble_character_context(None, local_model=False, request="Where does she live now?")
        self.assertIn("Varnholm", text)
        self.assertIn("you already know, saved or not", text)


class DroppingAGoal(Case):
    ARGS = {"service": "nginx"}

    def approved(self):
        from modules.soul.action_proposals import get_action_proposal_store
        from modules.soul.goals import get_goal_store
        store = get_action_proposal_store("sarah")
        goal = get_goal_store("sarah").create_goal("Restart the web service", status="active")
        mine, other = (store.propose("restart_service", self.ARGS, rationale="r", goal_id=g) for g in (goal, None))
        store.approve(mine)
        return store, goal, mine, other

    def test_its_waiting_actions_are_rejected_and_no_others(self):
        from modules.soul.goals import controls
        store, goal, mine, other = self.approved()
        controls.apply("sarah", "pause", goal)
        self.assertIn("1 waiting action(s)", controls.apply("sarah", "drop", goal, "no"))
        self.assertEqual((store.get(mine)["status"], store.get(other)["status"]), ("rejected", "proposed"))
        self.assertIn("error", store.validate_and_consume(mine, "restart_service", self.ARGS))

    def test_an_approval_is_void_when_the_goal_ended_another_way(self):
        from modules.soul.goals import get_goal_store
        store, goal, mine, _ = self.approved()
        get_goal_store("sarah").abandon_goal(goal, "given up")
        self.assertIn("was dropped", store.validate_and_consume(mine, "restart_service", self.ARGS)["error"])
        self.assertEqual(store.get(mine)["status"], "approved")


class ForgettingReachesTheTalk(Case):
    """Live on December 30: she still said "Varnholm" after the fact was forgotten."""
    SAID = "My sister Ondine just moved to Varnholm."
    TOLD = (("My sister Ondine just moved to Varnholm.", "Got it. I've noted that Ondine moved to Varnholm."),
            ("Where does my sister live now?", "Your sister Ondine just moved to Varnholm."),
            ("Is it cold there?", "Varnholm is by the sea, so it is mild."))
    OTHER = ("What is my sister giving me?", "You did not tell me.")

    def test_a_reply_that_retells_it_goes_too(self):
        from modules.memory.conversation import recent_turns, record_turn
        from modules.memory.forget_quotes import erase_quotes
        for user, reply in (*self.TOLD, self.OTHER):
            record_turn("sarah", "local:operator", user, reply, local=False)
        self.assertEqual(erase_quotes("sarah", [self.SAID])["conversation"], len(self.TOLD))
        self.assertEqual([turn["user"] for turn in recent_turns("sarah", "local:operator")], [self.OTHER[0]])

    def test_saved_notes_and_the_change_history_go_too(self):
        from modules.memory.change_history import ChangeHistory
        from modules.memory.forget_quotes import erase_quotes
        from modules.memory.persistent_memory import PersistentMemory
        notes, changes = PersistentMemory(), ChangeHistory()
        for key, value in (("sister", self.SAID), ("tea", "green"), (self.SAID, "yes"), ("box", {"in": [self.SAID]})):
            notes.store(key, value)
        changes.record(f"note: {self.SAID}", "stored", "ok")
        changes.record("update", "installed", "ok")
        erase_quotes("sarah", [self.SAID])
        self.assertEqual([notes.retrieve(key) for key in ("sister", "tea", self.SAID, "box")], [None, "green", None, None])
        self.assertEqual([row["request"] for row in changes.get_recent()], ["update"])

    def test_a_fact_without_a_name_takes_only_what_retells_it(self):
        from modules.memory.conversation import recent_turns, record_turn
        from modules.memory.forget_quotes import erase_quotes
        for user in ("I am allergic to walnuts and penicillin.", "Walnuts and penicillin make me ill, allergic, yes.",
                     "Are walnuts expensive?"):
            record_turn("sarah", "local:operator", user, "Ok.", local=False)
        erase_quotes("sarah", ["I am allergic to walnuts and penicillin."])
        self.assertEqual([turn["user"] for turn in recent_turns("sarah", "local:operator")], ["Are walnuts expensive?"])


if __name__ == "__main__":
    unittest.main()
