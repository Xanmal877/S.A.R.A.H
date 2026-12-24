import io
import logging
import os
import tempfile
import unittest
from unittest import mock

from modules.redaction import RedactingFilter, install_log_redaction, redact
from modules.soul.action_proposals import ActionProposalStore, _clear_action_proposal_store_cache
from modules.soul.reflection_log.reflection_log import ENTRY_AUTONOMOUS, ReflectionLogStore
from modules.tools.tool_orchestrator import ToolOrchestrator

A = "a1B2" * 10
SECRETS = [
    "sk-" + A,
    "sk-proj-" + A,
    "ghp_" + A,
    "gho_" + A,
    "ghs_" + A,
    "ghu_" + A,
    "github_pat_" + A,
    "glpat-" + A,
    *("xox" + c + "-1234567890-abcdef" for c in "abprs"),
    "AKIA" + "ABCD1234" * 2,
    "AIza" + A[:35],
    "eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nabc\n-----END RSA PRIVATE KEY-----",
    "-----BEGIN PRIVATE KEY-----\ntruncated-body",
]


class RedactTests(unittest.TestCase):
    def test_token_shapes_are_redacted_in_place(self):
        for secret in SECRETS:
            with self.subTest(secret=secret[:12]):
                tail = "" if secret.endswith("truncated-body") else " after"
                self.assertEqual(redact(f"before {secret}{tail}"), f"before [REDACTED]{tail}")

    def test_authorization_headers(self):
        for scheme in ("Bearer", "Basic"):
            header = "Authori" + "zation: " + scheme + " "
            self.assertEqual(redact(f"-H '{header}{A}==' x"), f"-H '{header}[REDACTED]' x")

    def test_assignments_keep_the_key(self):
        for key in ("password", "passwd", "PWD", "secret", "Token", "api_key", "API-KEY",
                    "apikey", "access_key", "client_secret", "BotToken"):
            for separator in ("=", ": "):
                with self.subTest(key=key, separator=separator):
                    self.assertEqual(redact(f"x {key}{separator}{A} y"),
                                     f"x {key}{separator}[REDACTED] y")
        self.assertEqual(redact('{"pass' + 'word": "two words", "n": 1}'),
                         '{"pass' + 'word": "[REDACTED]", "n": 1}')
        self.assertEqual(redact('{\\"tok' + 'en\\": \\"abc\\"}'),
                         '{\\"tok' + 'en\\": \\"[REDACTED]\\"}')

    def test_ordinary_text_is_unchanged(self):
        for text in (
            "def f(a: int) -> str:\n    return a == b",
            "if token == expected: pass",
            "/home/user/.ssh/id_ed25519.pub and /srv/task-runner-configuration-directory",
            "commit d70ff6f9567b33690df9638d411df2c73b6cb130",
            "id 550e8400-e29b-41d4-a716-446655440000",
            "the token budget is low; the password field is empty",
            "max_tokens=4096 token_count: 12",
            "-----BEGIN PUBLIC KEY-----",
            "",
        ):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        self.handler.addFilter(RedactingFilter())
        self.logger = logging.getLogger("redaction-test")
        self.logger.propagate = False
        self.logger.addHandler(self.handler)
        self.addCleanup(self.logger.removeHandler, self.handler)

    def test_percent_args_fstrings_and_tracebacks(self):
        secret = "ghp_" + A
        self.logger.error("key %s for %s", secret, "bob")
        self.logger.error(f"key {secret}")
        try:
            raise ValueError(secret)
        except ValueError:
            self.logger.exception("failed")
        output = self.stream.getvalue()
        self.assertNotIn(secret, output)
        self.assertIn("key [REDACTED] for bob\nkey [REDACTED]\n", output)
        self.assertIn("ValueError: [REDACTED]", output)

    def test_bad_record_is_kept_as_is(self):
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "%d", ("nope",), None)
        self.assertTrue(RedactingFilter().filter(record))
        self.assertEqual((record.msg, record.args), ("%d", ("nope",)))

    def test_install_covers_root_handlers_once(self):
        root = logging.getLogger()
        root.addHandler(self.handler)
        self.addCleanup(root.removeHandler, self.handler)
        self.handler.filters.clear()
        install_log_redaction()
        install_log_redaction()
        self.assertEqual(len(self.handler.filters), 1)
        child = logging.getLogger("redaction-test-child")
        child.error("ghp_" + A)
        self.assertEqual(self.stream.getvalue(), "[REDACTED]\n")


class PersistenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = temp.name
        env = mock.patch.dict(os.environ, {"SARAH_STATE_DIR": temp.name})
        env.start()
        self.addCleanup(env.stop)
        _clear_action_proposal_store_cache()
        self.addCleanup(_clear_action_proposal_store_cache)

    def test_journal_stores_redacted_content(self):
        path = os.path.join(self.directory, "journal.json")
        store = ReflectionLogStore(storage_path=path)
        secret = "ghp_" + A
        store.append(kind=ENTRY_AUTONOMOUS, content="x" * 3980 + f" {secret}")
        with open(path, encoding="utf-8") as stream:
            saved = stream.read()
        self.assertNotIn("ghp_", saved)
        self.assertIn("[REDACTED]", saved)

    async def test_outcome_is_persisted_redacted_and_returned_raw(self):
        raw = "done, key " + "ghp_" + A
        store = ActionProposalStore("sarah")
        args = {"command": "true"}
        pid = store.propose("run_command", args)
        store.approve(pid)
        orchestrator = ToolOrchestrator(mock.Mock(is_local=True))
        with mock.patch("modules.tools.tool_orchestrator.executor.execute",
                        mock.AsyncMock(return_value=raw)), \
             mock.patch("modules.tools.tool_orchestrator._proposal_active_store", return_value=store), \
             mock.patch.object(orchestrator, "_interpret_outcome"):
            result = await orchestrator._execute_gated("run_command", args, pid)
        self.assertEqual(result, raw)
        self.assertEqual(store.get(pid)["outcome"], "done, key [REDACTED]")


if __name__ == "__main__":
    unittest.main()
