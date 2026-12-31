"""One note corrected, stated names kept, one boundary under two names, the panel and the snapshot (#145)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from test_panel import PanelCase
from modules import audit_log
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.person_profile_tools import set_person_consent_boundary, upsert_person_profile
from modules.memory.provenance import caller_words
from modules.snapshot import actions, install
from modules.soul.person_profiles import _clear_person_profile_store_cache, get_person_profile_store, waiting

ME = "local:operator"


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        _clear_person_profile_store_cache()
        self.addCleanup(_clear_person_profile_store_cache)
        self.people = get_person_profile_store("sarah")

    def ctl(self, *args):
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            try:
                code = sarah_ctl.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def profile(self, person=ME):
        return self.people.get_profile(person)


class Notes(Case):
    def numbers(self):
        out = self.ctl("profiles")[1]
        return [line.rsplit("[note ", 1)[1].rstrip("]") for line in out.splitlines() if "[note " in line]

    def test_one_note_is_corrected_and_one_removed(self):
        self.people.add_relationship_note(ME, "likes coffee")
        self.people.add_relationship_note(ME, "owns a boat")
        numbers = self.numbers()
        self.assertEqual(len(numbers), 2)
        first, second = numbers
        self.assertEqual(self.ctl("profiles", "note", first, "--text", "likes tea")[0], 0)
        self.assertEqual(self.ctl("profiles", "note", second, "--remove")[0], 0)
        notes = self.profile()["relationship_notes"]
        self.assertEqual([(n["note"], n["source"], n["id"]) for n in notes], [("likes tea", "operator", first)])
        self.assertNotIn("coffee", Path(self.people.storage_path).read_text())

    def test_an_old_note_keeps_its_listed_id_and_gets_it_written(self):
        old = {"note": "old note", "source": "chat", "confidence": 0.5}
        path = Path(self.people.storage_path)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"version": 1, "people": {ME: {
            "person_id": ME, "display_name": "", "relationship_notes": [old, dict(old)],
            "preferences": {}, "consent_boundaries": {}, "provenance": []}}}))
        numbers = self.numbers()
        self.assertEqual((len(set(numbers)), self.numbers()), (2, numbers))
        self.assertNotIn('"id"', path.read_text())
        self.assertEqual(self.ctl("profiles", "note", numbers[1], "--text", "new note")[0], 0)
        self.assertEqual([(n["note"], n["id"]) for n in self.profile()["relationship_notes"]],
                         [("old note", numbers[0]), ("new note", numbers[1])])

    def test_an_unknown_id_or_empty_text_changes_nothing(self):
        self.people.add_relationship_note(ME, "likes coffee")
        numbers = self.numbers()
        self.assertEqual(len(numbers), 1)
        for args in (("nothing", "--remove"), (numbers[0], "--text", " ")):
            self.assertEqual(self.ctl("profiles", "note", *args)[0], 1)
        self.assertEqual(self.profile()["relationship_notes"][0]["note"], "likes coffee")


class Names(Case):
    def say(self, words):
        token = caller_words.set((words,))
        self.addCleanup(caller_words.reset, token)

    def name(self):
        return self.profile("bob")["display_name"]

    def waits(self):
        return self.profile("bob").get("waiting", [])

    def test_a_guess_waits_beside_a_stated_name(self):
        self.say("call me Bobby")
        upsert_person_profile("bob", "Bobby", source_kind="user_stated")
        caller_words.set(())
        self.assertIn("waits for the owner", upsert_person_profile("bob", "Robert"))
        self.assertEqual(self.name(), "Bobby")
        number = self.waits()[0]["id"]
        self.assertIn(f"waiting {number}, display name: Robert", self.ctl("profiles")[1])
        self.assertEqual(self.ctl("profiles", "accept", number)[0], 0)
        self.assertEqual((self.name(), self.waits()), ("Robert", []))
        self.assertIn("earlier display name: Bobby", self.ctl("profiles")[1])
        self.assertIn("waits", upsert_person_profile("bob", "Rob"))
        self.assertEqual(self.ctl("profiles", "decline", self.waits()[0]["id"])[0], 0)
        self.assertEqual((self.name(), self.waits()), ("Robert", []))

    def test_what_the_person_says_replaces_and_a_guessed_name_gives_way(self):
        upsert_person_profile("bob", "Bo")
        upsert_person_profile("bob", "Bobby")
        self.assertEqual(self.name(), "Bobby")
        self.say("I am Robert")
        upsert_person_profile("bob", "Robert", source_kind="user_stated")
        self.assertEqual((self.name(), self.waits()), ("Robert", []))

    def test_an_account_name_does_not_replace_the_name_the_person_gave(self):
        people = get_person_profile_store("sarah")
        for name in ("moth_9000", "moth_9001"):
            people.upsert_profile("discord:7", display_name=name, source=waiting.ACCOUNT)
        self.assertEqual(people.get_profile("discord:7")["display_name"], "moth_9001")
        people.upsert_profile("discord:7", display_name="Mia", source="chat", source_kind="user_stated")
        people.upsert_profile("discord:7", display_name="moth_9001", source=waiting.ACCOUNT)
        self.assertEqual(people.get_profile("discord:7")["display_name"], "Mia")

    def test_a_name_from_before_records_is_not_guessed_over(self):
        self.people.upsert_profile("bob", display_name="Bobby", source_kind="user_stated")
        with self.people._edit("bob") as profile:
            del profile["name"]
        self.assertIn("waits", upsert_person_profile("bob", "Robert"))
        self.assertEqual(self.name(), "Bobby")

    def test_the_same_name_again_adds_no_history_and_stays_stated(self):
        self.people.upsert_profile("bob", display_name="Bobby", source_kind="user_stated")
        for _ in range(3):
            self.people.upsert_profile("bob", display_name="Bobby", source="discord-author")
        self.assertNotIn("history", self.profile("bob"))
        self.assertIn("waits", upsert_person_profile("bob", "Robert"))

    def test_a_waiting_name_moves_to_another_computer(self):
        self.say("call me Bobby")
        upsert_person_profile("bob", "Bobby", source_kind="user_stated")
        caller_words.set(())
        upsert_person_profile("bob", "Robert")
        path = self.root / "she.tar"
        actions.export(path, sarah_ctl.growth_store())
        before = self.profile("bob")
        with patch.dict(os.environ, SARAH_STATE_DIR=str(self.root.parent / "other")):
            install.install(path, sarah_ctl.growth_store())
            _clear_person_profile_store_cache()
            self.assertEqual(get_person_profile_store("sarah").get_profile("bob"), before)


class Boundaries(Case):
    def offer(self, key, value):
        return set_person_consent_boundary("bob", key, value)

    def rows(self):
        return self.profile("bob")["consent_boundaries"]

    def test_a_refusal_under_either_name_holds_and_another_value_waits(self):
        self.offer("share_photos", "no")
        for name in ("Photo share", "shares-photo"):
            self.assertIn("wait", self.offer(name, "yes"))
            self.assertEqual(self.people.get_consent_boundary("bob", name)["value"], "no")
        self.assertEqual(list(self.rows()), ["share_photos"])
        self.assertEqual([w["key"] for w in self.profile("bob")["waiting"]], ["share_photos"])

    def test_an_old_yes_does_not_end_a_newer_no_unless_he_insists(self):
        people = get_person_profile_store("sarah")
        set_person_consent_boundary(ME, "photo", "yes")
        [row] = people.get_profile(ME)["waiting"]
        people.set_consent_boundary(ME, "photos", "no", source="operator", source_kind="user_stated")
        code, said = self.ctl("profiles", "accept", row["id"])
        self.assertEqual((code, people.get_consent_boundary(ME, "photos")["value"]), (1, "no"), said)
        self.assertIn("--yes", said)
        self.assertEqual(self.ctl("profiles", "accept", row["id"], "--yes")[0], 0)
        self.assertEqual(people.get_consent_boundary(ME, "photo")["value"], "yes")

    def test_two_permissions_under_two_names_are_a_conflict(self):
        self.people.set_consent_boundary("bob", "stories", "only old ones", source_kind="user_stated")
        self.assertIn("waits", self.offer("Story", "all of them"))
        self.assertEqual(list(self.rows()), ["stories"])

    def test_a_plain_permission_replaces_under_every_name(self):
        self.people.set_consent_boundary("bob", "photos", "no")
        self.people.set_consent_boundary("bob", "photo", "no")
        token = caller_words.set(("yes, you may use my photo",))
        self.addCleanup(caller_words.reset, token)
        set_person_consent_boundary("bob", "photo", "yes", source_kind="user_stated")
        self.assertEqual([row["value"] for row in self.rows().values()], ["yes"])

    def test_an_older_file_with_both_answers_reads_as_no(self):
        self.people.set_consent_boundary("bob", "photos", "no")
        self.people.set_consent_boundary("bob", "photo", "yes")
        self.assertEqual(self.people.get_consent_boundary("bob", "photo")["value"], "no")
        self.assertNotIn("= yes", self.people.summary("bob"))

    def test_different_words_stay_different_boundaries(self):
        for name in ("car", "care", "plan", "plane", "not", "notes"):
            self.offer(name, "no")
        self.assertEqual(len(self.rows()), 6)

    def test_plurals_and_order_match(self):
        for one, other in (("story_box", "Boxes stories"), ("bob's photo", "photos-bob")):
            self.assertTrue(waiting.same_name(one, other), (one, other))

    def test_a_third_word_makes_another_boundary(self):
        self.offer("photos", "no")
        self.offer("phone", "no")
        self.offer("photos_of_me", "no")
        self.assertEqual(len(self.rows()), 3)


class Panel(PanelCase):
    def setUp(self):
        super().setUp()
        self.client.sign_in()
        _clear_person_profile_store_cache()
        self.addCleanup(_clear_person_profile_store_cache)
        self.people = get_person_profile_store("sarah")
        for person in (ME, "discord:7"):
            self.people.set_preference(person, "drink", "tea", source_kind="user_stated")
            self.people.offer(person, "preferences", "drink", f"coffee for {person}", source="chat",
                              confidence=0.5, source_kind="inferred", said=False)

    def held(self, person=ME):
        return self.people.get_preference(person, "drink")["value"]

    def test_only_the_owners_change_is_listed_and_accepted_as_the_operator(self):
        [item] = self.client.items("waiting")
        self.assertNotIn("discord", json.dumps(self.client.state()["sections"][0]))
        accept = item["actions"][0]
        self.assertEqual(self.client.do(accept["do"], accept["args"])[0], 200)
        self.assertEqual((self.held(), self.client.items("waiting")), ("coffee for local:operator", []))
        [entry] = [row for row in audit_log.records() if row["event"] == "profile.changed"]
        self.assertEqual(entry["actor"], "operator")

    def test_decline_keeps_what_was_stated(self):
        decline = self.client.offered("waiting", "profile.decline")
        self.assertEqual(self.client.do(decline["do"], decline["args"])[0], 200)
        self.assertEqual((self.held(), self.client.items("waiting")), ("tea", []))

    def test_an_old_click_or_another_persons_id_is_refused(self):
        accept = self.client.offered("waiting", "profile.accept")
        other = self.people.get_profile("discord:7")["waiting"][0]["id"]
        self.assertEqual(self.client.do(accept["do"], {**accept["args"], "id": other})[0], 409)
        self.people.set_preference(ME, "drink", "water", source_kind="user_stated")
        self.assertEqual(self.client.do(accept["do"], accept["args"])[0], 409)
        self.assertEqual((self.held(), self.held("discord:7")), ("water", "tea"))


class Snapshot(Case):
    LINKS = "links from episodes to their passages"

    def test_the_manifest_names_the_cleared_links_and_exports_stay_equal(self):
        self.people.add_relationship_note(ME, "likes tea")
        _clear_episodic_store_cache()
        self.addCleanup(_clear_episodic_store_cache)
        get_episodic_store("sarah").record("conversation", "We talked about tea.")
        growth = sarah_ctl.growth_store()
        first, second = self.root / "one.tar", self.root / "two.tar"
        manifest = actions.export(first, growth)
        self.assertIn(self.LINKS, [row["name"] for row in manifest["left_out"]])
        with patch.dict(os.environ, SARAH_STATE_DIR=str(self.root.parent / "other")):
            install.install(first, growth)
            again = actions.export(second, growth)
        self.assertEqual([manifest[k] for k in ("left_out", "files")], [again[k] for k in ("left_out", "files")])
        without = actions.export(self.root / "three.tar", growth, ["episodes"])
        self.assertNotIn(self.LINKS, [row["name"] for row in without["left_out"]])


if __name__ == "__main__":
    unittest.main()
