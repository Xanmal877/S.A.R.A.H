"""Starting llama-server left this process's copy of the log file open, one
leaked descriptor per start (found when it surfaced as a ResourceWarning in
an unrelated test). The server keeps its own copy; ours is closed."""
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from modules.llm_server import llama_server_manager as manager


class LogHandle(unittest.TestCase):
    def test_the_log_is_closed_after_the_start(self):
        logs = self.enterContext(tempfile.TemporaryDirectory())
        server = manager.LlamaServerManager()
        with patch.object(manager, "LOG_PATH", os.path.join(logs, "llama.log")), \
                patch.object(manager.os.path, "exists", return_value=True), \
                patch.object(server, "_is_up", side_effect=[False, True]), \
                patch.object(manager.subprocess, "Popen", return_value=MagicMock(pid=1)) as popen, \
                patch.object(manager.atexit, "register"):
            server.ensure_running("/models/fixture.gguf", port=8090)
        log = popen.call_args.kwargs["stdout"]
        self.assertEqual(log.name, os.path.join(logs, "llama.log"))
        self.assertTrue(log.closed)


if __name__ == "__main__":
    unittest.main()
