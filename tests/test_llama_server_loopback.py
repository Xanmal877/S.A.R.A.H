"""Luna listener review: the opt-in llama-server is started bound to loopback
explicitly, instead of relying on the binary's default host."""
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from modules.llm_server import llama_server_manager as manager


class LoopbackOnly(unittest.TestCase):
    def test_the_server_listens_on_loopback(self):
        logs = self.enterContext(tempfile.TemporaryDirectory())
        server = manager.LlamaServerManager()
        with patch.object(manager, "LOG_PATH", os.path.join(logs, "llama.log")), \
                patch.object(manager.os.path, "exists", return_value=True), \
                patch.object(server, "_is_up", side_effect=[False, True]), \
                patch.object(manager.subprocess, "Popen", return_value=MagicMock(pid=1)) as popen, \
                patch.object(manager.atexit, "register"):
            server.ensure_running("/models/fixture.gguf", port=8090)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[argv.index("--host") + 1], "127.0.0.1")
        self.assertEqual(argv[argv.index("--port") + 1], "8090")


if __name__ == "__main__":
    unittest.main()
