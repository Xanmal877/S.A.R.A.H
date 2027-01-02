"""#197: what stops or keeps the spare voice away, and a generation cut off. Stubs on loopback only."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from modules import audit_log, llmClient, operator_stop, spare_voice, usage
from modules.hive import config as hive_config
from modules.llmClient import LLMClient
from modules.system import gpu

BODIES = {"/api/generate": {"response": "fresh", "done": True},
          "/v1/chat/completions": {"choices": [{"message": {"content": "fresh"}}]}}
STREAM = b'data: {"type": "response.output_text.done", "text": "fresh"}\ndata: {"type": "response.completed"}\n'


class Slow:
    """A model server that holds a generation open until it is released or the caller hangs up."""
    def __init__(self):
        self.slow, self.hung_up, self.started = True, threading.Event(), threading.Event()
        self.release = threading.Event()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.reply(json.dumps({"models": []}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if "prompt" not in body and "messages" not in body and "input" not in body:
                    return self.reply(b"{}")
                server.started.set()
                until = time.monotonic() + 4  # code that cannot cut still ends, and fails
                while server.slow and not server.release.is_set() and time.monotonic() < until:
                    if select.select([self.connection], [], [], 0.02)[0] and not self.connection.recv(1):
                        server.hung_up.set()
                        return None
                return self.reply(STREAM if "input" in body else json.dumps(BODIES[self.path]).encode())

            def reply(self, data):
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()


class Stubbed(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", os.path.join(root, "hive_config.json")))
        self.server = Slow()
        self.addCleanup(self.server.close)

    def client(self, api_type="ollama", model="small"):
        if api_type == "ollama-cloud":
            self.enterContext(patch.object(llmClient, "OLLAMA_CLOUD_URL", self.server.url))
            self.enterContext(patch.object(llmClient.ollama_key, "read", lambda: "made-up"))
        if api_type == "hermes":
            self.enterContext(patch.object(llmClient, "CODEX_URL", self.server.url))
            self.enterContext(patch.object(LLMClient, "_openai_token", lambda client: "a.b.c"))
        return LLMClient(base_url=self.server.url, model=model, api_type=api_type)

    def clients(self):
        yield "ollama local", self.client()
        yield "ollama cloud tag", self.client(model="big:cloud")
        yield "ollama cloud", self.client("ollama-cloud", "big")
        yield "openai", self.client("openai")
        yield "hermes", self.client("hermes", "luna")

    def cut(self, client, trigger):
        """(reply or 'cancelled', seconds from the trigger to the server seeing the hang-up)."""
        async def one():
            task = asyncio.ensure_future(client.generate_response("hello"))
            self.assertTrue(await asyncio.to_thread(self.server.started.wait, 3), "nothing was asked")
            at = time.monotonic()
            trigger(task)
            done = await asyncio.wait({task}, timeout=2)
            self.assertTrue(done[0], "still generating")
            self.assertTrue(await asyncio.to_thread(self.server.hung_up.wait, 2), "the connection stayed open")
            return "cancelled" if task.cancelled() else task.result(), time.monotonic() - at

        self.server.started.clear()
        self.server.hung_up.clear()
        self.server.slow = True
        return asyncio.run(one())

    def answers(self, client):
        self.server.slow = False
        return asyncio.run(client.generate_response("again"))


class CutOff(Stubbed):
    def test_he_interrupts(self):
        for name, client in self.clients():
            with self.subTest(name):
                reply, seconds = self.cut(client, lambda task: task.cancel())
                self.assertEqual(reply, "cancelled")
                self.assertLess(seconds, 1)
                self.assertEqual(self.answers(client), "fresh")

    def test_she_is_told_to_stop(self):
        for name, client in self.clients():
            with self.subTest(name):
                reply, seconds = self.cut(client, lambda task: operator_stop.stop("enough"))
                self.assertTrue(reply.startswith(operator_stop.PREFIX), reply)
                self.assertLess(seconds, 1)
                operator_stop.resume()
                self.assertEqual(self.answers(client), "fresh")

    def test_an_interrupted_decision_too(self):
        client = self.client()

        async def one():
            task = asyncio.ensure_future(client.generate_decision("hello"))
            await asyncio.to_thread(self.server.started.wait, 3)
            task.cancel()
            return await asyncio.to_thread(self.server.hung_up.wait, 1)

        self.assertTrue(asyncio.run(one()), "the connection stayed open")


class GameStarts(Stubbed):
    def setUp(self):
        super().setUp()
        self.cloud = Slow()
        self.addCleanup(self.cloud.close)
        self.cloud.slow = False
        self.game = False
        for name, value in (("game_running", lambda yield_to=(): self.game),
                            ("free_mb", lambda: 12000), ("ram_free_mb", lambda: 30000)):
            self.enterContext(patch.object(gpu, name, value))
        spare_voice._state.update(until=0.0, speaker="main", loaded=None, watch=None)
        self.addCleanup(spare_voice._state.update, loaded=None)
        spare = {"model": "small", "api_type": "ollama", "base_url": self.server.url, "use": "spare"}
        Path(hive_config.CONFIG_PATH).write_text(json.dumps(
            {"model": "big:cloud", "base_url": self.cloud.url, "spare_voice": spare}), encoding="utf-8")

    def test_the_spare_is_cut_and_let_go(self):
        client = LLMClient.from_node_config()

        def start(task):
            self.game = True

        reply, seconds = self.cut(client, start)
        self.assertEqual(reply, llmClient.SPARE_GAME)
        self.assertLess(seconds, 1)
        self.assertIsNone(spare_voice._state["loaded"])
        self.game = False
        self.assertEqual(self.answers(client), "fresh")

    def test_an_interrupted_spare_is_not_called_down(self):
        client = LLMClient.from_node_config()
        self.cut(client, lambda task: task.cancel())
        self.assertTrue(spare_voice.ONE.acquire(timeout=1), "the spare is still busy")
        spare_voice.ONE.release()
        rows = [row for day in usage.read()["days"].values() for row in day.values()]
        self.assertEqual(sum(row["requests"] for row in rows), 1, "the main model was asked after the cut")
        self.assertEqual(self.answers(client), "fresh")


class Card:
    """Two stub spares on one card: what each holds leaves less free."""
    def __init__(self, case, names, card=12000):
        self.card, self.servers = card, {}
        for name in names:
            self.servers[name] = case.enterContext(Model(name))

    def free(self):
        return self.card - sum(server.held for server in self.servers.values())


class Model:
    def __init__(self, name):
        self.name, self.held, self.asked = name, 0, []
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                rows = [{"name": server.name, "size": server.held << 20, "size_vram": server.held << 20}]
                if self.path == "/api/tags":
                    rows = [{"name": server.name, "size": 4000 << 20}]
                self.reply({"models": rows if server.held or self.path == "/api/tags" else []})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                server.asked.append((self.path, body))
                if self.path == "/api/show":
                    return self.reply({"model_info": {
                        "general.architecture": "x", "x.block_count": 40, "x.embedding_length": 4096,
                        "x.attention.head_count": 32, "x.attention.head_count_kv": 8}})
                if "prompt" in body:
                    server.held = 5200
                    return self.reply({"response": f"from {server.name}", "done": True,
                                       "load_duration": 3_000_000_000, "prompt_eval_duration": 100_000_000})
                server.held = 0 if body.get("keep_alive") == 0 else server.held
                return self.reply({})

            def reply(self, found):
                data = json.dumps(found).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        return self

    def __exit__(self, *error):
        self.server.shutdown()
        self.server.server_close()


class Loads(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", os.path.join(root, "hive_config.json")))
        self.cloud = Slow()
        self.addCleanup(self.cloud.close)
        self.cloud.slow = False
        self.card = Card(self, ("small", "other"))
        for name, value in (("game_running", lambda yield_to=(): False),
                            ("free_mb", self.card.free), ("ram_free_mb", lambda: 30000)):
            self.enterContext(patch.object(gpu, name, value))
        spare_voice._state.update(until=0.0, speaker="main", loaded=None, watch=None)
        self.addCleanup(spare_voice._state.update, loaded=None)
        self.configure("small")

    def configure(self, name, use="spare", **more):
        spare = {"model": name, "api_type": "ollama", "base_url": self.card.servers[name].url, "use": use, **more}
        Path(hive_config.CONFIG_PATH).write_text(json.dumps(
            {"model": "big:cloud", "base_url": self.cloud.url, "spare_voice": spare}), encoding="utf-8")

    def ask(self):
        return asyncio.run(LLMClient.from_node_config().generate_response("hello"))

    def held(self):
        return {name for name, server in self.card.servers.items() if server.held}

    def test_a_load_is_written_down_once_and_shown(self):
        self.ask()
        self.ask()
        rows = [row["result"] for row in audit_log.records() if row["event"] == "voice.loaded"]
        self.assertEqual(rows, ["card=5200 ram=0 ms=3100 ctx=None"], "no load was measured")
        said = "\n".join(spare_voice.status_lines())
        self.assertIn("(needs 6000 MB, loading it took 5200 MB)", said)
        self.assertIn("first word after 3100 ms", said)

    def test_a_context_that_would_not_fit_is_refused_before_loading(self):
        self.configure("small", num_ctx=131072)
        self.assertEqual(self.ask(), llmClient.SPARE_MEMORY)
        self.assertEqual(self.held(), set())
        self.assertNotIn("/api/generate", [path for path, _ in self.card.servers["small"].asked])
        self.configure("small", num_ctx=8192)
        self.assertEqual(self.ask(), "from small")
        body = self.card.servers["small"].asked[-1][1]
        self.assertEqual(body["options"], {"num_ctx": 8192})

    def test_never_two_models_loaded(self):
        self.configure("small", use="auto")
        spare_voice._state["until"] = spare_voice.clock() + 60
        self.configure("small")
        self.assertEqual(self.ask(), "from small")
        self.configure("other")
        self.assertEqual(self.ask(), "from other")
        self.assertEqual(self.held(), {"other"}, "the old spare stayed loaded")
        self.configure("other", use="main")
        self.assertEqual(self.ask(), "fresh")
        self.assertEqual(self.held(), set())
        self.configure("small")
        self.ask()
        self.configure("other")
        self.assertFalse(spare_voice.look(), "a change of the spare left the old one")
        self.assertEqual(self.held(), set())


class Launchers(unittest.TestCase):
    def playing(self, program: str, comm: str) -> bool:
        with tempfile.TemporaryDirectory() as proc:
            folder = Path(proc, "7")
            folder.mkdir()
            (folder / "cmdline").write_bytes(program.encode() + b"\0")
            (folder / "comm").write_text(comm[:15] + "\n", encoding="utf-8")
            (folder / "cwd").symlink_to("/")
            with patch.object(gpu, "PROC", proc):
                return gpu.game_running()

    def test_a_launcher_left_open_is_no_game(self):
        image = "/home/k/Apps/GodotHub-1.6.5-linux-amd64_0a1b2c3d.AppImage"
        self.assertFalse(self.playing(image, "GodotHub-1.6.5-linux-amd64"))
        self.assertFalse(self.playing("/tmp/mounted/usr/bin/godot-hub", "godot-hub"))
        self.assertFalse(self.playing("/home/k/.local/share/Steam/ubuntu12_32/steam", "steam"))


if __name__ == "__main__":
    unittest.main()
