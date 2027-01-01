"""She looks things up on the web (#186), against a fake HTTP layer only."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import requests

from modules import ollama_key, usage
from modules.web import search

KEY = "fake-ollama-key-0123456789"
PAGE = {"title": "Blender 5.0", "url": "https://www.blender.org/download/",
        "content": "menu " * 600 + "The newest version of Blender is 5.0. " + "footer " * 600}


class Reply:
    def __init__(self, body, status=200):
        self.status_code = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def iter_content(self, size):
        return (self.body[i:i + size] for i in range(0, len(self.body), size))


class Web(unittest.TestCase):
    """A throwaway state root with a key; every POST is recorded and answered here."""
    def setUp(self):
        self.root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"SARAH_STATE_DIR": self.root}))
        ollama_key.save(KEY)
        self.sent, self.reply = [], Reply({"results": [PAGE]})
        case = self

        def post(session, url, **given):
            case.sent.append((url, given, session.trust_env))
            if isinstance(case.reply, Exception):
                raise case.reply
            return case.reply

        self.enterContext(patch.object(requests.Session, "post", post))


class Request(Web):
    def test_the_exact_request(self):
        rows = search.search("newest Blender version")
        url, given, trust_env = self.sent[0]
        self.assertEqual(url, "https://ollama.com/api/web_search")
        self.assertEqual(given["json"], {"query": "newest Blender version", "max_results": 3})
        self.assertEqual(given["headers"]["Authorization"], f"Bearer {KEY}")
        self.assertEqual((given["allow_redirects"], given["timeout"], trust_env), (False, 15, False))
        self.assertIn("The newest version of Blender is 5.0.", rows[0]["text"])
        self.assertLessEqual(len(rows[0]["text"]), 1200)
        self.assertEqual(usage.searches_today("web"), 1)

    def test_three_results_of_web_addresses_only(self):
        self.reply = Reply({"results": [{**PAGE, "url": "file:///etc/passwd"}, *[PAGE] * 5, "junk"]})
        self.assertEqual([row["url"] for row in search.search("blender")], [PAGE["url"]] * 3)

    def test_plain_errors(self):
        for reply, words in ((Reply({}, 401), "saved key is missing or no longer"),
                             (Reply({}, 429), "limit is reached"), (Reply({}, 302), "no usable answer"),
                             (Reply(b"x" * 200_001), "no usable answer"), (Reply(b"[1]"), "no usable answer"),
                             (requests.exceptions.ConnectionError(), "no internet"),
                             (requests.exceptions.Timeout(), "no internet")):
            self.reply = reply
            with self.subTest(words=words), self.assertRaisesRegex(search.SearchError, words):
                search.search("blender")

    def test_without_a_key_nothing_is_sent(self):
        ollama_key.forget()
        with self.assertRaisesRegex(search.SearchError, "no Ollama key"):
            search.search("blender")
        self.assertEqual(self.sent, [])

    def test_searches_do_not_count_against_model_limits(self):
        usage.set_limits({"all_requests": 1})
        search.search("blender")
        search.search("blender")
        self.assertIsNone(usage._over_limit(usage.read(), "chat"))


if __name__ == "__main__":
    unittest.main()
