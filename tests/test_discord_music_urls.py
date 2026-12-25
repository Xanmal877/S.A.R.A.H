"""The Discord music player takes links from anyone in the server. A link to
this machine or its network (localhost, .local, Tailscale names, LAN or
private addresses), and a stream address that points there or uses a
non-web scheme, is refused before yt-dlp or ffmpeg opens it. The bot cannot
be imported here (discord, yt_dlp), so the two methods run from its source."""
import ast
import asyncio
import ipaddress
import logging
import urllib.parse
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from modules.browser import browser_controller
from modules.browser.browser_controller import is_local_url

SOURCE = (Path(__file__).resolve().parents[1] / "discord" / "Cogs" / "MusicCog.py").read_text(encoding="utf-8")


@dataclass
class Track:
    source: str
    title: str
    url: str
    requester: object


class _Extractor:
    opened = []
    answer = {}

    def __init__(self, options):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=False, process=True):
        _Extractor.opened.append(url)
        return _Extractor.answer


def _player():
    tree = ast.parse(SOURCE)
    helpers = [n for n in tree.body if isinstance(n, ast.FunctionDef)]
    cog = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Music")
    wanted = {"_ytdl_extract", "_process_direct_url", "_process_search_results"}
    methods = [n for n in cog.body if isinstance(n, ast.AsyncFunctionDef) and n.name in wanted]
    for method in methods:
        method.decorator_list = []
    namespace = {"discord": SimpleNamespace(Member=object), "asyncio": asyncio, "logger": logging.getLogger("music-test"), "Track": Track,
                 "YoutubeDL": _Extractor, "EXTRACT_TIMEOUT": 5, "MAX_SEARCH_RESULTS": 5,
                 "is_local_url": is_local_url, "util": type("util", (), {"BASE_DIR": Path("/nonexistent")})}
    player = ast.ClassDef(name="Player", bases=[], keywords=[], body=methods, decorator_list=[], type_params=[])
    namespace.update(ipaddress=ipaddress, urllib=urllib)
    exec(compile(ast.fix_missing_locations(ast.Module([*helpers, player], [])), "MusicCog.py", "exec"), namespace)
    return namespace["Player"]()


class MusicLinks(unittest.TestCase):
    def setUp(self):
        _Extractor.opened = []
        self.player = _player()
        self.enterContext(patch.object(browser_controller.socket, "getaddrinfo",
                                       return_value=[(2, 1, 6, "", ("142.250.1.1", 0))]))

    def play(self, url, stream):
        _Extractor.answer = {"url": stream, "title": "fixture", "webpage_url": url}
        return asyncio.run(self.player._ytdl_extract(url, requester="someone"))

    def test_links_into_this_network_are_refused_unopened(self):
        for url in ("http://localhost:8787/", "http://kdxdesktop.local/", "http://kdxmini:3000/",
                    "http://192.168.1.71/", "http://100.85.149.36:3000/", "http://[::1]/"):
            with self.subTest(url=url):
                self.assertIsNone(self.play(url, "https://cdn.example.com/a.webm"))
        self.assertEqual(_Extractor.opened, [])

    def test_a_stream_that_points_inward_is_refused(self):
        for stream in ("file:///home/xanmal/.ssh/id_ed25519", "http://127.0.0.1:11434/api/tags",
                       "concat:/etc/passwd", "http://nas.lan/song.mp3"):
            with self.subTest(stream=stream):
                self.assertIsNone(self.play("https://www.youtube.com/watch?v=x", stream))

    def test_a_public_link_still_plays(self):
        tracks = self.play("https://www.youtube.com/watch?v=x", "https://rr1.googlevideo.com/videoplayback?id=1")
        self.assertEqual([t.source for t in tracks], ["https://rr1.googlevideo.com/videoplayback?id=1"])

    def test_a_search_is_not_a_link(self):
        _Extractor.answer = {"entries": [{"id": "abc", "title": "song"}]}
        tracks = asyncio.run(self.player._ytdl_extract("ytsearch5:lofi", requester="someone"))
        self.assertEqual([t.url for t in tracks], ["https://youtu.be/abc"])


if __name__ == "__main__":
    unittest.main()
