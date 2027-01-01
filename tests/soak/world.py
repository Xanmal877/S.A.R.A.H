"""Everything outside the daemon: a scripted model, fake tools, a full disk and damaged files.
Nothing here touches the network or runs a program."""
import asyncio
import builtins
import errno
import io
import functools
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys

import requests

from tests.soak.clock import CLOCK

MODEL = "gemma4:e4b"
AUTONOMOUS_MARK = "in your autonomous loop"
OBSERVE = ("list_failed_services", "get_system_info", "get_recent_changes", "list_containers",
           "retrieve_memory", "get_identity_summary", "media_status", "list_media_players",
           "list_inbox", "get_recent_logs")
PROPOSABLE = (("run_command", {"command": "systemctl restart example"}),
              ("restart_service", {"service": "example"}))


def _no(*_args, **_kwargs):
    raise OSError(errno.ENETUNREACH, "the soak has no network and runs no program")


async def _no_async(*args, **kwargs):
    _no()


def isolate():
    """No socket, no child process."""
    socket.socket.connect = socket.socket.connect_ex = _no
    real_popen = subprocess.Popen.__init__

    def popen(self, args, *rest, **kwargs):
        if list(args)[:1] != [sys.executable]:  # the restore drill's own checker
            _no()
        real_popen(self, args, *rest, **kwargs)

    subprocess.Popen.__init__ = popen
    asyncio.create_subprocess_exec = asyncio.create_subprocess_shell = _no_async
    real_which = shutil.which
    shutil.which = lambda name, *a, **k: "/usr/bin/notify-send" if name == "notify-send" else real_which(name, *a, **k)


class _Response:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"{self.status_code}", response=self)


class Model:
    """Answers like a model server, with the faults a real one has."""

    def __init__(self, rng, observer):
        self.rng, self.observer, self.down = rng, observer, False

    def install(self):
        model = self

        def request(_session, method, url, json=None, **_kwargs):
            return model.answer(url, json or {})

        requests.Session.request = request

    def answer(self, url, payload):
        if self.down:
            raise requests.exceptions.ConnectionError("model away")
        if url.endswith("/api/tags"):
            return _Response({"models": [{"name": MODEL}]})
        if "images" in payload:
            self.observer.model_request("vision", payload["prompt"])
            return _Response({"response": "An editor with a text file open.", "prompt_eval_count": 300,
                              "eval_count": 12})
        prompt = payload["prompt"]
        kind = "autonomous" if AUTONOMOUS_MARK in prompt else "chat"
        self.observer.model_request(kind, prompt)
        return self._reply(prompt, self._decide(prompt, kind))

    def _reply(self, prompt, text):
        roll = self.rng.random()
        if roll < 0.02:
            return _Response({}, 429, {"Retry-After": str(self.rng.choice((30, 600)))})
        if roll < 0.03:
            return _Response({}, 500)
        if roll < 0.04:
            CLOCK.advance(120)
            raise requests.exceptions.Timeout("slow")
        if roll < 0.07:
            text = self.rng.choice(("{not json", "", "[1]", '{"tool": 5}'))
        return _Response({"response": text, "prompt_eval_count": len(prompt) // 4,
                          "eval_count": len(text) // 4})

    def _decide(self, prompt, kind):
        if "\nTOOL: " in prompt:
            return self._final()
        if kind == "chat":
            return self._chat(re.split(r"\n(?:Request|He says to you): ", prompt)[-1])
        roll = self.rng.random()
        if roll < 0.55:
            return json.dumps({"tool": self.rng.choice(OBSERVE), "args": {}})
        if roll < 0.62:
            tool, args = self.rng.choice(PROPOSABLE)
            return json.dumps({"tool": "propose_action", "args": {
                "tool": tool, "args": json.dumps(args), "rationale": "seen in the logs",
                "ttl_seconds": 86400}})
        if roll < 0.63:
            return json.dumps({"tool": "send_notification", "args": {"title": "look"}})
        return self._final()

    def _chat(self, request):
        said = request.split("\n", 1)[0]
        calls = {"remember": ("remember_fact", {"topic": f"topic-{self.rng.randrange(40)}", "value": said}),
                 "todo": ("add_inbox_item", {"text": said}),
                 "tell me": ("send_notification", {"title": "asked", "message": said}),
                 "note this": ("record_episode", {"kind": "event", "content": said})}
        for start, (tool, args) in calls.items():
            if said.startswith(start):
                return json.dumps({"tool": tool, "args": args})
        return self._final()

    def _final(self):
        roll = self.rng.random()
        if roll < 0.02:
            text = "very long " * 3000
        elif roll < 0.2:
            text = "All quiet, nothing to report."
        else:
            text = f"I looked; item {self.rng.randrange(10 ** 9)} seems fine. Next: check it again later."
        return json.dumps({"final_answer": text})


def _fake(name, real, ran):
    @functools.wraps(real)  # a tool of another shape is refused as broken and never runs
    def fake(**kwargs):
        ran.append((name, json.dumps(kwargs, sort_keys=True)))
        return f"{name}: ok, nothing unusual."

    return fake


def fake_tools(registry, ran):
    """Every tool that would touch the machine answers from a script; her own stores stay real."""
    for name, info in registry.get_all_tools().items():
        module = getattr(info["func"], "__module__", "") or ""
        if module.startswith(("modules.memory", "modules.inbox", "modules.soul")) or name == "send_notification":
            continue

        info["func"] = _fake(name, info["func"], ran)


class Disk:
    """While full, writes under the state root fail the way ENOSPC does."""

    def __init__(self, root):
        self.root, self.full = str(root), False

    def install(self):
        real_open, real_fsync, real_connect = io.open, os.fsync, sqlite3.connect

        def no_space():
            raise OSError(errno.ENOSPC, "No space left on device")

        def guarded_open(file, mode="r", *args, **kwargs):
            if self.full and set(mode) & set("wax+") and str(file).startswith(self.root):
                no_space()
            return real_open(file, mode, *args, **kwargs)

        def fsync(fd):
            if self.full:
                no_space()
            return real_fsync(fd)

        def connect(*args, **kwargs):
            if self.full:
                raise sqlite3.OperationalError("database or disk is full")
            return real_connect(*args, **kwargs)

        builtins.open = io.open = guarded_open
        os.fsync, sqlite3.connect = fsync, connect
