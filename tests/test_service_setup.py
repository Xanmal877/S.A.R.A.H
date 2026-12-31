"""`sarah_ctl.py service` (#118). Git is real, in a throwaway repository; systemctl, pip and the
journal are fakes, and the home directory is a temporary one."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from modules.setup import cli, system, unit

ROOT = Path(__file__).resolve().parents[1]
GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                          text=True, env={**os.environ, **GIT_ENV}, timeout=30).stdout.strip()


class Machine:
    """The fake side: a user service whose daemon writes a heartbeat unless the version is broken."""

    def __init__(self, checkout, home):
        self.checkout, self.home = checkout, home
        self.calls, self.said = [], []
        self.clock, self.active, self.is_enabled, self.session = 100.0, False, False, True
        self.answer, self.interrupt_at, self.pip_fails = "yes", None, False

    def run(self, argv, *, cwd=None, timeout=60):
        argv = [str(part) for part in argv]
        self.calls.append(argv)
        if self.interrupt_at and self.interrupt_at in " ".join(argv):
            self.interrupt_at = None
            raise KeyboardInterrupt
        if argv[0] == "git":
            done = subprocess.run(argv, capture_output=True, text=True, timeout=30,
                                  env={**os.environ, **GIT_ENV})
            return done.returncode, done.stdout + done.stderr
        if argv[0] == "systemctl":
            return self._systemctl(argv[2], argv)
        if argv[0] == "journalctl":
            return 0, "main.py: ImportError: broken"
        return self._python(argv)

    def _systemctl(self, verb, argv):
        if not self.session:
            return 1, "Failed to connect to bus: No medium found"
        if verb == "is-active":
            return (0, "active") if self.active else (3, "inactive")
        if verb == "is-enabled":
            return (0, "enabled") if self.is_enabled else (1, "disabled")
        if verb in ("enable", "disable"):
            self.is_enabled = verb == "enable"
        if verb == "stop" or "--now" in argv:
            self.active = False
        if verb == "restart":
            self._start()
        return 0, ""

    def _start(self):
        self.active = not (self.checkout / "broken").exists()
        if self.active:
            record = {"character": "sarah", "tick_boottime": self.clock}
            (self.home / ".sarah").mkdir(exist_ok=True)
            (self.home / ".sarah/heartbeat.json").write_text(json.dumps(record))

    def _python(self, argv):
        python = self.checkout / ".venv/bin/python"
        if argv[1:3] == ["-m", "venv"]:
            python.parent.mkdir(parents=True)
            python.write_text("#!/bin/sh\n")
            python.chmod(0o700)
        if "doctor" in argv:
            return 1, json.dumps({"groups": [{"findings": [
                {"level": "problem", "text": "The clock is wrong.", "fix": "set it"},
                {"level": "ok", "text": "Fine.", "fix": ""}]}]})
        if "freeze" in argv:
            return 0, "requests==1.0\n"
        if "install" in argv and self.pip_fails:
            self.pip_fails = False
            return 1, "ERROR: no matching distribution"
        return 0, ""

    def sleep(self, seconds):
        self.clock += seconds


class Service(unittest.TestCase):
    folder = "checkout"

    def setUp(self):
        top = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.upstream, self.home = top / "upstream", top / "home"
        self.checkout = top / self.folder
        self.upstream.mkdir()
        self.home.mkdir()
        (top / "proc").mkdir()
        shutil.copy(ROOT / "sarah.service", self.upstream)
        (self.upstream / "requirements.txt").write_text("requests==1.0\n")
        (self.upstream / ".gitignore").write_text(".venv/\n")
        git(self.upstream, "init", "-q", "-b", "dev")
        self.publish("first")
        git(top, "clone", "-q", str(self.upstream), str(self.checkout))
        self.machine = Machine(self.checkout, self.home)
        self.host = system.Host(
            checkout=self.checkout, user_home=self.home, run=self.machine.run,
            ask=lambda question: self.machine.answer, say=self.machine.said.append,
            sleep=self.machine.sleep, boottime=lambda: self.machine.clock, proc=top / "proc")

    def publish(self, name, **files):
        for path, text in {"main.py": f"# {name}\n", **files}.items():
            (self.upstream / path).write_text(text)
        git(self.upstream, "add", "-A")
        git(self.upstream, "commit", "-qm", name)
        return git(self.upstream, "rev-parse", "HEAD")

    def service(self, *words):
        parser = argparse.ArgumentParser()
        cli.add_service_commands(parser.add_subparsers())
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code = cli.command(parser.parse_args(["service", *words]), self.host)
        self.errors = errors.getvalue()
        return code

    def installed(self):
        self.assertEqual(self.service("install", "--yes"), 0, self.errors)
        return unit.path(self.host)

    def output(self):
        return "\n".join(map(str, self.machine.said))

    def head(self):
        return git(self.checkout, "rev-parse", "HEAD")

    def changes(self):
        """Every call that could change something."""
        reading = ("is-active", "is-enabled", "show-environment", "rev-parse", "status", "diff")
        return [call for call in self.machine.calls if not set(call) & set(reading)]


class Install(Service):
    def test_a_first_install(self):
        target = self.installed()
        text = target.read_text()
        self.assertIn(f"WorkingDirectory={self.checkout}\n", text)
        self.assertIn(f'ExecStart="{self.checkout}/.venv/bin/python" -u main.py\n', text)
        self.assertTrue(self.machine.active and self.machine.is_enabled)
        self.assertIn("problem: The clock is wrong.", self.output())
        self.assertNotIn("Fine.", self.output())
        pip = [call[3:] for call in self.machine.calls if call[1:4] == ["-m", "pip", "install"]]
        self.assertEqual(pip, [["install", "-r", "requirements.txt"]])
        self.assertFalse((self.home / ".sarah/state").exists())

    def test_voice_and_browser_add_their_files_and_are_remembered(self):
        self.assertEqual(self.service("install", "--voice", "--yes"), 0, self.errors)
        self.machine.calls.clear()
        self.assertEqual(self.service("install", "--browser", "--yes"), 0, self.errors)
        files = [call[-1] for call in self.machine.calls if call[1:4] == ["-m", "pip", "install"]]
        self.assertEqual(files, ["requirements.txt", "modules/setup/requirements-voice.txt",
                                 "modules/setup/requirements-browser.txt"])
        for name in files[1:]:
            self.assertTrue((ROOT / name).is_file())

    def test_without_yes_nothing_happens(self):
        self.machine.answer = "y"
        self.assertEqual(self.service("install"), 1)
        self.assertIn("Plan:", self.output())
        self.assertFalse((self.checkout / ".venv").exists())
        self.assertFalse(unit.path(self.host).exists())

    def test_she_never_comes_up(self):
        (self.checkout / "broken").write_text("")
        self.assertEqual(self.service("install", "--yes"), 1)
        self.assertIn("did not come up within 90 s", self.errors)
        self.assertIn("ImportError: broken", self.errors)
        self.assertIn("stopped and disabled", self.errors)
        self.assertFalse(self.machine.active or self.machine.is_enabled)

    def test_an_old_heartbeat_does_not_count(self):
        (self.home / ".sarah").mkdir()
        (self.home / ".sarah/heartbeat.json").write_text('{"character": "sarah", "tick_boottime": 1}')
        start, self.machine._start = self.machine._start, lambda: setattr(self.machine, "active", True)
        self.addCleanup(setattr, self.machine, "_start", start)
        self.assertEqual(self.service("install", "--yes"), 1)
        self.assertIn("no new heartbeat", self.errors)

    def test_a_different_unit_is_shown_and_kept(self):
        target = unit.path(self.host)
        target.parent.mkdir(parents=True)
        old = (ROOT / "sarah.service").read_text()
        target.write_text(old)
        self.installed()
        kept = list(target.parent.glob("sarah.service.before-*"))
        self.assertEqual([path.read_text() for path in kept], [old])
        self.assertIn("-WorkingDirectory=%h/Projects", self.output())

    def test_a_foreign_unit_is_left_alone(self):
        target = unit.path(self.host)
        target.parent.mkdir(parents=True)
        target.write_text("[Unit]\nDescription=Somebody else\n")
        self.assertEqual(self.service("install", "--yes"), 1)
        self.assertIn("not a S.A.R.A.H. unit", self.errors)
        self.assertEqual(self.service("remove", "--yes"), 1)
        self.assertIn("left alone", self.output())
        self.assertEqual(target.read_text(), "[Unit]\nDescription=Somebody else\n")

    def test_a_linked_unit_is_left_alone(self):
        target = unit.path(self.host)
        target.parent.mkdir(parents=True)
        other = self.home / "dotfiles.service"
        other.write_text("mine")
        target.symlink_to(other)
        self.assertEqual(self.service("install", "--yes"), 1)
        self.assertEqual(other.read_text(), "mine")

    def test_interrupted_and_repeated(self):
        self.machine.interrupt_at = "enable"
        self.assertEqual(self.service("install", "--yes"), 1)
        self.assertIn("Run the same command again", self.errors)
        self.installed()
        self.assertTrue(self.machine.active)
        self.assertEqual(list(unit.path(self.host).parent.glob("*.before-*")), [])

    def test_a_daemon_started_by_hand_is_refused(self):
        entry = self.host.proc / "42"
        entry.mkdir()
        (entry / "cmdline").write_bytes(b"python\0-u\0main.py\0")
        (entry / "cwd").symlink_to(self.checkout)
        self.assertEqual(self.service("install", "--yes"), 1)
        self.assertIn("outside the service", self.errors)

    def test_no_systemd_user_session(self):
        self.machine.session = False
        for action in ("install", "update", "back", "remove"):
            self.assertEqual(self.service(action, "--yes"), 1)
            self.assertIn("no systemd user session", self.errors)
        self.assertEqual(self.service("plan"), 0)
        self.assertIn("no systemd user session", self.output())
        self.assertFalse((self.checkout / ".venv").exists())

    def test_plan_changes_nothing(self):
        def tree():
            return sorted((str(path), path.lstat().st_mtime_ns)
                          for top in (self.home, self.checkout) for path in top.rglob("*"))
        for installed in (False, True):
            if installed:
                self.installed()
            before = tree()
            self.machine.calls.clear()
            self.assertEqual(self.service(), 0, self.errors)
            self.assertEqual(tree(), before)
            self.assertEqual(self.changes(), [])
        self.assertIn("unit: installed for this checkout", self.output())


class UpdateAndBack(Service):
    def setUp(self):
        super().setUp()
        self.installed()
        self.first = self.head()
        self.machine.calls.clear()
        self.machine.said.clear()

    def pip_installs(self):
        return [call[-1] for call in self.machine.calls if call[1:4] == ["-m", "pip", "install"]]

    def test_an_update_and_one_step_back(self):
        second = self.publish("second")
        self.assertEqual(self.service("update", "--yes"), 0, self.errors)
        self.assertEqual(self.head(), second)
        self.assertTrue(self.machine.active)
        self.assertEqual(self.pip_installs(), [])
        self.assertEqual(self.service("back", "--yes"), 0, self.errors)
        self.assertEqual(self.head(), self.first)
        self.assertTrue(self.machine.active)
        self.assertEqual(self.service("back", "--yes"), 1)
        self.assertIn("nothing to go back to", self.errors)

    def test_changed_requirements_are_installed_and_restored(self):
        self.publish("second", **{"requirements.txt": "requests==2.0\n"})
        self.assertEqual(self.service("update", "--yes"), 0, self.errors)
        self.assertEqual(self.pip_installs(), ["requirements.txt"])
        self.machine.calls.clear()
        self.assertEqual(self.service("back", "--yes"), 0, self.errors)
        self.assertTrue(self.pip_installs()[0].endswith("sarah-service-freeze.txt"))

    def test_an_update_that_breaks_rolls_back(self):
        self.publish("second", broken="")
        self.assertEqual(self.service("update", "--yes"), 1)
        self.assertEqual(self.head(), self.first)
        self.assertTrue(self.machine.active)
        self.assertIn("The earlier version is running again.", self.output())

    def test_a_failed_pip_rolls_back(self):
        self.publish("second", **{"requirements.txt": "requests==2.0\n"})
        self.machine.pip_fails = True
        self.assertEqual(self.service("update", "--yes"), 1)
        self.assertEqual(self.head(), self.first)
        self.assertTrue(self.machine.active)
        self.assertNotIn("stored data was already written", self.output())

    def test_newer_data_is_named_with_its_backup_and_not_restored(self):
        self.publish("second")
        self.assertEqual(self.service("update", "--yes"), 0, self.errors)
        state = self.home / ".sarah/state/sarah"
        state.mkdir(parents=True)
        (state / "goals.json").write_text("newer")
        made = self.home / ".sarah/backups/99991231T000000Z-before-upgrade"
        made.mkdir(parents=True)
        self.assertEqual(self.service("back", "--yes"), 0, self.errors)
        self.assertIn("already written by the newer version", self.output())
        self.assertIn(str(made), self.output())
        self.assertEqual((state / "goals.json").read_text(), "newer")

    def test_a_dirty_checkout_is_refused(self):
        self.publish("second")
        (self.checkout / "main.py").write_text("mine\n")
        for action in ("update", "back"):
            self.assertEqual(self.service(action, "--yes"), 1)
            self.assertIn("local changes", self.errors)
        self.assertEqual((self.checkout / "main.py").read_text(), "mine\n")
        self.assertTrue(self.machine.active)

    def test_a_branch_that_cannot_fast_forward_is_refused(self):
        self.publish("second")
        git(self.checkout, "commit", "-q", "--allow-empty", "-m", "mine")
        mine = self.head()
        self.assertEqual(self.service("update", "--yes"), 1)
        self.assertIn("cannot fast-forward", self.errors)
        self.assertEqual(self.head(), mine)
        self.assertNotIn(["systemctl", "--user", "stop", "sarah.service"], self.machine.calls)

    def test_a_stopped_service_is_not_started(self):
        self.machine.active = False
        second = self.publish("second")
        self.assertEqual(self.service("update", "--yes"), 0, self.errors)
        self.assertEqual(self.head(), second)
        self.assertFalse(self.machine.active)
        self.assertNotIn("restart", [word for call in self.machine.calls for word in call])

    def test_interrupted_after_the_pull_and_repeated(self):
        second = self.publish("second", **{"requirements.txt": "requests==2.0\n"})
        self.machine.interrupt_at = "pip install"
        self.assertEqual(self.service("update", "--yes"), 1)
        self.assertFalse(self.machine.active)
        self.assertEqual(self.service("update", "--yes"), 0, self.errors)
        self.assertEqual(self.head(), second)
        self.assertTrue(self.machine.active)
        self.assertEqual(self.service("back", "--yes"), 0, self.errors)
        self.assertEqual(self.head(), self.first)

    def test_back_interrupted_and_repeated(self):
        self.publish("second")
        self.assertEqual(self.service("update", "--yes"), 0, self.errors)
        self.machine.interrupt_at = "restart"
        self.assertEqual(self.service("back", "--yes"), 1)
        self.assertEqual(self.service("back", "--yes"), 0, self.errors)
        self.assertEqual(self.head(), self.first)
        self.assertTrue(self.machine.active)

    def test_up_to_date_leaves_her_running(self):
        self.assertEqual(self.service("update", "--yes"), 0, self.errors)
        self.assertIn("Already up to date", self.output())
        self.assertNotIn(["systemctl", "--user", "stop", "sarah.service"], self.machine.calls)

    def test_remove_keeps_her_data_and_the_checkout(self):
        self.assertEqual(self.service("remove", "--yes"), 0, self.errors)
        self.assertFalse(unit.path(self.host).exists())
        self.assertFalse(self.machine.active or self.machine.is_enabled)
        self.assertTrue((self.home / ".sarah/heartbeat.json").exists())
        self.assertIn(str(self.home / ".sarah"), self.output())
        self.assertEqual(self.service("remove", "--yes"), 0, self.errors)


class Paths(Service):
    folder = "My Sarah 100% %h here"

    def test_spaces_and_percent_signs(self):
        text = self.installed().read_text()
        self.assertTrue(unit.is_ours(self.host, text))
        self.assertIn("100%% %%h here", text)
        self.assertEqual(self.service("remove", "--yes"), 0, self.errors)

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze is not installed")
    def test_systemd_accepts_the_written_unit(self):
        target = self.installed()
        runtime = self.home / "runtime"
        runtime.mkdir()
        done = subprocess.run(
            ["systemd-analyze", "verify", "--user", "--man=no", str(target)], capture_output=True,
            text=True, timeout=60, env={"HOME": str(self.home), "XDG_RUNTIME_DIR": str(runtime),
                                        "PATH": "/usr/bin:/bin"})
        ours = [line for line in done.stderr.splitlines() if "sarah.service" in line]
        self.assertEqual((done.returncode, ours), (0, []), done.stderr)


if __name__ == "__main__":
    unittest.main()
