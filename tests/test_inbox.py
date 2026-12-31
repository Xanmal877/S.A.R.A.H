from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import sarah_ctl
from modules.inbox import store, view

ME = "local:operator"
OTHER = "discord:42"
# A Wednesday.
NOW = datetime(2026, 12, 30, 12, 0)
TODAY = "2026-12-30"


class InboxCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root), HOME=str(self.root)))

    def add(self, text, person=ME, **fields):
        return store.add("sarah", person, text, source="operator", **fields)

    def ctl(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *args]), redirect_stdout(out), redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()


class StoreTests(InboxCase):
    def test_an_item_is_counted_private_and_complete(self):
        first, added = self.add("Fix the fan", project="pc", priority="high", due="tomorrow", now=NOW)
        second, _ = self.add("Paint", kind="idea", next_step="buy a brush")
        self.assertEqual((first["id"], second["id"], added), (1, 2, True))
        self.assertEqual((first["due"], first["state"], first["source"]), ("2026-12-31", "open", "operator"))
        self.assertEqual((second["kind"], second["priority"], second["next_step"]),
                         ("idea", "normal", "buy a brush"))
        path = store.path_for("sarah")
        self.assertEqual(path.name, "inbox.json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(path.read_text())["version"], 1)

    def test_dates(self):
        cases = {"today": TODAY, "Tomorrow": "2026-12-31", "wednesday": TODAY, "friday": "2027-01-01",
                 "tuesday": "2027-01-05", "2026-12-31": "2026-12-31", "": "", "none": ""}
        for text, expected in cases.items():
            self.assertEqual(store.parse_due(text, date(2026, 12, 30)), expected, text)
        for bad in ("soon", "2026-13-01", "20261231", "31-12-2026"):
            with self.assertRaises(store.InboxError, msg=bad):
                store.parse_due(bad, date(2026, 12, 30))

    def test_bad_values_are_refused_and_nothing_is_written(self):
        for fields in ({"text": "  "}, {"text": "x" * 1001}, {"kind": "goal"}, {"priority": "urgent"},
                       {"project": "p" * 81}):
            with self.assertRaises(store.InboxError, msg=fields):
                self.add(**{"text": "ok", **fields})
        self.assertFalse(store.path_for("sarah").exists())
        self.assertEqual(len(self.add("x" * 1000)[0]["text"]), 1000)

    def test_the_same_words_are_not_added_twice_while_open(self):
        first, _ = self.add("Call  the Bank")
        again, added = self.add(" call the bank ", priority="high")
        self.assertEqual((again["id"], added, again["priority"]), (first["id"], False, "normal"))
        store.change("sarah", ME, first["id"], {"state": "done"}, by="operator")
        self.assertEqual(self.add("call the bank")[0]["id"], 2)

    def test_the_open_limit(self):
        with patch.object(store, "OPEN_LIMIT", 2):
            self.add("one")
            self.add("two")
            with self.assertRaises(store.InboxError):
                self.add("three")
            store.change("sarah", ME, 1, {"state": "dropped"}, by="operator")
            self.add("three")
            with self.assertRaises(store.InboxError):
                store.change("sarah", ME, 1, {"state": "open"}, by="operator")

    def test_changes_keep_their_history(self):
        self.add("Fix the fan", now=NOW)
        later = NOW + timedelta(days=1)
        item = store.change("sarah", ME, 1, {"priority": "low"}, by="operator", now=later)
        self.assertEqual(item["history"][-1]["changes"], {"priority": ["normal", "low"]})
        self.assertEqual((item["created"], item["changed"]), ("2026-12-30T12:00:00", "2026-12-31T12:00:00"))

    def test_two_people_and_two_characters_are_apart(self):
        self.add("mine")
        self.add("theirs", OTHER)
        self.assertEqual([i["text"] for i in store.items("sarah", ME)], ["mine"])
        self.assertEqual([(i["id"], i["text"]) for i in store.items("sarah", OTHER)], [(1, "theirs")])
        self.assertEqual(store.items("nova", ME), [])
        store.change("sarah", OTHER, 1, {"state": "done"}, by="operator")
        self.assertEqual(store.items("sarah", ME)[0]["state"], "open")
        with self.assertRaises(store.InboxError):
            self.add("nobody's", None)

    def test_a_damaged_file_is_set_aside_and_an_unknown_version_is_left(self):
        path = store.path_for("sarah")
        path.parent.mkdir(parents=True)
        for text in ('{"trunc', '{"version": 1, "people": {"a": {"count": 1, "items": [{"id": 1}]}}}'):
            path.write_text(text)
            with self.assertLogs("Inbox", "WARNING"):
                self.assertEqual(self.add("fresh")[0]["id"], 1)
            aside = sorted(path.parent.glob("inbox.json.unreadable-*"))[-1]
            self.assertEqual(aside.read_text(), text)
            path.unlink()
        newer = '{"version": 2, "people": {}}'
        path.write_text(newer)
        for call in (lambda: self.add("x"), lambda: store.items("sarah", ME)):
            with self.assertRaises(store.InboxError):
                call()
        self.assertEqual(path.read_text(), newer)

    def test_two_processes_lose_nothing(self):
        code = ("import sys\nfrom modules.inbox import store\nprint('ready', flush=True); input()\n"
                "for i in range(25): store.add('sarah', 'local:operator', sys.argv[1] + str(i), source='operator')")
        workers = [subprocess.Popen([sys.executable, "-B", "-c", code, prefix], stdin=subprocess.PIPE,
                                    stdout=subprocess.PIPE, text=True) for prefix in "ab"]
        try:
            for worker in workers:
                self.assertEqual(worker.stdout.readline().strip(), "ready")
            for worker in workers:
                worker.stdin.write("\n")
                worker.stdin.flush()
            self.assertEqual([worker.wait(timeout=30) for worker in workers], [0, 0])
        finally:
            for worker in workers:
                worker.kill()
                worker.communicate()
        rows = store.items("sarah", ME)
        self.assertEqual(sorted(i["id"] for i in rows), list(range(1, 51)))
        self.assertEqual({i["text"] for i in rows}, {p + str(i) for p in "ab" for i in range(25)})


class OperatorTests(InboxCase):
    def test_the_list_is_overdue_today_then_priority_and_age(self):
        for text, fields in (("old normal", {}), ("low", {"priority": "low"}),
                             ("high", {"priority": "high"}), ("new normal", {}),
                             ("due today", {"due": TODAY, "priority": "low"}),
                             ("overdue", {"due": "2026-12-01", "priority": "low"}),
                             ("later", {"due": "2027-02-01"})):
            self.add(text, now=NOW + timedelta(seconds=len(store.items("sarah", ME))), **fields)
        self.assertEqual([i["text"] for i in view.ordered(store.items("sarah", ME), TODAY)],
                         ["overdue", "due today", "high", "old normal", "new normal", "later", "low"])

    def test_every_command(self):
        self.assertEqual(self.ctl("inbox"), (0, "No open items.\n"))
        code, out = self.ctl("inbox", "add", "Fix the fan", "--project", "PC", "--due", "today",
                             "--priority", "high", "--kind", "task")
        self.assertEqual(code, 0, out)
        self.ctl("inbox", "add", "Paint the shed", "--kind", "idea")
        self.assertIn("Already open", self.ctl("inbox", "add", "paint  the shed")[1])
        self.assertIn("#1", self.ctl("inbox", "--project", "pc")[1])
        self.assertNotIn("shed", self.ctl("inbox", "--project", "pc")[1])
        self.assertEqual(self.ctl("inbox", "done", "1")[0], 0)
        self.assertNotIn("fan", self.ctl("inbox")[1])
        self.assertIn("done", self.ctl("inbox", "--all")[1])
        self.assertEqual(self.ctl("inbox", "done", "1")[0], 1)
        self.assertEqual(self.ctl("inbox", "reopen", "1")[0], 0)
        self.assertEqual(self.ctl("inbox", "drop", "2")[0], 0)
        self.assertEqual(self.ctl("inbox", "edit", "1", "--text", "Fix both fans", "--due", "none",
                                  "--project", "", "--next", "order one")[0], 0)
        item = store.get("sarah", ME, 1)
        self.assertEqual((item["text"], item["due"], item["project"], item["next_step"]),
                         ("Fix both fans", "", "", "order one"))
        shown = self.ctl("inbox", "show", "1")[1]
        self.assertIn("'Fix the fan' -> 'Fix both fans'", shown)
        for bad in (("edit", "1"), ("show", "9"), ("add", "x", "--due", "someday")):
            self.assertEqual(self.ctl("inbox", *bad)[0], 1, bad)

    def test_another_persons_inbox_is_only_shown_when_asked(self):
        self.add("theirs", OTHER)
        self.assertNotIn("theirs", self.ctl("inbox", "--all")[1])
        self.assertIn("theirs", self.ctl("inbox", "--person", OTHER)[1])


if __name__ == "__main__":
    unittest.main()
