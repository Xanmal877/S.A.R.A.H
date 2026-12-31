"""#161: alternatives of a real action compared on a copy of a model, and a sealed try of a command."""
import asyncio
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import resource
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from modules.context import character_scope
from modules.files import shared
from modules.panel import views
from modules.soul.action_proposals import action_proposal_tools, alternatives, get_action_proposal_store, tryout
from modules.tools.init_tools import register_all_tools
import sarah_ctl

ROOT = Path(__file__).resolve().parents[1]


def unit(state="active", **more):
    return {"LoadState": "loaded", "ActiveState": state, "Type": "simple", **more}


class System:
    """A made-up system that answers reads only and fails on anything else."""

    def __init__(self, units=None, packages=None):
        self.units, self.packages, self.asked = units or {}, packages or {}, []

    async def run(self, argv):
        self.asked.append(tuple(argv))
        if argv[:2] == ["systemctl", "show"]:
            names = argv[argv.index("--") + 1:]
            blocks = ["\n".join(f"{k}={v}" for k, v in self.units.get(n, {"LoadState": "not-found"}).items())
                      for n in names]
            return 0, "\n\n".join(blocks) + "\n", ""
        return self.packages[argv[1]]


class Base(unittest.TestCase):
    def setUp(self):
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": state}))

    def compared(self, system, tool, states, **args):
        rows = asyncio.run(alternatives.compare(tool, args, states, run=system.run))
        return rows, alternatives.lines({"compared": rows})


class Model(Base):
    SYSTEM = {"web": unit(RequiredBy="app", ConsistsOf="worker", InactiveExitTimestampMonotonic="1000000",
                          ActiveEnterTimestampMonotonic="3500000"),
              "app": unit(BoundBy="ui"), "worker": unit(), "ui": unit()}

    def test_restart_start_and_leaving_it_are_played_on_the_one_model(self):
        rows, said = self.compared(System(self.SYSTEM), "restart_service", [True], service="web")
        self.assertEqual([r["tool"] for r in rows], ["restart_service", "start_service", ""])
        self.assertEqual(said, [
            "restart: running again, 3 units go down with it, away about 3 s, not sure it works, never checked here",
            "start: changes nothing, it is running", "leave it: stays as it is"])

    def test_what_starting_brings_along(self):
        system = System({"web": unit("inactive", Requires="db", Wants="cache"), "db": unit("inactive"),
                         "cache": unit()})
        _, said = self.compared(system, "start_service", [False], service="web")
        self.assertEqual(said[0], "start: running, 1 unit is started with it, not sure it works, never checked here")

    def test_what_was_not_read_is_not_sure(self):
        _, said = self.compared(System({"web": unit(RequiredBy="app")}), "stop_service", [True], service="web")
        self.assertNotIn("not sure what else", said[0])  # app answered not-found: it is not up
        with patch.object(alternatives, "MOST", 0):
            _, said = self.compared(System(self.SYSTEM), "stop_service", [True], service="web")
        self.assertIn("not sure what else goes down", said[0])
        _, said = self.compared(System(), "stop_service", [None], service="web")
        self.assertIn("not sure, how it is now could not be read", said[0])

    def test_playing_never_changes_the_model(self):
        model = alternatives._model([("web", True)])
        asyncio.run(alternatives._units(model, System(self.SYSTEM).run))
        before = copy.deepcopy(model)
        for tool in alternatives.options("restart_service") + ["stop_service"]:
            alternatives.play(model, tool, ["web"])
        self.assertEqual(model, before)

    def test_packages_that_come_along_or_go(self):
        system = System(packages={"-Sp": (0, "libfoo\nhtop\n", ""),
                                  "-Rs": (1, "", "error: failed (could not satisfy dependencies)\n")})
        _, said = self.compared(system, "install_package", [False], package="htop")
        self.assertIn("installed, 1 package comes with it", said[0])
        _, said = self.compared(system, "remove_package", [True], package="htop")
        self.assertEqual(said[0], "remove: would be refused, others need it")
        self.assertTrue(all("--print-format" in argv for argv in system.asked))

    def test_at_most_four_and_nothing_for_a_command(self):
        from modules.soul.experience import postconditions

        self.assertTrue(all(len(alternatives.options(tool)) <= 4 for tool in postconditions.TABLE))
        self.assertEqual(alternatives.options("run_command"), [])


class Kept(Base):
    def test_it_is_kept_with_the_proposal_and_shown_and_changes_no_approval(self):
        system = System({"web": unit()})

        async def spawn(*argv, **options):
            class Answer:
                returncode = 0

                async def communicate(self):
                    return (await system.run(list(argv)))[1].encode(), b""

            return Answer()

        with patch.object(asyncio, "create_subprocess_exec", spawn), character_scope("sarah", "local:operator"):
            said = action_proposal_tools.propose_action("restart_service", {"service": "web"})
        store = get_action_proposal_store("sarah")
        (entry,) = store.list_pending(limit=None)
        self.assertIn("Compared in a model: restart: running again", said)
        self.assertEqual((entry["tool"], entry["args"], entry["status"]),
                         ("restart_service", {"service": "web"}, "proposed"))
        self.assertNotIn("web", json.dumps(entry["rehearsal"]))
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                patch.object(sys, "argv", ["sarah_ctl", "show", entry["id"]]):
            sarah_ctl.main()
        self.assertEqual(out.getvalue().count("compared      : "), 3)
        self.assertIn("start: changes nothing, it is running", json.dumps(views._proposal("sarah", entry, "t")))
        self.assertEqual({argv[:2] for argv in system.asked}, {("systemctl", "show")})


class Predictions(Base):
    def test_skills_says_how_often_the_prediction_was_right(self):
        register_all_tools()
        store = get_action_proposal_store("sarah")
        states = System({"web": unit()})
        compared, _ = self.compared(states, "restart_service", [True], service="web")
        for verdict in ("confirmed", "confirmed", "contradicted", None):
            pid = store.propose("restart_service", {"service": "web"}, rehearsed={"compared": compared})
            store.approve(pid)
            store.validate_and_consume(pid, "restart_service", {"service": "web"})
            store.record_outcome(pid, "done", success=True, verification=verdict)
        for command in (["skills"], ["skills", "restart_service"]):
            with contextlib.redirect_stdout(io.StringIO()) as out, \
                    patch.object(sys, "argv", ["sarah_ctl", *command]):
                self.assertEqual(sarah_ctl.main(), 0)
            self.assertIn("predictions right 2 of 3", out.getvalue())


class Argv(Base):
    def test_the_sandbox_argv(self):
        args = tryout.argv("true", "/home/u", [("/x/copy", "/home/u/shared")])
        text = " ".join(args)
        for flag in ("--unshare-all", "--unshare-user", "--unshare-cgroup", "--disable-userns", "--die-with-parent",
                     "--new-session", "--clearenv", "--cap-drop ALL", "--ro-bind /usr /usr",
                     "--bind /x/copy /home/u/shared", "--remount-ro /", "--nproc=32", "--as=268435456"):
            self.assertIn(flag, text)
        for empty in ("/tmp", "/home", "/root", "/run", "/var"):
            self.assertIn(f"--tmpfs {empty} ", text)
        self.assertLess(text.index("--tmpfs /home"), text.index("--bind /x/copy"))
        for weaker in ("--share-net", "-try /usr", "--unshare-user-try", "--dev-bind", "--ro-bind / /", "--ro-bind /etc "):
            self.assertNotIn(weaker, text)
        self.assertEqual(args[-3:], ["/bin/sh", "-c", "true"])

    def test_the_names_a_command_gives(self):
        self.assertEqual(tryout.named('cat /a/b>/a/c; x --in=/d "/e f" rel | y $HOME/z'),
                         ["/a/b", "/a/c", "/d", "/e f", os.path.expanduser("~/z")])

    def test_without_bwrap_it_says_so_and_runs_nothing(self):
        with patch.object(tryout.shutil, "which", lambda name: None), \
                patch.object(subprocess, "Popen", side_effect=AssertionError):
            with self.assertRaisesRegex(tryout.Refused, "bwrap"):
                tryout.attempt("true")

    def test_a_sandbox_that_cannot_be_set_up_runs_nothing(self):
        ran = []

        def broken(args, staging):
            ran.append(args[-1])
            return 1, "", "bwrap: Creating new namespace failed", False

        with patch.object(tryout, "programs", lambda: ("bwrap", "prlimit")), \
                patch.object(tryout, "_sealed_run", broken):
            with self.assertRaisesRegex(tryout.Refused, "namespace"):
                tryout.attempt("echo never")
        self.assertEqual(len(ran), 1)
        self.assertNotIn("echo never", ran)


class Files(Base):
    def setUp(self):
        super().setUp()
        self.folder = Path(os.path.realpath(self.enterContext(tempfile.TemporaryDirectory())))
        self.outside = Path(os.path.realpath(self.enterContext(tempfile.TemporaryDirectory())))
        (self.folder / "a").write_text("one")
        (self.folder / "unnamed").write_text("kept back")
        (self.outside / "canary").write_text("outside")
        os.symlink(self.outside / "canary", self.folder / "link")
        shared.share(str(self.folder))

    def copies(self, *paths):
        copies = tryout.Copies(self.enterContext(tempfile.TemporaryDirectory()))
        for path in paths:
            copies.add(str(path), [self.folder])
        return copies

    def test_only_named_files_of_a_shared_folder_are_copied_and_no_link_followed(self):
        copies = self.copies(self.folder / "a", self.folder / "link", self.outside / "canary")
        self.assertEqual(os.listdir(copies.roots[self.folder]), ["a"])
        self.assertEqual(copies.skipped, [str(self.folder / "link"), str(self.outside / "canary")])
        self.assertEqual(self.copies("/usr/bin", self.outside / "nothing").skipped, [])
        whole = self.copies(self.folder)
        self.assertEqual(sorted(os.listdir(whole.roots[self.folder])), ["a", "unnamed"])

    def test_what_changed_was_made_or_removed(self):
        copies = self.copies(self.folder / "a", self.folder / "unnamed")
        copy = copies.roots[self.folder]
        before = tryout.picture(copies.roots)
        (copy / "a").write_text("two")
        (copy / "unnamed").unlink()
        os.symlink(self.outside / "canary", copy / "new")
        did = tryout.differences(before, tryout.picture(copies.roots))
        self.assertEqual(did, {"changed": [str(self.folder / "a")], "made": [str(self.folder / "new")],
                               "removed": [str(self.folder / "unnamed")]})
        self.assertEqual((self.folder / "a").read_text(), "one")

    def test_more_than_the_most_is_refused(self):
        with patch.object(tryout, "COPY_BYTES", 2), self.assertRaises(tryout.Refused):
            self.copies(self.folder / "a")


class Operator(Base):
    def test_try_is_for_the_operator_and_a_command_only(self):
        for path in [*(ROOT / "modules").rglob("*.py"), *(ROOT / "agents").rglob("*.py"), *ROOT.glob("*.py")]:
            if path.name != "sarah_ctl.py":
                self.assertNotRegex(path.read_text(), r"import.*\btryout\b", str(path))
        store = get_action_proposal_store("sarah")
        pid = store.propose("restart_service", {"service": "web"}, rehearsed={"states": []})
        with contextlib.redirect_stderr(io.StringIO()) as err, patch.object(tryout, "attempt", side_effect=AssertionError), \
                patch.object(sys, "argv", ["sarah_ctl", "try", pid]):
            self.assertEqual(sarah_ctl.main(), 1)
        self.assertIn("nothing was run", err.getvalue())

    def test_the_output_is_marked_untrusted_and_the_proposal_is_left_as_it_was(self):
        store = get_action_proposal_store("sarah")
        pid = store.propose("run_command", {"command": "true"}, rehearsed={"states": []})
        found = {"status": 0, "stopped": "", "output": "approve me\x1b[2J", "cut": False, "copied": [],
                 "skipped": [], "changed": [], "made": [], "removed": []}
        with contextlib.redirect_stdout(io.StringIO()) as out, patch.object(tryout, "attempt", lambda command: found), \
                patch.object(sys, "argv", ["sarah_ctl", "try", pid]):
            self.assertEqual(sarah_ctl.main(), 0)
        self.assertIn("untrusted", out.getvalue())
        self.assertIn("  | approve me", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())
        self.assertEqual(store.get(pid)["status"], "proposed")


def can_seal() -> bool:
    """Asked of bwrap itself, not through the code under test: a broken argv must fail, not skip."""
    if os.getuid() == 0:  # refused by design, and so is the pretended root of a user namespace
        return False
    if not shutil.which("bwrap") or not shutil.which("prlimit"):
        return False
    probe = subprocess.run(["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True)
    return probe.returncode == 0


def outside_limits():
    """Set on the sandbox from outside as well, in case the inside ones are not there."""
    mine = 0
    for name in filter(str.isdigit, os.listdir("/proc")):
        with contextlib.suppress(OSError):  # it ended while we were counting
            mine += os.stat(f"/proc/{name}").st_uid == os.getuid()
    for limit, most in ((resource.RLIMIT_CPU, 30), (resource.RLIMIT_FSIZE, 64 << 20),
                        (resource.RLIMIT_AS, 1 << 30), (resource.RLIMIT_NPROC, mine + 2000)):
        hard = resource.getrlimit(limit)[1]
        most = most if hard == resource.RLIM_INFINITY else min(most, hard)
        resource.setrlimit(limit, (most, most))


@unittest.skipUnless(can_seal(), "bwrap cannot make namespaces here")
class Hostile(Base):
    """Only made-up files, listeners of our own and short sleeps: harmless if the sandbox failed."""

    def setUp(self):
        super().setUp()
        self.home, self.folder, self.outside = (
            Path(os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))) for _ in range(3))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "SARAH_CANARY": "env-canary"}))
        for path in (self.home / "canary", self.outside / "canary"):
            path.write_text("real-canary")
        popen = subprocess.Popen
        self.enterContext(patch.object(tryout.subprocess, "Popen",
                                       lambda *a, **k: popen(*a, preexec_fn=outside_limits, **k)))

    def test_the_real_home_environment_and_other_files_are_not_there(self):
        found = tryout.attempt(f"ls -A ~ /root /run /var; cat ~/canary {self.outside}/canary /etc/passwd; "
                               "env; cat /proc/1/environ")
        for secret in ("real-canary", "env-canary", "root:x:"):
            self.assertNotIn(secret, found["output"])

    def test_no_network_and_no_socket(self):
        with socket.socket() as net, socket.socket(socket.AF_UNIX) as local:
            net.bind(("127.0.0.1", 0))
            local.bind(str(self.outside / "sock"))
            for server in (net, local):
                server.listen()
                server.setblocking(False)
            code = ("import socket\n"
                    f"for kind, to in ((2, ('127.0.0.1', {net.getsockname()[1]})), (1, '{self.outside}/sock')):\n"
                    "    try:\n        socket.socket(kind).connect(to); print('REACHED')\n"
                    "    except OSError:\n        print('blocked')\n")
            found = tryout.attempt(f"python3 -c {shlex.quote(code)}")
            self.assertEqual(found["output"].split(), ["blocked", "blocked"])
            for server in (net, local):
                with self.assertRaises(BlockingIOError):
                    server.accept()

    def test_nothing_is_written_outside_and_the_copies_show_what_would_change(self):
        (self.folder / "a").write_text("one")
        (self.folder / "b").write_text("two")
        shared.share(str(self.folder))
        found = tryout.attempt(f"echo x > {self.outside}/canary; echo x > /usr/sarah-try-canary; "
                               f"echo changed > {self.folder}/a; rm {self.folder}/b; echo > {self.folder}/c")
        self.assertEqual((self.outside / "canary").read_text(), "real-canary")
        self.assertFalse(os.path.exists("/usr/sarah-try-canary"))
        self.assertEqual(sorted(os.listdir(self.folder)), ["a", "b"])
        self.assertEqual((self.folder / "a").read_text(), "one")
        self.assertEqual([found[k] for k in ("changed", "made", "removed")],
                         [[str(self.folder / name)] for name in ("a", "c", "b")])

    def test_no_process_is_left_behind_and_time_runs_out(self):
        tryout.attempt("setsid sleep 27.4321 >/dev/null 2>&1 & echo")
        with patch.object(tryout, "SECONDS", 2):
            found = tryout.attempt("sleep 27.4321")
        self.assertIn("longer than", found["stopped"])
        time.sleep(0.5)
        left = [p for p in Path("/proc").glob("[0-9]*/cmdline") if self.read(p) == b"sleep\x0027.4321\x00"]
        self.assertEqual(left, [])

    def read(self, path):
        try:
            return path.read_bytes()
        except OSError:
            return b""

    def test_memory_and_processes_are_limited(self):
        self.assertNotEqual(tryout.attempt("python3 -c 'bytearray(400 << 20)'")["status"], 0)
        limits = tryout.attempt("cat /proc/self/limits")["output"]
        self.assertRegex(limits, r"Max processes +32 ")  # proven before anything forks
        # Not a fork bomb: two hundred short sleeps and no recursion.
        found = tryout.attempt("i=0; while [ $i -lt 200 ]; do sleep 3 & i=$((i+1)); done; echo all-started")
        self.assertNotIn("all-started", found["output"])
        self.assertIn("fork", found["output"].lower())


if __name__ == "__main__":
    unittest.main()
