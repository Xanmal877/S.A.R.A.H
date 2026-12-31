"""#89: a model-chosen service or package name is always an operand, never an
option of systemctl or pacman. Nothing is executed."""
import argparse
import asyncio
import contextlib
import io
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import sarah_ctl
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.experience import postconditions
from modules.system import packages, services
from modules.system.shell import shell

HOSTILE = "nginx --now --config=/tmp/x"


class NamesAreOperands(unittest.TestCase):
    def test_every_name_follows_the_end_of_options(self):
        manager = services.service_manager
        calls = [(services.service_status, "status"), (services.start_service, "start"),
                 (services.stop_service, "stop"), (services.restart_service, "restart"),
                 (manager.enable, "enable"), (manager.disable, "disable"),
                 (packages.install_package, "-S"), (packages.remove_package, "-Rs"),
                 (packages.search_packages, "-Ss")]
        for call, verb in calls:
            with self.subTest(verb=verb), patch.object(shell, "run_argv", return_value="ok") as run:
                call(HOSTILE)
                argv = run.call_args.args[0]
                self.assertEqual(argv[1], verb)
                self.assertEqual(argv[-4:], ["--", *HOSTILE.split()])


class OperatorRun(unittest.TestCase):
    def test_a_run_without_effect_is_not_called_a_success(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        for verdict, word in (("contradicted", "NO EFFECT"), ("confirmed", "success"), (None, "success")):
            with self.subTest(verdict=verdict):
                store = ActionProposalStore("sarah")
                pid = store.propose("start_service", {"service": "nginx"})
                store.approve(pid)
                out = io.StringIO()
                with patch.object(sarah_ctl, "register_all_tools"), contextlib.redirect_stdout(out), \
                        patch.object(sarah_ctl.executor, "execute", AsyncMock(return_value="ok")), \
                        patch.object(postconditions, "check", AsyncMock(return_value=verdict)):
                    asyncio.run(sarah_ctl._run(argparse.Namespace(character="sarah", proposal_id=pid)))
                self.assertIn(f"(start_service) - {word}.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
