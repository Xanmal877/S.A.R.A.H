"""One read-only look at the machine (#148). The model names a topic from TOPICS and nothing else."""
import os
import re
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import psutil

TOOL = "check_machine"
TIMEOUT_S = 5
HOME = "{home}"
NET = Path("/sys/class/net")
BIGGEST = 8
_ZONE = re.compile(r"[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+){0,2}")
_SENSOR = re.compile(r"[a-z0-9_\-]{1,32}")


class Unavailable(Exception):
    """One sentence on why this machine cannot answer."""


def _day(path: str):
    try:
        return datetime.fromtimestamp(os.stat(path).st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return None


def _clock(done):
    fields = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    synced = {"yes": True, "no": False}.get(fields.get("NTPSynchronized"))
    if done.returncode or synced is None:
        return None
    found = {"time": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"), "synchronised": synced}
    zone = fields.get("Timezone", "")
    if _ZONE.fullmatch(zone):
        found["zone"] = zone
    return found


def _updates(count: int, lists: str) -> dict:
    day = _day(lists)
    return {"pending": count, **({"package_lists_from": day} if day else {})}


def _pacman(done):
    # pacman -Qu ends with 1 and says nothing when there is nothing to update.
    if done.returncode and (done.returncode != 1 or done.stdout.strip() or done.stderr.strip()):
        return None
    rows = [line for line in done.stdout.splitlines() if " -> " in line and "[ignored]" not in line]
    return _updates(len(rows), "/var/lib/pacman/sync")


def _apt(done):
    if done.returncode or not re.search(r"^\d+ upgraded, \d+ newly installed", done.stdout, re.M):
        return None
    return _updates(sum(line.startswith("Inst ") for line in done.stdout.splitlines()), "/var/lib/apt/lists")


def _folders(done):
    home = done.args[-1]
    sizes, asked = [], False
    for row in done.stdout.split("\0"):
        kilobytes, _, path = row.partition("\t")
        name = os.path.basename(path)
        asked |= kilobytes.isdigit() and path == home
        if kilobytes.isdigit() and os.path.dirname(path) == home and name.isprintable() and len(name) <= 100:
            sizes.append((int(kilobytes), name))
    if not sizes and not asked:
        return None
    biggest = [{"name": name, "gb": round(size / 1024 ** 2, 2)}
               for size, name in sorted(sizes, reverse=True)[:BIGGEST]]
    return {"biggest": biggest, **({"incomplete": "some folders could not be read"} if done.returncode else {})}


def _network() -> dict:
    try:
        links = [link for link in NET.iterdir() if (link / "device").exists()]
    except OSError:
        raise Unavailable("this machine does not list its network devices") from None
    kinds = set()
    for link in links:
        try:
            up = (link / "operstate").read_text(encoding="ascii").strip() == "up"
        except (OSError, ValueError):
            continue
        if up:
            kinds.add("wifi" if (link / "wireless").exists()
                      else "mobile" if link.name.startswith("ww") else "wired")
    return {"up": bool(kinds), "kinds": sorted(kinds)}


def _battery() -> dict:
    read = getattr(psutil, "sensors_battery", None)
    try:
        found = read() if read else None
    except OSError:
        found = None
    if found is None:
        raise Unavailable("this machine has no battery that can be read")
    plugged = {} if found.power_plugged is None else {"plugged_in": bool(found.power_plugged)}
    return {"percent": round(found.percent), **plugged}


def _temperatures() -> dict:
    read = getattr(psutil, "sensors_temperatures", None)
    sensors = {}
    for chip, rows in (read() if read else {}).items():
        values = [r.current for r in rows if isinstance(r.current, (int, float)) and -40 < r.current < 200]
        if values and _SENSOR.fullmatch(chip):
            sensors[chip] = round(max(values))
    if not sensors:
        raise Unavailable("this machine has no temperature sensor that can be read")
    return {"highest_c": max(sensors.values()), "sensors_c": sensors}


def _uptime() -> dict:
    boot = psutil.boot_time()
    return {"uptime_hours": round((time.time() - boot) / 3600, 1),
            "last_boot": datetime.fromtimestamp(boot).strftime("%Y-%m-%d %H:%M")}


class Topic(NamedTuple):
    cloud: bool  # False: names things kept here, so only a local model, and never unattended
    read: object = None
    programs: tuple = ()  # (argv, parser); the first program installed is the one used


TOPICS = {
    "clock": Topic(True, programs=((("timedatectl", "show"), _clock),)),
    "network": Topic(True, read=_network),
    "battery": Topic(True, read=_battery),
    "temperatures": Topic(True, read=_temperatures),
    "updates": Topic(True, programs=((("pacman", "-Qu"), _pacman),
                                     (("apt-get", "--simulate", "dist-upgrade"), _apt))),
    "uptime": Topic(True, read=_uptime),
    "folders": Topic(False, programs=((("du", "-x", "-k", "-0", "--max-depth=1", "--", HOME), _folders),)),
}


def private(tool: str, args) -> bool:
    """Whether this call names things kept here."""
    what = args.get("what") if tool == TOOL and isinstance(args, dict) else None
    return isinstance(what, str) and what in TOPICS and not TOPICS[what].cloud


def _run(programs: tuple) -> dict:
    found = next(((argv, parse) for argv, parse in programs if shutil.which(argv[0])), None)
    if found is None:
        names = [argv[0] for argv, _ in programs]
        missing = f"neither {' nor '.join(names)} is" if len(names) > 1 else f"{names[0]} is not"
        raise Unavailable(f"{missing} installed on this machine")
    argv, parse = found
    # du does not follow a link it is given.
    argv = [os.path.realpath(os.path.expanduser("~")) if part == HOME else part for part in argv]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=TIMEOUT_S,
                              stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})
    except subprocess.TimeoutExpired:
        raise Unavailable(f"{argv[0]} did not answer within {TIMEOUT_S} seconds") from None
    except OSError:
        raise Unavailable(f"{argv[0]} could not be started") from None
    answer = parse(done)
    if answer is None:
        raise Unavailable(f"what {argv[0]} answered could not be read")
    return answer


def check_machine(what: str):
    topic = TOPICS.get(what) if isinstance(what, str) else None
    if topic is None:
        return f"Error: what must be one of {', '.join(TOPICS)}."
    try:
        return topic.read() if topic.read else _run(topic.programs)
    except Unavailable as why:
        return f"Error: {why}."
    except (OSError, ValueError, TypeError, OverflowError, psutil.Error):
        return f"Error: {what} could not be read on this machine."
