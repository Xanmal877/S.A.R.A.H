"""#80: no capture is taken or described while an excluded application (password
manager, private messenger) has a window that is not minimized, or when that
cannot be checked. Fakes stand in for KWin, the journal, spectacle and the
vision model; nothing is captured. `screen_exclusions` is imported inside the
tests so the daemon tests still run, and fail by behaviour, on the old code."""
import ast
import asyncio
import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import sarah_ctl
from mainAgent import SarahStateMachine
from modules.perception import screen_grant
from modules.system import windows
from modules.watchdog import component_outcomes

ROOT = Path(__file__).resolve().parents[1]
KEEPASS = ("org.keepassxc.KeePassXC", "keepassxc")
KATE = ("org.kde.kate", "kate")


def _png(shade):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 36), (shade, shade, shade)).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


class Done:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.returncode, self.stderr = stdout, returncode, ""


class FakeKWin:
    """Stands in for subprocess.run. `open` is the (class, name) of each open window;
    `records`, when set, replaces the verdict lines the script printed."""

    def __init__(self):
        self.open, self.records, self.end, self.load_fails = [KATE], None, True, False
        self.scripts = []

    def __call__(self, argv, **kwargs):
        if argv[0] == "journalctl":
            return Done(self._journal())
        method = argv[argv.index("--method") + 1].rsplit(".", 1)[1]
        if method != "loadScript":
            return Done("()\n")
        with open(argv[-2], encoding="utf-8") as script:
            self.scripts.append(script.read())
        return Done("(3,)\n", returncode=int(self.load_fails))

    def _journal(self):
        script = self.scripts[-1]
        marker = json.loads(script.split("print(")[1].split(" + ")[0])
        records = self.records
        if records is None:
            terms = json.loads(script.split("const terms = ")[1].split(";\n")[0])
            found = any(term in name.lower() for window in self.open for name in window for term in terms)
            records = [json.dumps({"excluded": found})]
        lines = [*records, "END"] if self.end else records
        return "".join(f"js: {marker}{line}\n" for line in lines)


class Daemon(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        os.environ.pop("SARAH_AUTONOMOUS_ROUNDS_PER_HOUR", None)
        self.enterContext(patch("modules.system.notifications.send_notification",
                                return_value="Notification sent."))
        self.kwin = FakeKWin()
        self.enterContext(patch.object(windows.subprocess, "run", self.kwin))
        self.enterContext(patch.object(windows.shutil, "which", side_effect=lambda n: f"/usr/bin/{n}"))
        self.enterContext(patch.object(windows, "KWIN_WAIT_SECONDS", 0))
        self.machine = SarahStateMachine()
        self.machine.llm_client = Mock(is_local=True)
        self.watcher = self.machine.screen_watcher
        self.vision = Mock(is_local=True, describe_image=AsyncMock(return_value="A code editor."))
        self.watcher.vision_client = self.vision
        self.now = 1000.0
        self.watcher.clock_fn = lambda: self.now
        self.captures = []
        self.frames = iter([_png(10), _png(200), _png(90), _png(150)])
        self.watcher._capture_and_encode_sync = self.shot
        self.machine._setup_scheduler()
        screen_grant.grant(1)

    def shot(self):
        self.captures.append(1)
        return next(self.frames)

    def tick(self, seconds=60):
        self.now += seconds
        asyncio.run(self.machine.reflection_scheduler._run_perception())
        return self.machine.reflection_scheduler.get_diagnostics()["perception_status"]

    def test_no_capture_while_a_password_manager_is_open(self):
        self.kwin.open = [KATE, KEEPASS]
        self.tick()
        self.assertEqual(self.captures, [])
        self.vision.describe_image.assert_not_awaited()

    def test_a_skip_is_reported_as_skipped_and_not_as_broken(self):
        self.kwin.open = [KEEPASS]
        status = self.tick()
        self.assertEqual(status, "skipped")
        degraded, detail = component_outcomes({"perception_status": status})
        self.assertFalse(degraded)
        self.assertIn("perception=skipped", detail)

    def test_an_application_opened_during_the_capture_is_never_described(self):
        def open_then_shoot():
            self.kwin.open = [KEEPASS]
            return self.shot()

        self.watcher._capture_and_encode_sync = open_then_shoot
        self.assertEqual(self.tick(), "skipped")
        self.assertEqual(len(self.captures), 1)
        self.vision.describe_image.assert_not_awaited()
        self.assertIsNone(self.watcher._last_frame_signature)

    def test_nothing_is_captured_when_kwin_cannot_say(self):
        malformed = (["{not json"], ["[1]"], ["{}"], ['{"excluded": "no"}'], ['{"excluded": 0}'],
                     ['{"excluded": false, "also": 1}'], ['{"excluded": false}'] * 2, [])
        for records in malformed:
            with self.subTest(records=records):
                self.kwin.records = records
                self.assertEqual(self.tick(), "skipped")
        self.kwin.records, self.kwin.end = None, False
        self.assertEqual(self.tick(), "skipped")
        self.kwin.end, self.kwin.load_fails = True, True
        self.assertEqual(self.tick(), "skipped")
        self.kwin.load_fails = False
        for failure in (subprocess.TimeoutExpired("gdbus", 5), FileNotFoundError()):
            with self.subTest(failure=failure), patch.object(windows.subprocess, "run", side_effect=failure):
                self.assertEqual(self.tick(), "skipped")
        with patch.object(windows.shutil, "which", return_value=None):
            self.assertEqual(self.tick(), "skipped")
        self.assertEqual(self.captures, [])

    def test_an_unreadable_list_captures_nothing(self):
        for text in ("{not json", "[1]", "{}", '{"excluded": "x", "allowed": []}',
                     '{"excluded": [""], "allowed": []}', '{"excluded": [1], "allowed": []}',
                     "[" * 100000):
            with self.subTest(text=text[:40]):
                self.root.mkdir(exist_ok=True)
                (self.root / "screen_exclusions.json").write_text(text)
                self.assertEqual(self.tick(), "skipped")
        self.assertEqual((self.captures, self.kwin.scripts), ([], []))

    def test_a_failing_check_counts_as_blocked(self):
        self.watcher.privacy_check = Mock(side_effect=RuntimeError("boom"))
        self.assertEqual(self.tick(), "skipped")
        self.assertEqual(self.captures, [])

    def test_a_skip_run_asks_once_an_interval_logs_once_and_hides_the_old_description(self):
        self.assertEqual(self.tick(), "ok")
        self.assertIn("A code editor.", self.watcher.get_summary())
        self.kwin.open = [KEEPASS]
        with self.assertLogs("ScreenWatcher", "INFO") as logs:
            for _ in range(3):
                self.assertEqual(self.tick(), "skipped")
                for _ in range(5):
                    self.assertEqual(self.tick(1), "skipped")
        self.assertEqual(len(logs.output), 1)
        self.assertNotIn("keepass", logs.output[0].lower())
        self.assertEqual(len(self.kwin.scripts), 2 + 3)
        self.assertEqual(self.watcher.get_summary(), "Current screen description unavailable.")
        self.kwin.open = [KATE]
        self.assertEqual(self.tick(), "ok")
        self.assertNotIn("unavailable", self.watcher.get_summary())

    def test_a_run_blocked_only_after_each_capture_logs_once(self):
        def open_then_shoot():
            self.kwin.open = [KEEPASS]
            return _png(10)

        self.watcher._capture_and_encode_sync = open_then_shoot
        with self.assertLogs("ScreenWatcher", "INFO") as logs:
            for _ in range(3):
                self.kwin.open = [KATE]
                self.tick()
        self.assertEqual(len(logs.output), 1)

    def test_a_grant_revoked_during_the_check_takes_no_picture(self):
        self.watcher.privacy_check = lambda: screen_grant.end("revoked by the operator") and None
        self.assertEqual(self.tick(), "disabled")
        self.assertEqual(self.captures, [])


class Exclusions(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", "screen", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue() + err.getvalue()

    def test_the_defaults(self):
        from modules.perception import screen_exclusions
        self.assertEqual(screen_exclusions.effective_terms(),
                         ["keepassxc", "bitwarden", "1password", "kwallet", "seahorse", "signal", "telegram",
                          "element", "neochat", "pinentry", "polkit", "ksshaskpass"])

    def test_exclude_and_allow(self):
        from modules.perception import screen_exclusions
        self.assertEqual(self.ctl("exclude", "  Discord "), (0, "Excluded: discord\n"))
        self.assertEqual(self.ctl("allow", "Signal"), (0, "Allowed: signal\n"))
        terms = screen_exclusions.effective_terms()
        self.assertIn("discord", terms)
        self.assertNotIn("signal", terms)
        listed = self.ctl("exclusions")[1]
        self.assertIn("  keepassxc (default)\n", listed)
        self.assertIn("  discord\n", listed)
        self.assertIn("  signal (default, allowed: not excluded)\n", listed)
        self.ctl("exclude", "signal")
        self.ctl("allow", "discord")
        self.assertEqual(json.loads((self.root / "screen_exclusions.json").read_text()),
                         {"excluded": ["signal"], "allowed": ["discord"]})
        self.assertIn("signal", screen_exclusions.effective_terms())

    def test_bad_names_and_arguments_change_nothing(self):
        for argv in (("exclude", "   "), ("exclude", "a\x1bb"), ("allow", "a\nb"), ("allow", "\u202e"),
                     ("exclude",), ("status", "x")):
            with self.subTest(argv=argv):
                self.assertEqual(self.ctl(*argv)[0], 1)
        self.assertFalse((self.root / "screen_exclusions.json").exists())

    def test_an_unreadable_list_is_not_overwritten(self):
        self.root.mkdir()
        (self.root / "screen_exclusions.json").write_text("{not json")
        for argv in (("exclude", "x"), ("allow", "x"), ("exclusions",)):
            self.assertEqual(self.ctl(*argv)[0], 1)
        self.assertEqual((self.root / "screen_exclusions.json").read_text(), "{not json")

    def test_an_empty_list_needs_no_kwin(self):
        from modules.perception import screen_exclusions
        for term in screen_exclusions.DEFAULT_EXCLUDED:
            screen_exclusions.allow(term)
        with patch.object(screen_exclusions, "excluded_window_open") as check:
            self.assertIsNone(screen_exclusions.blocked())
        check.assert_not_called()

    def test_status_and_grant_say_captures_are_skipped(self):
        self.assertIn("Captures are skipped while an excluded application", self.ctl("status")[1])
        with patch("modules.system.notifications.send_notification", return_value="Notification sent."):
            self.assertIn("Captures are skipped while an excluded application", self.ctl("grant")[1])

    def test_no_model_tool_reaches_the_list(self):
        for path in ROOT.joinpath("modules", "tools").rglob("*.py"):
            with self.subTest(file=path.name):
                self.assertNotIn("screen_exclusions", path.read_text(encoding="utf-8"))

    def test_the_daemon_wires_the_check_in(self):
        tree = ast.parse((ROOT / "mainAgent.py").read_text(encoding="utf-8"))
        call = next(n for n in ast.walk(tree)
                    if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "ScreenWatcher")
        self.assertIn("privacy_check=screen_exclusions.blocked", ast.unparse(call))


class Script(unittest.TestCase):
    def test_minimized_docks_and_desktop_are_the_only_windows_ignored(self):
        script = windows.EXCLUDED_SCRIPT
        self.assertIn("!w.desktopWindow && !w.dock && w.minimized !== true", script)
        for filtered in ("specialWindow", "normalWindow", "currentDesktop", "caption"):
            self.assertNotIn(filtered, script)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_script_in_a_javascript_engine_prints_only_the_verdict(self):
        base = {"resourceClass": KEEPASS[0], "resourceName": KEEPASS[1], "caption": "vault",
                "minimized": False, "dock": False, "desktopWindow": False}
        cases = {"open": ({}, True), "dialog": ({"normalWindow": False}, True),
                 "minimized": ({"minimized": True}, False), "dock": ({"dock": True}, False),
                 "desktop": ({"desktopWindow": True}, False),
                 "name only": ({"resourceClass": "x"}, True), "class only": ({"resourceName": "x"}, True),
                 "other app": ({"resourceClass": "kate", "resourceName": "kate"}, False)}
        source = windows.EXCLUDED_SCRIPT.replace("EXCLUDED_TERMS", '["keepassxc"]').replace("MARKER", '"M "')
        for name, (change, excluded) in cases.items():
            with self.subTest(name):
                program = (f"const workspace = {{windowList: () => [{json.dumps(base | change)}]}};\n"
                           f"const print = console.log;\n{source}")
                out = subprocess.run(["node", "-e", program], capture_output=True, text=True,
                                     check=True, timeout=30).stdout
                self.assertEqual(out, f'M {{"excluded":{json.dumps(excluded)}}}\nM END\n')


if __name__ == "__main__":
    unittest.main()
