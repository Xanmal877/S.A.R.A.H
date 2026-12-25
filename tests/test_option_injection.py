"""Paths and names the model chooses are never read as options. rsync reads
options anywhere on its command line, so a pulled file's local path such as
`--rsh=sh -c '...'` ran a command on this machine (the call needs approval,
but the operator would have to spot it); docker read a container name such as
`--follow` as a flag. Real rsync runs here with a fake ssh that fails."""
import asyncio
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.system import containers, remote_files


@unittest.skipUnless(shutil.which("rsync"), "needs rsync")
class RsyncPaths(unittest.TestCase):
    def test_a_local_path_is_never_an_rsync_option(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        marker = home / "ran"
        ssh = home / "bin" / "ssh"
        ssh.parent.mkdir()
        ssh.write_text("#!/bin/sh\nexit 255\n")
        ssh.chmod(ssh.stat().st_mode | stat.S_IXUSR)
        self.enterContext(patch.dict(os.environ, PATH=f"{ssh.parent}:{os.environ['PATH']}"))
        self.enterContext(patch.object(remote_files.peer_registry, "known_hosts", return_value={"10.0.0.9"}))
        planted = f"--rsh=sh -c 'touch {marker}' x"
        result = asyncio.run(remote_files.pull_file_from_peer("10.0.0.9", "/etc/hostname", planted))
        self.assertTrue(result.startswith("Error"), result)
        self.assertFalse(marker.exists())


class ContainerNames(unittest.TestCase):
    def test_a_name_is_never_a_docker_flag(self):
        with patch.object(containers, "_binary", return_value="docker"), \
                patch.object(containers.subprocess, "run") as run:
            run.return_value.returncode, run.return_value.stdout, run.return_value.stderr = 0, "", ""
            for call in (lambda: containers.container_logs("--follow", 5), lambda: containers.start_container("-a"),
                         lambda: containers.stop_container("-t"), lambda: containers.restart_container("--help")):
                call()
        for argv in (c.args[0] for c in run.call_args_list):
            with self.subTest(argv=argv):
                self.assertEqual(argv[-2], "--")


if __name__ == "__main__":
    unittest.main()
