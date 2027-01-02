"""#197: `sarah_ctl.py usage` shows what was used today, by whom, what runs out next and who spoke."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import sarah_ctl
from modules import audit_log, usage
from modules.hive import config as hive_config
from modules.llmClient import LLMClient


class View(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", str(self.root / "hive_config.json")))

    def spend(self, api_type, model, purpose, tokens=(100, 20), retry_after=None):
        client = LLMClient(base_url="http://127.0.0.1:9", model=model, api_type=api_type)

        def send():
            usage.note_tokens({"in": tokens[0], "out": tokens[1]}, "in", "out")
            usage.note_retry_after(retry_after)
            return "limit" if retry_after else "fine"

        usage.metered(usage.Call(client, "hello", purpose), send, lambda reply: "limit" if reply == "limit" else None)

    def shown(self) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch("sys.argv", ["sarah_ctl.py", "usage"]):
            with contextlib.suppress(SystemExit):
                sarah_ctl.main()
        return out.getvalue()

    def state(self) -> dict:
        return {str(path): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}

    def test_today_by_purpose_and_provider(self):
        self.spend("hermes", "luna", "chat")
        self.spend("hermes", "luna", "chat")
        self.spend("ollama", "small", "autonomous", (7, 3))
        said = self.shown()
        self.assertIn("today by purpose: autonomous 1 requests, 10 tokens; chat 2 requests, 240 tokens", said)
        self.assertIn("today by provider: hermes cloud 2 requests, 240 tokens; ollama local 1 requests, 10 tokens",
                      said)

    def test_the_limit_that_comes_first(self):
        usage.set_limits({"all_requests": 100, "autonomous_requests": 4})
        for _ in range(3):
            self.spend("ollama", "small", "autonomous")
        self.assertIn("next limit: autonomous requests, 1 of 4 left; it starts again at midnight", self.shown())

    def test_the_reset_a_provider_names_and_one_it_does_not(self):
        self.spend("hermes", "luna", "chat", retry_after="3600")
        self.assertRegex(self.shown(), r"provider: hermes cloud says to try again after \d{4}-\d\d-\d\d \d\d:\d\d")
        saved = self.root / usage.FILE
        data = json.loads(saved.read_text(encoding="utf-8"))
        del data["pauses"]["hermes:cloud"]["said"]
        saved.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("gave no reset time", self.shown())

    def test_why_the_main_or_the_spare_spoke_and_nothing_is_changed(self):
        spare = {"model": "small", "api_type": "ollama", "base_url": "http://127.0.0.1:9"}
        Path(hive_config.CONFIG_PATH).write_text(
            json.dumps({"model": "big:cloud", "spare_voice": spare}), encoding="utf-8")
        audit_log.note("voice.switched", "spare", "the cloud model did not answer", "runtime")
        before = self.state()
        said = self.shown()
        self.assertIn("voice now: the spare, small", said)
        self.assertIn("why: the cloud model did not answer", said)
        self.assertEqual(self.state(), before)


if __name__ == "__main__":
    unittest.main()
