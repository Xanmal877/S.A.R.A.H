"""#161: alternatives of a real action compared on a copy of a model, and a sealed try of a command."""
import asyncio
import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from modules.context import character_scope
from modules.panel import views
from modules.soul.action_proposals import action_proposal_tools, alternatives, get_action_proposal_store
import sarah_ctl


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


if __name__ == "__main__":
    unittest.main()
