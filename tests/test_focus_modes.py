"""#155: focus, game and meeting modes as data. Only the owner sets one. The clock and
notify-send are stand-ins; nothing is shown, spoken or captured."""
import ast
import asyncio
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import sarah_ctl
from modules import auto_backup, digest, quiet_hours, retention
from modules.audio.tts import TextToSpeech, spoken_to
from modules.system import notifications

REPO = Path(__file__).resolve().parents[1]


class Home(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = home / ".sarah"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(home), SARAH_STATE_DIR=str(self.root)))
        self.sent = []
        self.enterContext(patch.object(notifications.shutil, "which", lambda name: f"/usr/bin/{name}"))
        self.enterContext(patch.object(notifications.subprocess, "run", self.notify))

    def notify(self, argv, **options):
        self.sent.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def saved(self):
        return json.loads((self.root / "quiet_hours.json").read_text())

    def ctl(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                patch("sys.argv", ["sarah_ctl.py", *argv]):
            try:
                code = sarah_ctl.main()
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()


class Modes(Home):
    def test_the_three_modes_are_data_and_each_says_all_four_things(self):
        data = json.loads((REPO / "modules/focus_modes.json").read_text())
        self.assertEqual(list(data), ["focus", "game", "meeting"])
        for name, row in data.items():
            with self.subTest(name):
                self.assertTrue(row["max_hours"] >= row["button_hours"] >= 1)
                self.assertEqual(row["passes"], ["critical"])
                self.assertIn(row["speaks"], ("when spoken to", "never"))
                self.assertTrue(row["summary"])
        self.assertEqual(data["focus"]["max_hours"], 12)

    def test_the_command_takes_a_mode_and_status_and_digest_name_it(self):
        for mode, said in (("game", "game mode until"), ("meeting", "meeting mode until"),
                           ("focus", "quiet: focus until")):
            with self.subTest(mode):
                self.assertEqual(self.ctl("focus", "on", "--mode", mode, "--hours", "2")[0], 0)
                self.assertIn(said, self.ctl("status")[1])
                self.assertIn(said.removeprefix("quiet: "), self.ctl("digest")[1])
                self.assertEqual(quiet_hours.mode(), mode)
        self.assertEqual(self.ctl("focus", "off")[0], 0)
        self.assertIn("focus mode now: none on", self.ctl("digest")[1])
        self.assertIsNone(quiet_hours.mode())

    def test_each_mode_has_a_longest_time(self):
        for mode, longest in (("focus", 12), ("game", 8), ("meeting", 4)):
            with self.subTest(mode):
                quiet_hours.focus_on(longest, mode=mode)
                with self.assertRaises(ValueError):
                    quiet_hours.focus_on(longest + 1, mode=mode)
        code, said = self.ctl("focus", "on", "--mode", "meeting", "--hours", "5")
        self.assertEqual(code, 1)
        self.assertIn("meeting mode lasts 1 to 4 hours", said)

    def test_a_plain_focus_file_loads_as_before_and_focus_writes_it_that_way(self):
        until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec="seconds")
        (self.root / "quiet_hours.json").write_text(json.dumps(
            {"version": 1, "periods": [], "focus_until": until}))
        self.assertEqual(quiet_hours.mode(), "focus")
        self.assertTrue(quiet_hours.quiet().startswith("focus until "))
        quiet_hours.focus_on(1, mode="game")
        quiet_hours.focus_on(1)
        self.assertEqual(sorted(self.saved()), ["focus_until", "periods", "version"])

    def test_a_mode_nobody_knows_counts_as_unreadable_so_quiet(self):
        (self.root / "quiet_hours.json").write_text(json.dumps(
            {"version": 1, "periods": [], "focus_until": None, "focus_mode": "nap"}))
        with self.assertLogs("QuietHours", "WARNING"):
            self.assertEqual(quiet_hours.quiet(), quiet_hours.UNREADABLE)
        self.assertIsNone(quiet_hours.mode())

    def test_an_ended_mode_holds_nothing(self):
        quiet_hours.focus_on(1, datetime.now(timezone.utc) - timedelta(hours=2), "meeting")
        self.assertEqual((quiet_hours.mode(), quiet_hours.quiet(), quiet_hours.sound_allowed()),
                         (None, None, True))


class Effects(Home):
    def send(self, urgency):
        with notifications.from_runtime():
            return notifications.send_notification("t", "m", urgency)

    def test_only_critical_gets_through_and_in_a_meeting_without_sound(self):
        for mode, hint in (("focus", False), ("game", False), ("meeting", True)):
            with self.subTest(mode):
                quiet_hours.focus_on(1, mode=mode)
                self.sent.clear()
                self.assertEqual(self.send("normal"), notifications.HELD)
                self.assertEqual(notifications.send_notification("t", "m", "critical"),
                                 notifications.HELD)
                self.assertEqual(self.send("critical"), notifications.SENT)
                self.assertEqual("boolean:suppress-sound:true" in self.sent[0], hint)
                self.assertEqual(self.sent[0][-3:], ["--", "t", "m"])

    def test_the_summary_afterwards_is_worded_for_the_mode(self):
        for mode, wording in (("focus", "during quiet time"), ("game", "while you were gaming"),
                              ("meeting", "during your meeting")):
            with self.subTest(mode):
                quiet_hours.focus_on(1, mode=mode)
                self.send("normal")
                quiet_hours.focus_off()
                self.sent.clear()
                self.assertTrue(notifications.deliver_held())
                self.assertEqual(self.sent[0][-2], f"S.A.R.A.H.: 1 notice(s) held {wording}")

    def test_she_is_silent_in_a_meeting_even_when_spoken_to(self):
        for mode, answered in (("meeting", False), ("game", True), ("focus", True)):
            with self.subTest(mode):
                quiet_hours.focus_on(1, mode=mode)
                self.assertFalse(quiet_hours.may_speak(False))
                self.assertEqual(quiet_hours.may_speak(True), answered)
        quiet_hours.focus_on(1, mode="meeting")
        voice = TextToSpeech()

        async def answer():
            spoken_to.set(True)
            await voice.speak("hello")

        with patch.object(voice, "_speak_sync") as said:
            asyncio.run(answer())
        said.assert_not_called()

    def test_game_mode_leaves_the_computer_free(self):
        async def polled():
            sweep = retention.Retention("sarah", clock_fn=lambda: 1e9)
            backup = auto_backup.AutoBackup(clock_fn=lambda: 1e9)
            backup._first = backup._check = 0
            sweep._next = 0
            with patch.object(sweep, "_run", AsyncMock()), patch.object(backup, "_run", AsyncMock()):
                sweep.poll()
                backup.poll({})
                started = (sweep._task is not None, backup._task is not None)
                await asyncio.gather(*filter(None, (sweep._task, backup._task)))
            return started

        for mode, started in (("game", False), ("meeting", True), ("focus", True)):
            with self.subTest(mode):
                quiet_hours.focus_on(1, mode=mode)
                self.assertEqual(asyncio.run(polled()), (started, started))
                self.assertIsNotNone(quiet_hours.quiet())


class OnlyHeSetsOne(unittest.TestCase):
    def test_nothing_guesses_a_mode_from_windows_sound_screen_or_activity(self):
        callers = set()
        files = [*REPO.glob("*.py"), *(path for folder in ("modules", "agents", "scripts", "discord")
                                       for path in (REPO / folder).rglob("*.py"))]
        for path in files:
            for node in ast.walk(ast.parse(path.read_bytes())):
                if isinstance(node, ast.Call) and getattr(node.func, "attr",
                                                          getattr(node.func, "id", "")) == "focus_on":
                    callers.add(path.relative_to(REPO).as_posix())
        self.assertEqual(callers, {"sarah_ctl.py", "modules/panel/actions.py"})
        tree = ast.parse((REPO / "modules/quiet_hours.py").read_bytes())
        imported = {name.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                    for name in node.names}
        self.assertEqual(imported, {"json", "logging", "os", "re", "contextmanager", "datetime", "timedelta",
                                    "timezone", "Path", "audit_log", "locked_json", "state_root",
                                    "write_json_atomic"})


if __name__ == "__main__":
    unittest.main()
