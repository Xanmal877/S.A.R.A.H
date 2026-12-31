#!/usr/bin/env python3
"""Measure a small and a big made-up state (#119): measure_speed.py WORK_DIR [--daemon-seconds 120].

Every measurement runs in a child with HOME and SARAH_STATE_DIR inside WORK_DIR, its network
closed and the model replaced, so no model is ever queried."""
import argparse
import asyncio
import itertools
import json
import os
from pathlib import Path
import resource
import shutil
import socket
import statistics
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
RUNS = 5
SETTLE_S = 40  # start-up work, the first round and the daily sweep at 30 s
ASKED = "what did I say about the garden backup"
DAEMON_IMPORTS = "import main, modules.tools.tool_orchestrator, mainAgent"


def guard():
    """No socket leaves and no model request is made."""
    def closed(*args, **kwargs):
        raise OSError(101, "no network while measuring")

    socket.socket.connect = socket.socket.connect_ex = closed
    from modules.llmClient import LLMClient

    rounds = itertools.count(1)
    LLMClient._send = lambda self, prompt, decision: json.dumps(
        {"final_answer": f"Nothing new to report, round {next(rounds)}."})
    LLMClient.probe = lambda self: "ok"


def timed(function, runs=RUNS) -> list:
    function()  # first call pays the imports; process start is measured on its own
    out = []
    for _ in range(runs):
        started = time.perf_counter()
        function()
        out.append((time.perf_counter() - started) * 1000)
    return out


def child_calls() -> dict:
    guard()
    import sarah_ctl
    from agents.sarah import SarahAgent
    from modules import briefing, digest
    from modules.context import assemble_character_context
    from modules.memory.episodic_memory import get_episodic_store
    from modules.memory.semantic_memory import get_semantic_store
    from modules.panel import views
    from modules.soul.identity_state.identity_state import active_person_id
    from datetime import datetime

    agent = SarahAgent()
    machine = agent.stateMachine
    active_person_id.set("local:operator")

    def unattended():
        decided, focus = machine._goal_focus()
        title = decided["selected"]["title"] if decided and decided["selected"] else None
        machine._autonomous_prompt(machine._autonomous_world_state(title), focus)

    def store_memory():
        get_episodic_store("sarah").record("task", "Watered the made-up garden.")
        get_semantic_store("sarah").assert_fact("watered", f"at {time.monotonic()}")

    return {
        "chat prompt": timed(lambda: assemble_character_context(agent, local_model=True, request=ASKED)),
        "unattended prompt": timed(unattended),
        "store a memory": timed(store_memory),
        "panel refresh": timed(lambda: views.state(sarah_ctl, "sarah")),
        "daily digest": timed(lambda: digest.build("sarah", sarah_ctl._shift_history)),
        "briefing": timed(lambda: briefing.build("sarah", datetime.now())),
    }


def child_chat():
    """A one-line chat that ends at the model call."""
    guard()
    from modules.llmClient import LLMClient

    LLMClient._send = lambda self, prompt, decision: os._exit(0)
    import sarah_cli

    asyncio.run(sarah_cli.run_single_command(ASKED))
    raise SystemExit("the model call was never reached")


def child_backup() -> dict:
    guard()
    from modules import auto_backup

    base = auto_backup.folder()

    def once():
        auto_backup.private_dirs(base)
        partial = base / f"{auto_backup.utc_now():%Y%m%dT%H%M%SZ}-auto.partial"
        if problem := auto_backup._make(base, partial, auto_backup.utc_now()):
            raise SystemExit(problem)
        shutil.rmtree(partial)

    return {"backup with drill": timed(once)}


def _io_bytes() -> int:
    """The larger of what reached the disk and what was handed to write calls
    (the first stays 0 on a memory file system)."""
    found = dict(line.split(": ") for line in Path("/proc/self/io").read_text().splitlines())
    return max(int(found["write_bytes"]), int(found["wchar"]))


def _rss_mb() -> float:
    pages = int(Path("/proc/self/statm").read_text().split()[1])
    return pages * resource.getpagesize() / 2 ** 20


def child_daemon(seconds: float) -> dict:
    """The real loop on a real clock; hive, avatar and model are stand-ins."""
    guard()
    from agents.sarah import SarahAgent
    import modules.tools.init_tools  # noqa: F401 - as the daemon does

    async def nothing(*args):
        return None

    agent = SarahAgent()
    agent._start_hive = agent._start_avatar_bridge = nothing

    async def watch():
        task = asyncio.create_task(agent.Run())
        await asyncio.sleep(SETTLE_S)
        cpu, written = time.process_time(), _io_bytes()
        await asyncio.sleep(seconds - SETTLE_S)
        found = (time.process_time() - cpu, _io_bytes() - written, _rss_mb())
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return found

    with open(os.devnull, "w") as quiet:
        sys.stdout, out = quiet, sys.stdout
        try:
            cpu, written, rss = asyncio.run(watch())
        finally:
            sys.stdout = out
    span = seconds - SETTLE_S
    return {"daemon CPU % of a core": cpu / span * 100, "daemon tick CPU ms": cpu / span * 1000,
            "daemon writes MB/h": written / span * 3600 / 2 ** 20, "daemon RSS MB": rss}


def isolated(home: Path, *args, **kwargs):
    env = {"HOME": str(home), "SARAH_STATE_DIR": str(home / ".sarah"), "PATH": os.environ["PATH"],
           "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(home)}
    done = subprocess.run([sys.executable, "-B", *args], cwd=REPO, env=env, capture_output=True,
                          text=True, timeout=kwargs.get("timeout", 900))
    if done.returncode not in (0, *kwargs.get("also", ())):
        raise SystemExit(f"{args} failed ({done.returncode}):\n{done.stderr[-3000:]}")
    return done


def process_ms(home, *args, **kwargs) -> list:
    out = []
    for _ in range(RUNS):
        started = time.perf_counter()
        isolated(home, *args, **kwargs)
        out.append((time.perf_counter() - started) * 1000)
    return out


def child(home, name, *extra) -> dict:
    done = isolated(home, __file__, "--child", name, *extra)
    return json.loads(done.stdout.splitlines()[-1])


def measure(home: Path, seconds: float) -> dict:
    rows = {"start: sarah_ctl status": process_ms(home, "sarah_ctl.py", "status", also=(1, 3)),
            "start: chat to model call": process_ms(home, __file__, "--child", "chat")}
    rows.update(child(home, "calls"))
    rows["open every store"] = process_ms(home, "-m", "modules.restore_drill")
    if seconds:
        daemon = child(home, "daemon", "--daemon-seconds", str(seconds))
        empty = isolated(home, "-c", f"{DAEMON_IMPORTS}\nprint(open('/proc/self/statm').read())")
        base = int(empty.stdout.split()[1]) * resource.getpagesize() / 2 ** 20
        daemon["daemon memory above imports MB"] = daemon.pop("daemon RSS MB") - base
        rows.update({name: [value] for name, value in daemon.items()})
    rows.update(child(home, "backup"))
    return rows


def table(small: dict, big: dict) -> str:
    def cell(values):
        return f"{statistics.median(values):9.1f} {max(values):9.1f}"

    lines = [f"{'measurement (ms unless named)':34} {'small med':>9} {'worst':>9} {'big med':>9} {'worst':>9}"]
    lines += [f"{name:34} {cell(small[name])} {cell(big[name])}" for name in big]
    return "\n".join(lines)


def parent(work: Path, seconds: float, keep: bool):
    print(f"load average before: {os.getloadavg()}")
    results = []
    for name, years in (("small", 0), ("big", 2)):
        home = work / name
        shutil.rmtree(home, ignore_errors=True)
        home.mkdir(parents=True)
        isolated(home, str(REPO / "scripts" / "make_big_state.py"), str(home / ".sarah"),
                 "--years", str(years))
        results.append(measure(home, seconds))
        if not keep:
            shutil.rmtree(home)
    print(table(*results))
    print(f"load average after: {os.getloadavg()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", nargs="?")
    parser.add_argument("--daemon-seconds", type=float, default=160,
                        help="the first 40 s are not counted; 0 skips the daemon")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--child", choices=("calls", "chat", "backup", "daemon"))
    args = parser.parse_args()
    if args.child == "chat":
        child_chat()
    elif args.child:
        found = (child_daemon(args.daemon_seconds) if args.child == "daemon"
                 else {"calls": child_calls, "backup": child_backup}[args.child]())
        print(json.dumps(found))
    else:
        parent(Path(args.work).resolve(), args.daemon_seconds, args.keep)


if __name__ == "__main__":
    main()
