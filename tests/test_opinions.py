"""Opinions have a kind and a source, the owner corrects them, disagreements wait (#127)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_old_states import unpack
from test_panel import PanelCase

import sarah_ctl
from modules import audit_log, restore_drill
from modules.memory import local_mark, local_records
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.forget_quotes import erase_quotes
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.soul.identity_state import owner
from modules.soul.identity_state.identity_state import (
    _clear_identity_state_cache, active_person_id, get_identity_state)

REPO = Path(__file__).parents[1]


def form_opinion(*args, **kwargs):
    return " ".join(get_identity_state("sarah").form_opinion(*args, **kwargs))


def add_interest(value, why="", basis=""):
    return get_identity_state("sarah").add_interest(value, dated=True, why=why, basis=basis)


def add_dislike(value, why="", basis=""):
    return get_identity_state("sarah").add_dislike(value, dated=True, why=why, basis=basis)


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        self.state = get_identity_state("sarah")

    def opinion(self, topic="rust"):
        return self.state.to_dict()["opinions"].get(topic)


class Kinds(Case):
    def test_without_a_kind_it_is_unsure(self):
        form_opinion("rust", "worth learning")
        self.assertEqual((self.opinion()["kind"], self.opinion()["basis"]), ("unsure", ""))
        self.assertIn("rust: worth learning (unsure)", self.state.summary())

    def test_a_fact_needs_a_source_the_runtime_can_find(self):
        for rests_on in ("", "fact:99", "episode:99", "a book", "fact:x"):
            with self.subTest(rests_on=rests_on):
                said = form_opinion("rust", "has no null", kind="fact", rests_on=rests_on)
                self.assertIn("stored as 'view'", said)
                self.assertEqual((self.opinion()["kind"], self.opinion()["basis"]), ("view", ""))
        self.assertIn("(view)", self.state.summary())
        self.assertIn("A view is your own opinion", self.state.summary())

    def test_a_fact_that_rests_on_a_stored_fact_or_episode(self):
        fact = get_semantic_store("sarah").add_fact("rust", "has no null")
        episode = get_episodic_store("sarah").record("observation", "we read about rust")
        for rests_on in (f"fact:{fact}", f"episode:{episode}"):
            with self.subTest(rests_on=rests_on):
                self.state.form_opinion("rust", "has no null", kind="fact", rests_on=rests_on)
                self.assertEqual(self.opinion("rust")["kind"], "fact")

    def test_another_persons_fact_is_not_a_source(self):
        fact = get_semantic_store("sarah").add_fact("rust", "has no null", person_id="discord:1")
        token = active_person_id.set("discord:2")
        self.addCleanup(active_person_id.reset, token)
        said = form_opinion("rust", "has no null", kind="fact", rests_on=f"fact:{fact}")
        self.assertIn("No source like that", said)

    def test_an_unknown_kind_and_an_old_record_are_unsure(self):
        self.assertIn("not a kind", form_opinion("rust", "good", kind="gospel"))
        self.assertEqual(self.opinion()["kind"], "unsure")
        with self.state._edit() as state:
            state["opinions"] = {"tea": {"opinion": "nice", "reasoning": "", "updated_at": "2026-01-01T00:00:00"}}
        self.assertIn("tea: nice (unsure)", self.state.summary())


class Disagreements(Case):
    def newer(self, value="we changed it"):
        return f"episode:{get_episodic_store('sarah').record('observation', value)}"

    def test_a_different_opinion_waits_and_the_present_one_stays(self):
        form_opinion("rust", "worth learning")
        said = form_opinion("rust", "too hard", reasoning="the borrow checker")
        self.assertIn("waits for the owner", said)
        self.assertEqual(self.opinion()["opinion"], "worth learning")
        [waiting] = self.state.to_dict()["waiting"]
        self.assertEqual((waiting["topic"], waiting["opinion"], waiting["reasoning"]),
                         ("rust", "too hard", "the borrow checker"))
        self.assertIn("already waiting", form_opinion("rust", "Too  hard"))
        self.assertEqual(len(self.state.to_dict()["waiting"]), 1)

    def test_her_change_of_mind_needs_a_reason_and_a_newer_source(self):
        old_source = self.newer("read before the opinion")
        form_opinion("rust", "worth learning")
        for reason, source in (("", self.newer()), ("a reason", ""), ("a reason", old_source)):
            with self.subTest(reason=reason, source=source):
                self.assertIn("wait", form_opinion("rust", f"no {source} {reason}", reason, rests_on=source))
        self.assertIn("Recorded", form_opinion("rust", "too hard", "tried it", rests_on=self.newer()))
        self.assertEqual(self.opinion()["opinion"], "too hard")
        self.assertEqual(self.state.to_dict()["history"]["rust"][0]["opinion"], "worth learning")

    def test_at_most_twenty_wait_and_ten_are_remembered(self):
        form_opinion("rust", "0")
        for number in range(1, 13):
            form_opinion("rust", str(number), "tried", rests_on=self.newer())
        self.assertEqual([row["opinion"] for row in self.state.to_dict()["history"]["rust"]],
                         [str(number) for number in range(2, 12)])
        for number in range(20):
            form_opinion("rust", f"other {number}")
        self.assertIn("Nothing was kept", form_opinion("rust", "one too many"))
        self.assertEqual(len(self.state.to_dict()["waiting"]), 20)

    def test_forgetting_reaches_waiting_and_past_opinions(self):
        form_opinion("rust", "the secret harbour is nice")
        form_opinion("rust", "plain", "tried", rests_on=self.newer())
        form_opinion("rust", "about the secret harbour again")
        form_opinion("tea", "good", "secret harbour taught me")
        erase_quotes("sarah", ["secret harbour"])
        self.assertNotIn("harbour", Path(self.state.storage_path).read_text())
        self.assertEqual(self.opinion()["opinion"], "plain")

    def test_local_only_marks_reach_waiting_and_past_opinions(self):
        with local_mark.scope(True, True):
            form_opinion("rust", "first")
            form_opinion("rust", "second", "tried", rests_on=self.newer())
            form_opinion("rust", "third")
        with local_mark.scope(False):
            self.assertIn("kept on this computer", self.state.summary())
        found = [row for row in local_records.listing("sarah") if row[0] == "opinions"]
        self.assertEqual(len(found), 3)
        for store, key, _ in found:
            self.assertTrue(local_records.clear("sarah", store, key), key)
        self.assertNotIn('"local_only": true', Path(self.state.storage_path).read_text())

    def test_two_processes_lose_nothing(self):
        code = ("import sys\nfrom modules.soul.identity_state import get_identity_state\n"
                "form_opinion = get_identity_state('sarah').form_opinion\n"
                "for n in range(8):\n    form_opinion(f'topic {n}', sys.argv[1])\n")
        running = [subprocess.Popen([sys.executable, "-c", code, name], cwd=REPO) for name in ("one", "two")]
        self.assertEqual([child.wait(60) for child in running], [0, 0])
        state = self.state.to_dict()
        for number in range(8):
            held = state["opinions"][f"topic {number}"]["opinion"]
            waits = [row["opinion"] for row in state["waiting"] if row["topic"] == f"topic {number}"]
            self.assertEqual(sorted([held, *waits]), ["one", "two"])


class Owner(Case):
    def change(self, action, name, **more):
        more.setdefault("reason", "because")
        return owner.change("sarah", action, name, **more)

    def test_a_change_he_made_is_never_replaced(self):
        form_opinion("rust", "worth learning")
        self.assertTrue(self.change("correct", "rust", text="fine for tools")[0])
        source = f"episode:{get_episodic_store('sarah').record('observation', 'later')}"
        self.assertIn("waits", form_opinion("rust", "the best", "tried", rests_on=source))
        self.assertEqual((self.opinion()["opinion"], self.opinion()["by"]), ("fine for tools", "owner"))
        self.assertIn("rust: fine for tools (unsure, set by the operator)", self.state.summary())

    def test_accept_and_decline(self):
        form_opinion("rust", "one")
        form_opinion("rust", "two")
        form_opinion("rust", "three")
        first, second = [row["id"] for row in self.state.to_dict()["waiting"]]
        self.assertTrue(self.change("decline", first, reason="")[0])
        self.assertTrue(self.change("accept", second, reason="")[0])
        state = self.state.to_dict()
        self.assertEqual((state["opinions"]["rust"]["opinion"], "waiting" in state), ("three", False))
        self.assertEqual(state["history"]["rust"][0]["opinion"], "one")
        self.assertFalse(self.change("accept", second)[0])

    def test_a_removed_opinion_does_not_come_back_from_the_same_source(self):
        old = f"episode:{get_episodic_store('sarah').record('observation', 'first')}"
        form_opinion("rust", "good", rests_on=old)
        self.assertTrue(self.change("remove", "rust")[0])
        for source in (old, ""):
            self.assertIn("Nothing was kept", form_opinion("rust", "good again", "why", rests_on=source))
        new = f"episode:{get_episodic_store('sarah').record('observation', 'second')}"
        self.assertIn("waits for him", form_opinion("rust", "good", "why", rests_on=new))
        self.assertIsNone(self.opinion())

    def test_interests_and_dislikes(self):
        add_interest("tide tables")
        add_dislike("loud fans")
        self.assertTrue(self.change("correct", "tide tables", field="interest", text="tide clocks")[0])
        self.assertTrue(self.change("remove", "loud fans", field="dislike")[0])
        self.assertFalse(add_interest("Tide Tables"))
        self.assertFalse(add_dislike("loud fans"))
        state = self.state.to_dict()
        self.assertEqual((state["interests"], state["dislikes"]), (["tide clocks"], []))
        self.assertEqual(state["added"]["interests"]["tide clocks"]["by"], "owner")
        self.assertTrue(self.change("correct", "loud fans", field="dislike", text="loud fans")[0])
        self.assertTrue(self.change("correct", "loud fans", field="dislike", text="loud fans")[0])
        self.assertEqual(self.state.dislikes, ["loud fans"])

    def test_refusals_change_nothing(self):
        form_opinion("rust", "good")
        before = Path(self.state.storage_path).read_bytes()
        for action, name, more in (("correct", "rust", {"text": "x", "reason": " "}), ("remove", "rust", {"reason": ""}),
                                   ("correct", "rust", {"text": ""}), ("remove", "tea", {}),
                                   ("correct", "tea", {"text": "x"}), ("accept", "nope", {}),
                                   ("remove", "nope", {"field": "interest"})):
            with self.subTest(action=action, name=name, **more):
                self.assertFalse(self.change(action, name, **more)[0])
        self.assertEqual(Path(self.state.storage_path).read_bytes(), before)
        self.assertEqual([row for row in audit_log.records() if row["event"] == "identity.changed"], [])

    def test_the_audit_log_has_the_event_without_the_text(self):
        form_opinion("secret topic", "secret wording")
        self.change("correct", "secret topic", text="other secret", reason="secret reason")
        [line] = [row for row in audit_log.records() if row["event"] == "identity.changed"]
        self.assertEqual((line["actor"], line["subject"], line["result"]), ("operator", "opinion", "correct"))
        self.assertNotIn("secret", json.dumps(line))

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue(), err.getvalue()

    def test_the_command_line(self):
        form_opinion("rust", "good")
        form_opinion("rust", "bad")
        add_interest("tea")
        number = self.state.to_dict()["waiting"][0]["id"]
        out = self.ctl("identity")[1]
        self.assertLess(out.index(f"waiting {number}, on rust: bad"), out.index("opinion rust: good"))
        self.assertIn("[unsure, hers, source: none]", out)
        self.assertEqual(self.ctl("identity", "accept", number)[:2], (0, "Accepted.\n"))
        self.assertEqual(self.ctl("identity", "correct", "rust", "meh", "--reason", "r", "--kind", "taste")[0], 0)
        self.assertEqual((self.opinion()["opinion"], self.opinion()["kind"]), ("meh", "taste"))
        self.assertEqual(self.ctl("identity", "remove", "tea", "--interest", "--reason", "r")[0], 0)
        self.assertEqual(self.ctl("identity", "remove", "rust", "--reason", "r")[0], 0)
        self.assertEqual(self.ctl("identity", "decline", number)[0], 1)
        self.assertEqual((self.opinion(), self.state.interests), (None, []))


class Panel(PanelCase):
    def setUp(self):
        super().setUp()
        _clear_identity_state_cache()
        self.addCleanup(_clear_identity_state_cache)
        self.client.sign_in()

    def press(self, title, label, typed=None):
        [button] = [a for i in self.client.items("opinions") if i["title"] == title
                    for a in i["actions"] if a["label"] == label]
        self.assertTrue(button["confirm"] or button["ask"])
        args = dict(button["args"], **({} if typed is None else {"reason": typed}))
        return button["do"], args, self.client.do(button["do"], args)

    def test_waiting_first_and_the_four_buttons(self):
        state = get_identity_state("sarah")
        form_opinion("rust", "good")
        form_opinion("rust", "bad", "slow builds")
        form_opinion("tea", "nice")
        form_opinion("tea", "awful")
        add_interest("tides")
        items = self.client.items("opinions")
        self.assertEqual([i["tag"] for i in items[:2]], ["Waiting for you"] * 2)
        self.assertEqual([i["title"] for i in items[2:]], ["rust", "tea", "tides"])
        self.assertEqual(dict(items[2]["facts"])["Source"], "hers, no source")
        do, args, (status, _) = self.press("She would change her mind on rust", "Accept")
        self.assertEqual((status, state.get_opinion("rust")["opinion"]), (200, "bad"))
        self.assertEqual(self.client.do(do, args)[0], 409)
        self.assertEqual(self.press("She would change her mind on tea", "Decline")[2][0], 200)
        self.assertEqual(self.press("tea", "Correct", "green only")[2][0], 200)
        self.assertEqual(state.get_opinion("tea")["opinion"], "green only")
        self.assertEqual(self.press("tides", "Remove", "not true")[2][0], 200)
        self.assertEqual(state.interests, [])


class OldStates(unittest.TestCase):
    def test_the_newest_fixture_loads_and_the_drill_counts_it_the_same(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        root = unpack("42b8cae", home)
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(root), HOME=home))
        _clear_identity_state_cache()
        self.addCleanup(_clear_identity_state_cache)
        self.assertEqual(restore_drill._identity("sarah"), 5)
        state = get_identity_state("sarah")
        self.assertIn("rain: good for thinking (unsure)", state.summary())
        self.assertTrue(owner.change("sarah", "correct", "rain", text="wet", reason="r")[0])
        self.assertEqual(state.get_opinion("rain")["opinion"], "wet")


if __name__ == "__main__":
    unittest.main()
