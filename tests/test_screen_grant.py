"""#14: the screen is captured only while the operator's grant lasts. Before,
starting the daemon with a local model was enough to capture every minute.
Fakes stand in for spectacle and the vision model; nothing is captured."""
import ast
import asyncio
import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import sarah_ctl
from modules.perception import screen_grant
from modules.perception.screen_watcher import ScreenWatcher
from modules.reflection.scheduler import ReflectionScheduler

ROOT = Path(__file__).resolve().parents[1]


def _png(shade):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 36), (shade, shade, shade)).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


class ScreenGrant(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".sarah"
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.notices = []
        self.enterContext(patch("modules.system.notifications.send_notification",
                                side_effect=lambda title, text: self.notices.append(text) or "Notification sent."))
        self.vision = Mock(is_local=True, describe_image=AsyncMock(return_value="A code editor."))
        self.watcher = ScreenWatcher(self.vision, interval=0, consent=screen_grant.active)
        self.captures = []
        self.frame = iter([_png(10), _png(200), _png(90)])
        self.watcher._capture_and_encode_sync = lambda: self.captures.append(1) or next(self.frame)

    def capture(self):
        return asyncio.run(self.watcher.maybe_capture())

    def test_no_grant_no_capture_and_status_is_disabled(self):
        self.assertFalse(self.capture())
        self.assertEqual(self.captures, [])
        scheduler = ReflectionScheduler(perception_fn=AsyncMock(return_value="disabled"),
                                        reflection_fn=AsyncMock(return_value=True),
                                        perception_interval_s=0, reflection_interval_s=3600)
        asyncio.run(scheduler._run_perception())
        self.assertEqual(scheduler.get_diagnostics()["perception_status"], "disabled")

    def test_a_grant_allows_capture_until_it_expires(self):
        until = screen_grant.grant(2)
        self.assertTrue(self.capture())
        self.assertEqual((len(self.captures), self.vision.describe_image.await_count), (1, 1))
        self.assertEqual(self.notices, [f"Sarah may look at your screen until {until:%H:%M}. "
                                        "To stop: sarah_ctl.py screen revoke"])
        with patch("modules.perception.screen_grant.datetime") as clock:
            clock.now.return_value = until + timedelta(seconds=1)
            clock.fromisoformat = datetime.fromisoformat
            self.assertFalse(self.capture())
        self.assertEqual(len(self.captures), 1)
        self.assertFalse((self.root / "screen_grant.json").exists())
        self.assertEqual(self.notices[-1], "Sarah no longer looks at your screen (the grant expired).")
        self.assertFalse(self.capture())
        self.assertEqual(len(self.notices), 2)

    def test_revoking_during_a_capture_stops_the_description(self):
        screen_grant.grant(1)

        def capture_then_revoke():
            self.captures.append(1)
            screen_grant.end("revoked by the operator")
            return _png(30)

        self.watcher._capture_and_encode_sync = capture_then_revoke
        self.assertFalse(self.capture())
        self.vision.describe_image.assert_not_awaited()
        self.assertFalse(self.watcher.granted)

    def test_an_unreadable_grant_captures_nothing(self):
        for text in ("{not json", json.dumps({"expires_at": "soon"}), json.dumps([1])):
            with self.subTest(text=text):
                self.root.mkdir(exist_ok=True)
                (self.root / "screen_grant.json").write_text(text)
                self.assertFalse(self.capture())
        self.assertEqual(self.captures, [])

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return sarah_ctl.main(), out.getvalue() + err.getvalue()

    def test_the_operator_commands(self):
        self.assertIn("screen: no grant, nothing is captured", self.ctl("screen", "status")[1])
        for hours in ("0", "25"):
            code, out = self.ctl("screen", "grant", "--hours", hours)
            self.assertEqual(code, 1)
            self.assertIn("Not granted: a grant lasts 1 to 24 hours", out)
        code, out = self.ctl("screen", "grant", "--hours", "3")
        self.assertEqual(code, 0)
        self.assertIn("Screen capture granted until", out)
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        status = self.ctl("status")[1]
        self.assertRegex(status, r"\nscreen: granted until \d{4}-\d\d-\d\d \d\d:\d\d")
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.root.rglob("*")}, before)
        self.assertEqual(self.ctl("screen", "revoke")[1], "Screen grant revoked.\n")
        self.assertEqual(self.ctl("screen", "revoke")[1], "There was no screen grant.\n")
        self.assertEqual(len(self.notices), 2)

    def test_the_daemon_watcher_asks_the_grant(self):
        from mainAgent import SarahStateMachine
        machine = SarahStateMachine.__new__(SarahStateMachine)
        source = ast.unparse(next(n for n in ast.walk(ast.parse((ROOT / "mainAgent.py").read_text(encoding="utf-8")))
                                  if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "ScreenWatcher"))
        self.assertIn("consent=screen_grant.active", source)
        machine.screen_watcher = ScreenWatcher(self.vision, interval=0, consent=screen_grant.active)
        machine.reflection_scheduler, machine.llm_client = None, Mock(is_local=True)
        machine._setup_scheduler()
        asyncio.run(machine.reflection_scheduler._run_perception())
        self.assertEqual(machine.reflection_scheduler.get_diagnostics()["perception_status"], "disabled")
        self.assertEqual(self.captures, [])

    def test_no_model_tool_reaches_the_grant(self):
        for path in ROOT.joinpath("modules").rglob("*.py"):
            if path.name == "screen_grant.py":
                continue
            names = {getattr(n, "attr", None) for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))}
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertTrue({"grant", "end"}.isdisjoint(names) or "screen_grant" not in path.read_text(),
                                "only sarah_ctl may create or end a screen grant")


if __name__ == "__main__":
    unittest.main()
