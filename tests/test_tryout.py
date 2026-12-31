"""#161: alternatives of a real action compared on a copy of a model, and a sealed try of a command."""
import asyncio
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.context import character_scope
from modules.files import shared
from modules.panel import views
from modules.soul.action_proposals import action_proposal_tools, alternatives, get_action_proposal_store, tryout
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
        self.assertEqual(copies.skipped, [str(self.folder / "link")])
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


if __name__ == "__main__":
    unittest.main()
