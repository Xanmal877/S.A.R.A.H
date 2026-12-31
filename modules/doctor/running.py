"""The daemon, its service unit and what it listens on, from /proc and the unit file."""
import ipaddress
import os
from pathlib import Path
import socket
import time

from modules import operator_stop, watchdog
from modules.doctor.finding import note, ok, plain_name, problem, warning
from modules.hive import config

UNIT = "sarah.service"
MDNS_PORT = 5353
AVATAR_PORTS = (8791, 8792)


def _argv(env, pid) -> list:
    try:
        return (env.proc / str(pid) / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    except OSError:
        return []


def _runs_this_checkout(env, pid) -> bool:
    argv = _argv(env, pid)
    if len(argv) < 2 or not os.path.basename(argv[0]).startswith(b"python"):
        return False
    script = os.fsdecode(argv[-1])
    if os.path.basename(script) != "main.py":
        return False
    try:
        script = os.path.join(os.readlink(env.proc / str(pid) / "cwd"), script)
    except OSError:
        pass
    return os.path.realpath(script) == str(env.checkout / "main.py")


def _pids(env) -> list:
    return sorted(int(path.name) for path in env.proc.iterdir() if path.name.isdigit())


def daemon_pids(env) -> list:
    return [pid for pid in _pids(env) if _runs_this_checkout(env, pid)]


def daemon(env):
    pids = daemon_pids(env)
    if len(pids) > 1:
        return problem(f"More than one daemon is running (PIDs {', '.join(map(str, pids))}).",
                       "systemctl --user stop sarah.service; ./sarah_daemon.sh stop")
    if not pids:
        return note("The daemon is not running.", "systemctl --user start sarah.service")
    return _heartbeat(env, pids[0])


def _heartbeat(env, pid):
    record = watchdog.heartbeat_snapshot(env.heartbeat)
    restart = "systemctl --user restart sarah.service"
    if record is None or record.get("pid") != pid:
        return warning(f"The daemon is running (PID {pid}) but has written no heartbeat yet.", restart)
    age = time.clock_gettime(time.CLOCK_BOOTTIME) - record["tick_boottime"]
    if not 0 <= age <= 3 * watchdog.DEFAULT_HEARTBEAT_INTERVAL_S:
        return problem(f"The daemon (PID {pid}) looks stuck: its heartbeat is {age:.0f}s old.", restart)
    degraded, outcomes = watchdog.component_outcomes(record)
    text = f"The daemon is running (PID {pid}), heartbeat {age:.0f}s old"
    if degraded:
        return warning(f"{text}, with failing parts: {outcomes}.", "journalctl --user -u sarah.service")
    return ok(text + ".")


def stop_latch(env):
    if operator_stop.current() is None:
        return ok("No operator stop is set.")
    return note("The operator stop is set, so tools and autonomous work are halted.", "sarah_ctl.py resume")


def _unit_checkout(env, text) -> Path | None:
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "WorkingDirectory":
            return Path(os.path.realpath(value.strip().replace("%h", str(env.user_home))))
    return None


def service_unit(env):
    units = env.user_home / ".config/systemd/user"
    install = "install the unit as README.md describes, then systemctl --user daemon-reload"
    try:
        text = (units / UNIT).read_text(encoding="utf-8")
    except FileNotFoundError:
        return note("The user service is not installed.", install)
    found = []
    if _unit_checkout(env, text) != env.checkout:
        found.append(warning("The user service starts a different copy of Sarah than this one.", install))
    if not any(os.path.lexists(path / UNIT) for path in units.glob("*.wants")):
        found.append(note("The user service is installed but not enabled.",
                          "systemctl --user enable --now sarah.service"))
    return found or ok("The user service is installed, enabled and points to this checkout.")


def _family(env, roots) -> list:
    parents = {}
    for pid in _pids(env):
        try:
            line = (env.proc / str(pid) / "stat").read_bytes()
            parents[pid] = int(line.rsplit(b")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
    family = set(roots)
    while more := {pid for pid, parent in parents.items() if parent in family} - family:
        family |= more
    return sorted(family)


def _inodes(env, pid) -> dict:
    """{socket inode: process name} for one process; empty when it has just exited."""
    try:
        name = (env.proc / str(pid) / "comm").read_text().strip()
        entries = list((env.proc / str(pid) / "fd").iterdir())
    except FileNotFoundError:
        return {}
    found = {}
    for entry in entries:
        try:
            target = os.readlink(entry)
        except FileNotFoundError:
            continue
        if target.startswith("socket:["):
            found[target[8:-1]] = plain_name(name)
    return found


def _address(text) -> tuple:
    host, port = text.split(":")
    raw = bytes.fromhex(host)
    raw = b"".join(raw[i:i + 4][::-1] for i in range(0, len(raw), 4))
    family = socket.AF_INET if len(raw) == 4 else socket.AF_INET6
    return socket.inet_ntop(family, raw), int(port, 16)


def listeners(env, pids) -> list:
    """(protocol, address, port, process) for every listening TCP and unconnected UDP socket."""
    owned = {}
    for pid in _family(env, pids):
        owned.update(_inodes(env, pid))
    found = set()
    for table, state in (("tcp", "0A"), ("tcp6", "0A"), ("udp", "07"), ("udp6", "07")):
        path = env.proc / "net" / table
        if not path.exists():
            continue
        for line in path.read_text().splitlines()[1:]:
            fields = line.split()
            if fields[3] == state and fields[9] in owned:
                found.add((table[:3].upper(), *_address(fields[1]), owned[fields[9]]))
    return sorted(found)


def _loopback(host) -> bool:
    address = ipaddress.ip_address(host)
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def _hive_ready() -> bool:
    return bool(config.load_secret()) and config.has_tls_cert()


def _listener(settings, protocol, host, port, name):
    shown = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
    what = f"{protocol} {shown} ({name})"
    if _loopback(host):
        uses = {settings.get("llama_port"): "the local model server", **dict.fromkeys(AVATAR_PORTS, "the avatar")}
        return ok(f"{what} is reachable from this machine only, for {uses.get(port, 'local use')}.")
    if protocol == "UDP" and port == MDNS_PORT:
        return note(f"{what} is open to the local network so hive peers can find each other.")
    if protocol == "TCP" and port == settings.get("port") and _hive_ready():
        return note(f"{what} is open to other machines for hive peers.")
    return problem(f"{what} is open to other machines and nothing Sarah does explains it.",
                   "stop Sarah, then find out what opened it before starting her again")


def open_sockets(env):
    pids = daemon_pids(env)
    if not pids:
        return note("No daemon is running, so it listens on nothing.")
    settings = config.load_config()
    found = [_listener(settings, *row) for row in listeners(env, pids)]
    return found or ok("The daemon listens on nothing.")


CHECKS = (daemon, stop_latch, service_unit)
