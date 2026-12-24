import json
import os
import subprocess
import unittest
from unittest.mock import patch

from modules.system import windows

WMCTRL_LINE = "0x01 0 42 host firefox.Firefox Title"
RECORD = {"resourceClass": "org.kde.kate", "pid": 77,
          "desktop": ["Desktop 1", "Desktop 2"], "active": True}


class Done:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


class Fake:
    """Stands in for subprocess.run; `fail` maps a step name to a result or exception."""

    def __init__(self, records=(RECORD,), fail=None, prefix="js: ", end=True):
        self.records, self.fail, self.prefix, self.end = records, fail or {}, prefix, end
        self.calls, self.script, self.script_path, self.marker = [], None, None, None

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        step = self._step(argv)
        if step == "loadScript":
            self.script_path = argv[-2]
            with open(self.script_path, encoding="utf-8") as handle:
                self.script = handle.read()
            self.mode = os.stat(self.script_path).st_mode & 0o777
            self.marker = json.loads(self.script.split("print(")[1].split(" + ")[0])
        if step in self.fail:
            failure = self.fail[step]
            if isinstance(failure, BaseException):
                raise failure
            return failure
        if step == "wmctrl":
            return Done(WMCTRL_LINE + "\n")
        if step == "loadScript":
            return Done("(3,)\n")
        if step == "journalctl":
            return Done(self._journal())
        return Done("()\n")

    @staticmethod
    def _step(argv):
        return argv[argv.index("--method") + 1].rsplit(".", 1)[1] if argv[0] == "gdbus" else argv[0]

    def _journal(self):
        lines = [f"unrelated {self.marker}{{}}", "kwin_wayland: noise"]
        for record in self.records:
            text = record if isinstance(record, str) else json.dumps(record)
            lines.append(f"{self.prefix}{self.marker}{text}")
        if self.end:
            lines.append(f"{self.prefix}{self.marker}END")
        return "\n".join(lines) + "\n"

    def steps(self):
        return [self._step(argv) for argv, _ in self.calls]


class KWinWindowTests(unittest.TestCase):
    def run_list(self, fake, env=None, missing=()):
        env = {"WAYLAND_DISPLAY": "wayland-0"} if env is None else env
        with patch.dict(os.environ, env, clear=True), \
                patch.object(windows, "KWIN_WAIT_SECONDS", 0), \
                patch.object(windows.shutil, "which",
                             side_effect=lambda n: None if n in missing else f"/usr/bin/{n}"), \
                patch.object(windows.subprocess, "run", fake):
            return windows.list_windows()

    def assert_cleaned(self, fake):
        self.assertIn("unloadScript", fake.steps())
        self.assertFalse(os.path.exists(fake.script_path))

    def assert_fallback(self, out):
        self.assertTrue(out.startswith(windows.XWAYLAND_ONLY), out)
        self.assertIn(WMCTRL_LINE, out)
        self.assertEqual(out.count("KWin window listing unavailable: "), 1)

    def test_success_parses_only_marker_lines(self):
        for prefix in ("js: ", ""):
            fake = Fake(prefix=prefix)
            out = self.run_list(fake)
            self.assertEqual(out, windows.KWIN_HEADER + "\norg.kde.kate pid=77 "
                             "desktop=Desktop 1, Desktop 2 [active]")
            self.assertNotIn("caption", fake.script)
            self.assertEqual(fake.steps(), ["loadScript", "run", "journalctl", "stop", "unloadScript"])
            self.assert_cleaned(fake)

    def test_session_type_alone_selects_kwin_and_empty_list_is_success(self):
        out = self.run_list(Fake(records=()), env={"XDG_SESSION_TYPE": "wayland"})
        self.assertEqual(out, windows.KWIN_HEADER + "\nnone")

    def test_script_and_commands(self):
        fake = Fake()
        self.run_list(fake)
        self.assertIn(fake.marker, fake.script)
        self.assertIn("workspace.windowList()", fake.script)
        self.assertIn("w.specialWindow || !w.normalWindow) continue", fake.script)
        self.assertEqual(fake.mode, 0o600)
        for argv, kwargs in fake.calls:
            self.assertIsInstance(argv, list)
            self.assertNotIn("shell", kwargs)
            self.assertTrue(0 < kwargs["timeout"] <= 5)
            self.assertTrue(kwargs["capture_output"])

    def test_unloaded_and_removed_when_run_fails(self):
        fake = Fake(fail={"run": Done(returncode=1, stderr="secret detail")})
        out = self.run_list(fake)
        self.assert_fallback(out)
        self.assertNotIn("secret detail", out)
        self.assertIn("stop", fake.steps())
        self.assert_cleaned(fake)

    def test_each_failure_falls_back_and_cleans_up(self):
        timeout = subprocess.TimeoutExpired("gdbus", 5)
        cases = {
            "load error": Fake(fail={"loadScript": Done(returncode=1)}),
            "load rejected": Fake(fail={"loadScript": Done("(-1,)\n")}),
            "load timeout": Fake(fail={"loadScript": timeout}),
            "run timeout": Fake(fail={"run": timeout}),
            "no journalctl": Fake(fail={"journalctl": FileNotFoundError()}),
            "no marker lines": Fake(fail={"journalctl": Done("noise\n")}),
            "truncated output": Fake(end=False),
            "bad json": Fake(records=("{not json",)),
            "wrong shape": Fake(records=("[1]",)),
            "unexpected": Fake(fail={"run": RuntimeError("boom")}),
        }
        for name, fake in cases.items():
            with self.subTest(name):
                self.assert_fallback(self.run_list(fake))
                self.assert_cleaned(fake)

    def test_cleanup_failure_keeps_the_listing(self):
        fake = Fake(fail={"stop": Done(returncode=1), "unloadScript": Done(returncode=1)})
        self.assertTrue(self.run_list(fake).startswith(windows.KWIN_HEADER))
        self.assert_cleaned(fake)

    def test_missing_gdbus_falls_back(self):
        fake = Fake()
        self.assert_fallback(self.run_list(fake, missing=("gdbus",)))
        self.assertEqual(fake.steps(), ["wmctrl"])

    def test_without_wayland_kwin_is_not_touched(self):
        fake = Fake()
        out = self.run_list(fake, env={})
        self.assertEqual(out, f"{windows.XWAYLAND_ONLY}\n{WMCTRL_LINE}")
        self.assertEqual(fake.steps(), ["wmctrl"])


if __name__ == "__main__":
    unittest.main()
