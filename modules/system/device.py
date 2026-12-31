"""What this computer is and what it can do right now (AUTO-04). Each entry is read from the
machine itself; one that cannot be read is "not known", never a guess."""
import platform
import shutil
from pathlib import Path

import psutil

from modules import operator_stop, quiet_hours

UNKNOWN = "not known"
CHASSIS = Path("/sys/class/dmi/id/chassis_type")
CPUINFO = Path("/proc/cpuinfo")
DRM = Path("/sys/class/drm")
# SMBIOS chassis types.
_KINDS = {**dict.fromkeys((3, 4, 5, 6, 7, 13, 15, 16, 24, 35, 36), "desktop"),
          **dict.fromkeys((8, 9, 10, 14, 31, 32), "laptop")}


def _kind():
    return _KINDS.get(int(CHASSIS.read_text(encoding="ascii")))


def _system():
    return f"{platform.system()} {platform.release()} {platform.machine()}"


def _processor():
    for line in CPUINFO.read_text(encoding="utf-8", errors="replace").splitlines():
        name, _, value = line.partition(":")
        if name.strip() == "model name":
            return f"{' '.join(value.split())[:80]}, {psutil.cpu_count()} threads"
    return None


def _memory():
    return f"{psutil.virtual_memory().total / 1024 ** 3:.0f} GB"


def _screens():
    states = [path.read_text(encoding="ascii").strip() for path in DRM.glob("card*-*/status")]
    return ("yes" if "connected" in states else "no") if states else None


def _network():
    from modules.system import check_machine  # it reads its records with modules.observation

    return "up" if check_machine._network()["up"] else "down"


def _power():
    found = psutil.sensors_battery()
    if found is None or found.power_plugged is None:
        return None
    return "mains" if found.power_plugged else f"battery, {round(found.percent)}%"


def _notices():
    return "yes" if shutil.which("notify-send") else "no"


def _own_rounds():
    if operator_stop.is_stopped():
        return "held: the operator stopped her"
    why = quiet_hours.quiet()
    return f"held: {why}" if why else "allowed"


# What it is, then what it can do now.
READERS = (("kind", _kind), ("system", _system), ("processor", _processor), ("memory", _memory),
           ("screens", _screens), ("network", _network), ("power", _power),
           ("desktop notices", _notices), ("own rounds", _own_rounds))


def _one(reader) -> str:
    try:
        return reader() or UNKNOWN
    except Exception:  # noqa: BLE001 - an unreadable entry is "not known"
        return UNKNOWN


def facts() -> tuple:
    return tuple((name, _one(reader)) for name, reader in READERS)
