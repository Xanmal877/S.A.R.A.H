"""#155, AUTO-04: the computer record says what the device is and can do, what check_machine
reads is a typed record with an age, and the place is only what the owner typed. Files of the
machine, programs and the state folder are stand-ins."""
import ast
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules import backup, observation, place
from modules.system import check_machine as machine, device

NOON = datetime(2027, 3, 4, 12, 30)


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"
        self.state.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(self.root), SARAH_STATE_DIR=str(self.state)))


class Device(Case):
    def setUp(self):
        super().setUp()
        (self.root / "chassis").write_text("10\n")
        (self.root / "cpuinfo").write_text("processor : 0\nmodel name : Example  CPU 9\n")
        connector = self.root / "drm" / "card0-eDP-1"
        connector.mkdir(parents=True)
        (connector / "status").write_text("connected\n")
        for name, path in (("CHASSIS", "chassis"), ("CPUINFO", "cpuinfo"), ("DRM", "drm")):
            self.enterContext(patch.object(device, name, self.root / path))

    def facts(self):
        rows = observation.observe("sarah", now=NOON)
        computer = next(row for row in rows if row.what == "computer")
        return computer, dict(computer.facts)

    def test_the_computer_record_holds_what_it_is_and_what_it_can_do(self):
        record, facts = self.facts()
        self.assertEqual(list(facts), ["kind", "system", "processor", "memory", "screens", "network",
                                       "power", "desktop notices", "own rounds"])
        self.assertEqual((facts["kind"], facts["screens"], facts["own rounds"]), ("laptop", "yes", "allowed"))
        self.assertRegex(facts["processor"], r"^Example CPU 9, \d+ threads$")
        self.assertRegex(facts["memory"], r"^\d+ GB$")
        (self.root / "chassis").write_text("3\n")
        self.assertEqual(self.facts()[1]["kind"], "desktop")
        self.assertRegex(record.text(NOON), r"^\S+ \S+, CPU .+, memory \d+% used$")
        self.assertEqual(len(observation.lines(observation.observe("sarah", now=NOON), NOON).splitlines()), 4)

    def test_what_cannot_be_read_is_not_known(self):
        (self.root / "chassis").write_text("2\n")
        with patch.object(device, "CPUINFO", self.root / "none"), patch.object(device, "DRM", self.root / "none"):
            facts = self.facts()[1]
        self.assertEqual((facts["kind"], facts["processor"], facts["screens"]), ("not known",) * 3)

    def test_it_is_answered_by_check_machine(self):
        self.assertEqual(machine.check_machine("device")["kind"], "laptop")


class Readings(Case):
    def setUp(self):
        super().setUp()
        self.pending = "a 1 -> 2\n"
        self.enterContext(patch.object(machine.shutil, "which", lambda name: f"/usr/bin/{name}"))
        self.enterContext(patch.object(machine.subprocess, "run", self.run_fake))

    def run_fake(self, argv, **options):
        if self.pending is None:
            return subprocess.CompletedProcess(argv, 2, "", "broken")
        return subprocess.CompletedProcess(argv, 0, self.pending, "")

    def test_a_reading_is_the_same_record_type(self):
        record = machine.reading("updates", NOON)
        self.assertIsInstance(record, observation.Observation)
        self.assertEqual((record.value["pending"], record.source, record.at, record.fresh_for,
                          record.confidence), (1, "package manager", NOON, 600, 1.0))

    def test_reused_while_fresh_then_read_again(self):
        first = machine.reading("updates", NOON)
        self.pending = "a 1 -> 2\nb 1 -> 2\n"
        self.assertIs(machine.reading("updates", NOON + timedelta(seconds=600)), first)
        self.assertEqual(machine.reading("updates", NOON + timedelta(seconds=601)).value["pending"], 2)

    def test_a_reused_answer_says_its_age(self):
        self.assertNotIn("read_seconds_ago", machine.check_machine("updates"))
        again = machine.check_machine("updates")
        self.assertEqual((again["pending"], again["read_seconds_ago"]), (1, 0))

    def test_a_stale_reading_that_cannot_be_read_again_is_not_said(self):
        machine.reading("updates", datetime.now() - timedelta(seconds=700))
        self.pending = None
        self.assertEqual(machine.check_machine("updates"), "Error: what pacman answered could not be read.")


class Place(Case):
    def ctl(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                patch("sys.argv", ["sarah_ctl.py", "place", *argv]):
            return sarah_ctl.main(), out.getvalue().strip()

    def test_unset_is_not_known(self):
        self.assertEqual(machine.check_machine("place"), {"place": "not known"})
        self.assertEqual(self.ctl("show"), (0, "not known"))
        self.assertEqual(place.record().text(datetime.now()), "not known")

    def test_he_sets_it_and_it_is_a_dated_record_then_clears_it(self):
        self.assertEqual(self.ctl("set", " home   office ")[0], 0)
        found = machine.check_machine("place")
        self.assertEqual((found["place"], found["source"]), ("home office", "he said so"))
        self.assertEqual(found["said_on"], datetime.now().strftime("%Y-%m-%d"))
        saved = json.loads((self.state / "place.json").read_text())
        self.assertEqual(saved["source"], "he said so")
        self.assertIn("home office (he said so, ", self.ctl("show")[1])
        self.assertNotIn("home office", observation.lines(observation.observe("sarah")))
        self.assertEqual(self.ctl("clear")[0], 0)
        self.assertEqual(machine.check_machine("place"), {"place": "not known"})

    def test_nonsense_is_refused_and_an_unreadable_file_is_not_known(self):
        for text in ("", "x" * 101, "a\x1bb"):
            with self.subTest(text=text):
                self.assertEqual(self.ctl("set", text)[0], 1)
        (self.state / "place.json").write_text("{broken")
        self.assertEqual(machine.check_machine("place"), {"place": "not known"})
        self.assertEqual(self.ctl("clear")[0], 0)
        self.assertFalse((self.state / "place.json").exists())

    def test_it_is_kept_from_a_cloud_model_and_backed_up(self):
        self.assertTrue(machine.private(machine.TOOL, {"what": "place"}))
        self.assertFalse(machine.private(machine.TOOL, {"what": "device"}))
        self.assertIn("place.json", backup.TOP_FILES)

    def test_forgetting_what_it_quotes_removes_it(self):
        place.set_place("the cabin at Elk Lake")
        place.erase_quoting(lambda text: "Elk Lake" in text)
        self.assertEqual(machine.check_machine("place"), {"place": "not known"})

    def test_it_comes_from_nothing_but_his_words(self):
        tree = ast.parse(Path(place.__file__).read_bytes())
        modules = {node.module if isinstance(node, ast.ImportFrom) else node.names[0].name
                   for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))}
        self.assertEqual(modules, {"datetime", "modules", "modules.memory.json_file_store",
                                   "modules.observation"})


if __name__ == "__main__":
    unittest.main()
