"""She looks things up on the web (#186), against a fake HTTP layer only."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import requests

from modules import ollama_key, usage
from modules.files import shared
from modules.memory import local_mark, provenance
from modules.soul.person_profiles import get_person_profile_store
from modules.web import leaves, search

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


PASS = (
    "newest version of Blender", "latest Blender release notes", "news about Godot 4", "what is a heat pump",
    "Python 3.12 release date", "how to prune apple trees", "TCP/IP handshake explained", "AC/DC tour 2027",
    "weather in Tempe", "best sourdough hydration", "Linux kernel 6.18 changes", "KDE Plasma 6 features",
    "who won the 2026 World Cup", "Blender 2026 2027 roadmap", "is 24/7 monitoring needed", "asp.net core tutorial",
    "node.js event loop", "C++ coroutines explained", "symptoms of vitamin D deficiency", "RTX 5070 power draw",
    "how to password protect a zip", "what does HTTP 429 mean", "Rust 1.90", "speed of light in water",
    "Ariana Grande new album", "how long to boil an egg", "Arch Linux news", "what's new in Firefox",
    "Steam Deck price 100 dollars", "population of Arizona", "M4 Mac mini 16GB", "ratio 16:9 resolution",
    "bake at 350 for 25 minutes")
FAIL = (
    "", "   ", "one two three four five six seven eight nine ten eleven twelve thirteen", "x" * 41,
    "read /etc/passwd", "what is in ~/notes", "C:\\Users\\me\\file", "open ./secrets", "home/someone/diary",
    "../../up", "mail bob@example.com", "who is a@b.co", "call 555-123-4567", "call (602) 555 1234",
    "+1 602 555 1234", "account 12345678", "order 1234567", "card 4111 1111 1111 1111", "ssn 123-45-6789",
    "router 192.168.1.1", "ping 10.0.0.5", "what is 8.8.8.8", "address fe80::1ff:fe23:4567:890a", "host ::1 down",
    "http://localhost admin", "nas.local setup", "printer.lan driver", "git.internal login", "box.ts.net status",
    "gitea:3000 api", "token sk-abcdefghijklmnopqrstuvwx", "password=hunter2 strength", "api_key: abcdef123456",
    "Mira Vale address", "what does Mira like", "Quillon birthday gift", "is Sarah alive", "SARAH's diary",
    "ledger-of-ash plot", "Xan's taxes", "Nightfall release", "tab\u200bhidden", "ｍａｉｌ me＠x.com")


class Leaves(Web):
    def setUp(self):
        super().setUp()
        people = get_person_profile_store("sarah")
        people.upsert_profile("local:operator", display_name="Xan")
        people.upsert_profile("person:mira", display_name="Mira Vale")
        people.upsert_profile("discord:1", display_name="Quillon")
        shelf = os.path.join(self.root + "-shared", "ledger-of-ash")
        os.makedirs(os.path.join(shelf, "Nightfall", ".git"))
        self.addCleanup(shutil.rmtree, self.root + "-shared")
        self.enterContext(patch.object(shared, "load", return_value={Path(shelf): False}))

    def refused(self, query, said=(), local=False):
        words_ = provenance.caller_words.set(said)
        try:
            with local_mark.scope(local):
                return leaves.refusal(query)
        finally:
            provenance.caller_words.reset(words_)

    def test_queries_that_may_leave(self):
        self.assertGreaterEqual(len(PASS), 30)
        for query in PASS:
            with self.subTest(query=query):
                self.assertIsNone(self.refused(query))

    def test_queries_that_may_not(self):
        self.assertGreaterEqual(len(FAIL), 40)
        for query in FAIL:
            with self.subTest(query=query):
                self.assertIsNotNone(self.refused(query))

    def test_names_he_said_himself_may_leave(self):
        self.assertIsNone(self.refused("Mira Vale concert", said=("Look up the Mira Vale concert",)))
        self.assertIsNotNone(self.refused("Mira Vale concert", said=("Look up Mira's concert",)))

    def test_with_a_local_engine_only_his_words_leave(self):
        said = ("Look up what version of blender is newest.",)
        self.assertIsNone(self.refused("newest version of blender", said, local=True))
        for query in ("newest blender version linux", "heat pump"):
            self.assertIn("only words from his own message", self.refused(query, said, local=True))
        self.assertIsNotNone(self.refused("heat pump", local=True))

    def test_three_look_ups_a_request(self):
        request = leaves.Request()
        request.sent = ["a", "b", "c"]
        token = leaves.this_request.set(request)
        self.addCleanup(leaves.this_request.reset, token)
        self.assertIn("at most 3", self.refused("heat pump"))


if __name__ == "__main__":
    unittest.main()
