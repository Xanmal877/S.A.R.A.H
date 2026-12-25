"""Owner rule: every process gets a timeout. Remote ssh/rsync calls stopped
waiting at their timeout (or when the tool call was cancelled, e.g. by the
executor's limit or an operator stop) but left the process running. Fake
ssh/rsync scripts that hang prove the process is now killed and reaped."""
import asyncio
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.system import remote_files, remote_shell

HANG = "#!/bin/sh\necho $$ > \"$PID_FILE\"\nexec sleep 30\n"


class RemoteProcesses(unittest.TestCase):
    def setUp(self):
        self.bin = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.pid_file = self.bin / "pid"
        for name in ("ssh", "rsync"):
            path = self.bin / name
            path.write_text(HANG)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.enterContext(patch.dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                                     PID_FILE=str(self.pid_file)))
        self.enterContext(patch.object(remote_shell.peer_registry, "known_hosts", return_value={"peer"}))
        self.enterContext(patch.object(remote_files.peer_registry, "known_hosts", return_value={"peer"}))

    def started_pid(self):
        deadline = time.monotonic() + 5
        while not self.pid_file.exists() or not self.pid_file.read_text().strip():
            self.assertLess(time.monotonic(), deadline, "the fake process never started")
            time.sleep(0.02)
        return int(self.pid_file.read_text())

    def assertGone(self, pid):
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)

    def test_a_timed_out_transfer_is_killed(self):
        result = asyncio.run(remote_files._rsync(["/etc/hostname", "peer:/tmp/x"], timeout=0.5))
        self.assertEqual(result, "Error: rsync timed out.")
        self.assertGone(self.started_pid())

    def test_a_cancelled_remote_command_is_killed(self):
        async def cancel_midway():
            task = asyncio.create_task(remote_shell.run_remote_command("peer", "uptime"))
            await asyncio.to_thread(self.started_pid)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(cancel_midway())
        self.assertGone(self.started_pid())

    def test_a_quick_command_still_returns_its_output(self):
        (self.bin / "ssh").write_text("#!/bin/sh\necho up 3 days\n")
        self.assertEqual(asyncio.run(remote_shell.run_remote_command("peer", "uptime")), "up 3 days")


if __name__ == "__main__":
    unittest.main()
