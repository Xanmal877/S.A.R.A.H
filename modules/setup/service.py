"""systemd --user, the daemon's heartbeat and the doctor's findings."""
import json
import os

from modules.setup import unit
from modules.setup.system import Failed

WAIT_S = 90
RUNNING = ("active", "activating", "reloading")


def systemctl(host, *args):
    return host.run(["systemctl", "--user", *args], timeout=90)


def need_session(host) -> None:
    code, output = systemctl(host, "show-environment")
    if code:
        reason = (output.strip().splitlines() or ["no reason given"])[0]
        raise Failed(f"There is no systemd user session here ({reason}), so there is no service to manage. "
                     "Run this from your own desktop login, or start her by hand with "
                     "./sarah_daemon.sh start.")


def _answer(host, question) -> str:
    lines = systemctl(host, question, unit.NAME)[1].strip().splitlines()
    return lines[-1] if lines else "unknown"


def state(host) -> str:
    return _answer(host, "is-active")


def enabled(host) -> str:
    return _answer(host, "is-enabled")


def manual_pids(host) -> list:
    """Daemons from this checkout, found in /proc."""
    main = str(host.checkout / "main.py")
    found = []
    for entry in host.proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
            if not (os.path.basename(argv[0]).startswith(b"python") and argv[-1].endswith(b"main.py")):
                continue
            script = os.path.join(os.readlink(entry / "cwd"), os.fsdecode(argv[-1]))
        except OSError:
            continue
        if os.path.realpath(script) == main:
            found.append(int(entry.name))
    return sorted(found)


def need_no_manual_daemon(host) -> None:
    if state(host) not in RUNNING and (pids := manual_pids(host)):
        raise Failed(f"She is already running outside the service (PID {pids[0]}). "
                     "Stop that first: ./sarah_daemon.sh stop, or end main.py in its terminal.")


def stop(host) -> None:
    host.must(["systemctl", "--user", "stop", unit.NAME], "Stopping the service", timeout=90)


def start(host) -> None:
    """Returns once she has written a new heartbeat."""
    since = host.boottime()
    systemctl(host, "reset-failed", unit.NAME)
    host.must(["systemctl", "--user", "restart", unit.NAME], "Starting the service", timeout=90)
    while True:
        now_state = state(host)
        tick = (host.heartbeat() or {}).get("tick_boottime")
        if type(tick) in (int, float) and tick >= since and now_state == "active":
            return
        if now_state == "failed" or host.boottime() - since >= WAIT_S:
            break
        host.sleep(2)
    raise Failed(f"She did not come up within {WAIT_S} s (the service is {now_state}, "
                 f"with no new heartbeat).{_journal(host)}")


def _journal(host) -> str:
    code, output = host.run(["journalctl", "--user", "-u", unit.NAME, "-n", "15", "--no-pager"],
                            timeout=30)
    return f"\nLast log lines:\n{output.strip()}" if not code and output.strip() else ""


def report_problems(host) -> None:
    output = host.run([host.python, "-B", host.checkout / "sarah_ctl.py", "doctor", "--json"],
                      cwd=host.checkout, timeout=120)[1]
    try:
        found = [finding for group in json.loads(output)["groups"] for finding in group["findings"]
                 if finding["level"] == "problem"]
    except (ValueError, KeyError, TypeError):
        host.say("The doctor could not run; try: sarah_ctl.py doctor")
        return
    if not found:
        host.say("The doctor finds no problem.")
    for finding in found:
        host.say(f"problem: {finding['text']}")
        if finding.get("fix"):
            host.say(f"  fix: {finding['fix']}")
