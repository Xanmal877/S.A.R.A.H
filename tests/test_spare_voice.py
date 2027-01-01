"""#189: a spare voice on this computer. Fake model servers on loopback only; nvidia-smi
and /proc are stand-ins."""
import asyncio
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from modules import audit_log, llmClient, recovery
from modules.doctor import setup
from modules.panel import views
import sarah_ctl
from modules.context import assemble_character_context, character_scope
from modules.hive import config as hive_config
from modules.llmClient import LLMClient
from modules.memory.conversation import recent_turns
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator

try:
    from modules import spare_voice
    from modules.system import gpu
except ImportError:  # the old code: every test fails on what it asserts
    spare_voice = gpu = None

ASKED = "local:operator"


def final(text):
    return json.dumps({"final_answer": text})


class Model:
    """A model server on loopback. `mode`: ok, down (hangs up), slow or an HTTP status."""

    def __init__(self, name):
        self.name, self.mode, self.calls, self.replies, self.loaded = name, "ok", [], [], 0
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                model.take(self, None)

            def do_POST(self):
                model.take(self, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def take(self, handler, body):
        self.calls.append((handler.path, body))
        if self.mode == "down":
            handler.close_connection = True
            return
        if self.mode == "slow":
            time.sleep(0.4)
        if isinstance(self.mode, int):
            handler.send_error(self.mode)
            return
        if handler.path == "/api/ps":
            rows = [{"name": self.name, "size": self.loaded, "size_vram": self.loaded}] if self.loaded else []
            reply = {"models": rows}
        elif body and "prompt" in body:
            reply = {"response": self.replies.pop(0) if self.replies else final(f"from {self.name}")}
        else:
            reply = {}
        data = json.dumps(reply).encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    @property
    def prompts(self):
        return [body["prompt"] for _, body in self.calls if body and "prompt" in body]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Home(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(spare_voice, "there is no spare voice")
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=root))
        self.config = os.path.join(root, "hive_config.json")
        self.enterContext(patch.object(hive_config, "CONFIG_PATH", self.config))
        self.cloud, self.spare = Model("big:cloud"), Model("small")
        self.addCleanup(self.cloud.close)
        self.addCleanup(self.spare.close)
        self.now, self.game, self.card, self.ram = 1000.0, False, 12000, 30000
        for target, name, value in ((spare_voice, "clock", lambda: self.now),
                                    (gpu, "game_running", lambda yield_to=(): self.game),
                                    (gpu, "free_mb", lambda: self.card), (gpu, "ram_free_mb", lambda: self.ram)):
            self.enterContext(patch.object(target, name, value))
        spare_voice._state.update(until=0.0, speaker="main", loaded=None, watch=None)
        self.addCleanup(spare_voice._state.update, loaded=None)
        register_all_tools()
        self.configure()

    def configure(self, **spare):
        section = {"model": "small", "api_type": "ollama", "base_url": self.spare.url, "when": "offline",
                   "limits": {"gpu_free_mb": 6000, "ram_free_mb": 4000}, **spare}
        Path(self.config).write_text(json.dumps({"model": "big:cloud", "base_url": self.cloud.url,
                                                 "spare_voice": section}), encoding="utf-8")

    def client(self):
        return recovery.watch(LLMClient.from_node_config())

    def ask(self, orchestrator, text="hello", context=""):
        async def one():
            with character_scope("sarah", ASKED):
                reply = await orchestrator.process_request(text, context)
                self.why = recovery.explain(orchestrator.llm_client)
                return reply
        return asyncio.run(one())

    def switches(self):
        return [(row["subject"], row["result"]) for row in audit_log.records() if row["event"] == "voice.switched"]


class Switching(Home):
    def test_connection_error_goes_on_once_with_the_spare_and_writes_one_row(self):
        self.cloud.mode = "down"
        orchestrator = ToolOrchestrator(self.client(), character_id="sarah")
        self.assertEqual(self.ask(orchestrator), "from small")
        self.assertEqual((len(self.cloud.prompts), len(self.spare.prompts)), (1, 1))
        self.assertEqual(self.cloud.prompts, self.spare.prompts)
        self.assertEqual(self.switches(), [("spare", "the cloud model did not answer")])

    def test_server_error_switches_and_refusals_sign_in_and_limit_do_not(self):
        for status, switched in ((500, True), (503, True), (400, False), (401, False), (404, False), (429, False)):
            with self.subTest(status=status):
                spare_voice._state.update(until=0.0, speaker="main")
                self.spare.calls.clear()
                self.cloud.mode = status
                reply = self.client()._sync_generate("hi")
                self.assertEqual(bool(self.spare.prompts), switched)
                self.assertEqual(reply == final("from small"), switched)
        self.assertEqual(self.client()._sync_generate("hi"), llmClient.USAGE_LIMIT)

    def test_a_timeout_is_tried_twice_first(self):
        replies = ["Error: LLM request timed out."] * 2
        sent = []
        real = LLMClient._send

        def send(client, prompt, decision):
            sent.append(client.model)
            return replies.pop(0) if client.model == "big:cloud" and replies else real(client, prompt, decision)

        with patch.object(LLMClient, "_send", send):
            self.assertEqual(self.client()._sync_generate("hi"), final("from small"))
        self.assertEqual(sent, ["big:cloud", "big:cloud", "small"])

    def test_one_timeout_is_not_enough(self):
        replies = ["Error: LLM request timed out."]
        real = LLMClient._send
        with patch.object(LLMClient, "_send",
                          lambda c, p, d: replies.pop(0) if replies else real(c, p, d)):
            self.assertEqual(self.client()._sync_generate("hi"), final("from big:cloud"))
        self.assertEqual(self.spare.calls, [])

    def test_two_minutes_with_the_spare_then_back_means_back(self):
        client = self.client()
        self.cloud.mode = "down"
        client._sync_generate("one")
        self.cloud.mode = "ok"
        self.now += 119
        self.assertEqual(client._sync_generate("two"), final("from small"))
        self.now += 2
        self.assertEqual(client._sync_generate("three"), final("from big:cloud"))
        self.assertEqual(client._sync_generate("four"), final("from big:cloud"))
        self.assertEqual([to for to, _ in self.switches()], ["spare", "main"])

    def cloud_lost_at(self, step):
        """Three steps of one request; the cloud is gone from `step` on."""
        ran = []

        async def tool(name, **args):
            ran.append(name)
            return "done"

        tool_call = json.dumps({"tool": "get_system_info", "args": {}})
        real, sent = LLMClient._send, []

        def send(client, prompt, decision):
            if client.model == "big:cloud":
                sent.append(prompt)
                self.cloud.mode = "down" if len(sent) >= step else "ok"
                self.cloud.replies = [tool_call] if len(sent) < 3 else []
            else:
                self.spare.replies = [tool_call] if len(self.spare.prompts) + step < 3 else [final("from small")]
            return real(client, prompt, decision)

        from modules.tools.executor import executor
        with patch.object(LLMClient, "_send", send), patch.object(executor, "execute", tool):
            reply = self.ask(ToolOrchestrator(self.client(), character_id="sarah"))
        return reply, ran

    def test_cloud_down_at_the_first_second_and_last_step_runs_no_tool_twice(self):
        for step in (1, 2, 3):
            with self.subTest(step=step):
                spare_voice._state.update(until=0.0, speaker="main")
                self.spare.calls.clear()
                reply, ran = self.cloud_lost_at(step)
                self.assertEqual(reply, "from small")
                self.assertEqual(len(ran), 2)
                if step > 1:
                    self.assertIn("done", self.spare.prompts[0])

    def test_spare_down_as_well_says_so(self):
        self.cloud.mode = self.spare.mode = "down"
        client = self.client()
        reply = self.ask(ToolOrchestrator(client, character_id="sarah"))
        self.assertIn("does not answer either", reply)
        self.assertIn(recovery.ROWS["spare_down"].sentence, self.why)
        self.assertEqual(len(self.spare.prompts), 1)
        self.assertEqual(self.switches(), [])

    def test_use_main_and_use_spare_are_his_word(self):
        self.configure(use="main")
        self.cloud.mode = "down"
        self.assertIn("Failed to connect", self.client()._sync_generate("hi"))
        self.assertEqual(self.spare.calls, [])
        self.configure(use="spare")
        self.cloud.mode, self.cloud.calls = "ok", []
        client = self.client()
        self.assertTrue(client.is_local)
        self.assertEqual(client._sync_generate("hi"), final("from small"))
        self.assertEqual(self.cloud.calls, [])

    def test_nothing_is_contacted_when_spare_voice_is_absent(self):
        Path(self.config).write_text(json.dumps({"model": "big:cloud", "base_url": self.cloud.url}))
        client = self.client()
        self.assertIs(type(client), LLMClient)
        self.cloud.mode = "down"
        self.ask(ToolOrchestrator(client, character_id="sarah"))
        self.assertEqual(self.spare.calls, [])
        self.assertEqual(len(self.cloud.calls), 1)

    def test_only_a_loopback_model_on_this_computer_is_a_spare(self):
        for bad in ({"base_url": "http://10.0.0.5:11434"}, {"model": "x:cloud"}, {"api_type": "ollama-cloud"},
                    {"when": "always"}, {"model": ""}):
            with self.subTest(bad=bad):
                self.configure(**bad)
                self.assertIs(type(LLMClient.from_node_config()), LLMClient)


class Card(Home):
    def test_a_game_too_little_memory_or_an_unknown_card_keep_the_spare_unused(self):
        self.cloud.mode = "down"
        for change, sentence in (({"game": True}, "spare_game"), ({"card": 5000}, "spare_memory"),
                                 ({"ram": 1000}, "spare_memory"), ({"card": None}, "spare_unknown"),
                                 ({"game": None}, "spare_unknown")):
            with self.subTest(change=change):
                self.game, self.card, self.ram = False, 12000, 30000
                spare_voice._state.update(until=0.0, speaker="main")
                vars(self).update(change)
                client = self.client()
                self.ask(ToolOrchestrator(client, character_id="sarah"))
                self.assertIn(recovery.ROWS[sentence].sentence, self.why)
                self.assertEqual(self.spare.prompts, [])

    def test_the_spare_s_own_weight_does_not_count_against_it(self):
        self.cloud.mode, self.card, self.spare.loaded = "down", 2000, 5000 << 20
        self.assertEqual(self.client()._sync_generate("hi"), final("from small"))


class Talk(Home):
    def test_six_lines_with_the_cloud_gone_after_the_second_and_back_before_the_sixth(self):
        said = ["Morning.", "How did you sleep?", "Did the net just drop?", "Still there?",
                "Tell me something.", "Is it back?"]
        orchestrator = ToolOrchestrator(self.client(), character_id="sarah")
        answered = []
        for number, line in enumerate(said, 1):
            self.cloud.mode = "down" if 3 <= number <= 5 else "ok"
            self.now += 130 if number == 6 else 20
            with character_scope("sarah", ASKED):
                context = assemble_character_context(None, local_model=orchestrator.local_data_allowed)
            answered.append(self.ask(orchestrator, line, context))
            if os.environ.get("SHOW_TALK"):
                print(f"{number}. he: {line}\n   she: {answered[-1]}")
        self.assertEqual(answered, ["from big:cloud"] * 2 + ["from small"] * 3 + ["from big:cloud"])
        self.assertEqual([to for to, _ in self.switches()], ["spare", "main"])


class Loaded(Home):
    def unloads(self):
        return [body for _, body in self.spare.calls if body and body.get("keep_alive") == 0]

    def load(self):
        self.cloud.mode = "down"
        self.client()._sync_generate("hi")

    def test_a_game_that_starts_unloads_the_spare(self):
        self.load()
        self.assertTrue(spare_voice.look())
        self.assertEqual(self.unloads(), [])
        self.game = True
        self.assertFalse(spare_voice.look())
        self.assertEqual(self.unloads(), [{"model": "small", "keep_alive": 0}])
        self.assertEqual(self.switches()[-1], ("main", "game"))
        self.assertFalse(spare_voice.look())

    def test_the_watch_looks_by_itself(self):
        with patch.object(spare_voice, "LOOK_S", 0.02):
            self.load()
            self.game = True
            spare_voice._state["watch"].join(5)
        self.assertEqual(len(self.unloads()), 1)

    def test_a_game_before_the_next_request_unloads_and_the_cloud_is_tried(self):
        self.load()
        self.game, self.cloud.mode = True, "ok"
        self.assertEqual(self.client()._sync_generate("again"), final("from big:cloud"))
        self.assertEqual(len(self.unloads()), 1)

    def test_back_on_the_cloud_and_his_word_both_give_the_card_back(self):
        self.load()
        self.cloud.mode, self.now = "ok", self.now + 121
        self.client()._sync_generate("back")
        self.assertEqual(len(self.unloads()), 1)
        self.load()
        self.configure(use="main")
        self.assertFalse(spare_voice.look())
        self.assertEqual(len(self.unloads()), 2)

    def test_an_openai_server_he_started_is_left_alone(self):
        self.configure(api_type="openai")
        spare_voice._hold(spare_voice.client_of(spare_voice.settings()))
        with patch.object(spare_voice.llama_manager, "stop") as stop:
            spare_voice.unload()
        stop.assert_not_called()
        self.assertEqual(self.spare.calls, [])

    def test_vision_and_the_spare_are_never_at_once(self):
        eyes = LLMClient(base_url=self.spare.url, model="eyes", keep_alive=0)
        self.assertEqual(eyes._sync_generate_vision("look", "aGk="), final("from small"))
        self.load()
        self.assertIn("Vision waits", eyes._sync_generate_vision("look", "aGk="))
        self.assertEqual(len(self.spare.prompts), 2)


class Readings(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(spare_voice, "there is no spare voice")
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def smi(self, body):
        program = self.folder / "nvidia-smi"
        program.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        program.chmod(0o700)
        with patch.dict(os.environ, PATH=str(self.folder)):
            return gpu.free_mb()

    def test_nvidia_smi_missing_hanging_and_two_cards(self):
        with patch.dict(os.environ, PATH=str(self.folder)):
            self.assertIsNone(gpu.free_mb())
        self.assertEqual(self.smi("echo 900; echo 11000"), 11000)
        self.assertIsNone(self.smi("echo '[N/A]'"))
        self.assertIsNone(self.smi("exit 9"))
        started = time.monotonic()
        self.assertIsNone(self.smi("exec /bin/sleep 30"))
        self.assertLess(time.monotonic() - started, 10)

    def running(self, *argv, yield_to=()):
        """What gpu.game_running says of a computer with this one process."""
        with tempfile.TemporaryDirectory() as proc:
            folder = Path(proc, "7")
            folder.mkdir()
            (folder / "cmdline").write_bytes("\0".join(argv).encode() + b"\0")
            (folder / "comm").write_text("x\n", encoding="utf-8")
            (folder / "cwd").symlink_to("/")
            with patch.object(gpu, "PROC", proc):
                return gpu.game_running(yield_to)

    def test_which_processes_are_a_game(self):
        games = (("reaper", "SteamLaunch", "AppId=620", "--", "x"),
                 ("/home/k/.local/share/Steam/steamapps/common/Portal 2/portal2_linux",),
                 ("Z:\\SteamLibrary\\steamapps\\common\\Game\\Game.exe",), ("/usr/bin/gamescope", "--"),
                 ("/usr/bin/godot",))
        for argv in games:
            with self.subTest(argv=argv):
                self.assertTrue(self.running(*argv))
        for argv in (("/usr/bin/steam",), ("/usr/bin/python3", "sarah_cli.py"), ("ollama", "serve")):
            with self.subTest(argv=argv):
                self.assertFalse(self.running(*argv))
        self.assertTrue(self.running("/usr/bin/blender", yield_to=["Blender"]))
        self.assertFalse(self.running("/usr/bin/godot", "--path", gpu.AVATAR))
        with patch.object(gpu, "PROC", "/nowhere"):
            self.assertIsNone(gpu.game_running())


class HisWord(Home):
    def ctl(self, *words):
        out = io.StringIO()
        argv = ["sarah_ctl.py", "voice-model", *words]
        with patch.object(sys, "argv", argv), redirect_stdout(out), redirect_stderr(out):
            return sarah_ctl.main(), out.getvalue()

    def test_status_says_where_her_words_come_from_why_and_what_is_free_without_contacting_a_server(self):
        code, said = self.ctl("status")
        self.assertEqual(code, 0)
        for part in ("voice now: the main model", "card memory free: 12000 MB", "game running: no"):
            self.assertIn(part, said)
        self.assertEqual(self.spare.calls + self.cloud.calls, [])
        self.cloud.mode = "down"
        self.client()._sync_generate("hi")
        said = self.ctl("status")[1]
        self.assertIn("voice now: the spare, small", said)
        self.assertIn("why: the cloud model did not answer", said)

    def test_use_is_kept_in_the_config_and_doctor_and_panel_say_the_same(self):
        self.assertEqual(self.ctl("use", "spare")[0], 0)
        self.assertEqual(json.loads(Path(self.config).read_text())["spare_voice"]["use"], "spare")
        self.assertIn("why: your word", self.ctl()[1])
        self.assertIn("voice now: the spare", setup.voice_model(None)[0].text)
        self.assertIn("voice now: the spare", json.dumps(views._model()))

    def test_without_a_spare_nothing_is_changed_and_nothing_added(self):
        Path(self.config).write_text(json.dumps({"model": "big:cloud", "base_url": self.cloud.url}))
        self.assertEqual(self.ctl("use", "spare")[0], 1)
        self.assertNotIn("spare_voice", json.loads(Path(self.config).read_text()))
        self.assertEqual(setup.voice_model(None), [])
        self.assertIn("spare voice: none", self.ctl("status")[1])


class LocalOnly(Home):
    def test_local_data_stays_with_the_spare_and_away_from_the_cloud_in_both_directions(self):
        client = self.client()
        orchestrator = ToolOrchestrator(client, character_id="sarah")

        def turn(text):
            with character_scope("sarah", ASKED):
                context = assemble_character_context(None, local_model=orchestrator.local_data_allowed)
            return self.ask(orchestrator, text, context)

        turn("cloud heard this")
        self.cloud.mode = "down"
        turn("the outage begins")
        self.assertIs(orchestrator.local_data_allowed, True)
        turn("a secret for this computer")
        self.assertIn("cloud heard this", self.spare.prompts[-1])
        self.cloud.mode, self.now = "ok", self.now + 121
        turn("after the outage")
        self.assertNotIn("a secret for this computer", self.cloud.prompts[-1])
        self.assertIn("cloud heard this", self.cloud.prompts[-1])
        with character_scope("sarah", ASKED):
            kept = [turn["asked"] for turn in recent_turns("sarah", ASKED, local_model=False) if "asked" in turn]
        self.assertNotIn("a secret for this computer", json.dumps(kept))

    def test_a_request_put_together_here_never_goes_to_the_cloud(self):
        self.cloud.mode = "down"
        client = self.client()
        client._sync_generate("open the window")
        self.cloud.mode, self.cloud.calls = "ok", []
        orchestrator = ToolOrchestrator(client, character_id="sarah")
        self.assertIs(orchestrator.local_data_allowed, True)
        self.now += 500  # the two minutes end between the context and the request
        self.assertEqual(self.ask(orchestrator, "go on", "SECRET"), "from small")
        self.assertEqual(self.cloud.calls, [])
        self.game = True
        spare_voice._state["until"] = self.now + 100
        orchestrator.local_data_allowed = None
        self.assertIs(orchestrator.local_data_allowed, True)
        self.assertTrue(self.ask(orchestrator, "go on", "SECRET").startswith("Error:"))
        self.assertEqual(self.cloud.calls, [])


if __name__ == "__main__":
    unittest.main()
