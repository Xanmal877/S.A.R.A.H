"""Python, packages and the config file."""
import difflib
from importlib import metadata
from importlib.machinery import PathFinder
from importlib.util import find_spec
import json
from pathlib import Path
import re
import shutil
import sys

from modules import spare_voice
from modules.doctor.finding import note, ok, plain_name, problem, warning
from modules.hive import config
from modules.robotics.config import DEFAULT_ROBOTICS_CONFIG
from modules.soul.goals import wants
from modules.workers import config as workers_config
from modules.setup.env import BASE, FEATURES as SETUP_FEATURES, LOCKED_PYTHONS, canonical, lock_of, locked_pins

MIN_PYTHON = (3, 11)
REQUIRED = ("PIL", "psutil", "requests", "zeroconf")
FEATURES = (
    ("Voice", ("numpy", "sounddevice", "faster_whisper", "openwakeword", "piper"),
     "numpy sounddevice faster-whisper openwakeword piper-tts"),
    ("The browser", ("playwright", "playwright_stealth"), "playwright playwright-stealth"),
    ("Discord", ("discord", "dotenv", "ollama", "yt_dlp", "aiohttp", "pytz"), "-r discord/requirements.txt"),
)
LOCKED_LISTS = (BASE, *SETUP_FEATURES.values(), "discord/requirements.txt")
NOT_COMPARED = {"pip"}
CAPTURE_PROGRAMS = ("spectacle", "grim", "gnome-screenshot")


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _positive(value):
    return type(value) in (int, float) and value > 0


def _count(value):
    return type(value) is int and value > 0


def _port(value):
    return type(value) is int and 0 < value < 65536


def _flag(value):
    return type(value) is bool


def _one_of(*allowed):
    return lambda value: isinstance(value, str) and value in allowed


def _optional(fits):
    return lambda value: value is None or fits(value)


def _responsibilities(value) -> bool:
    return isinstance(value, list) and all(
        isinstance(entry, str) and entry.split(":", 1)[0] in wants.KINDS for entry in value)


SCHEMA = {
    "responsibilities": (_responsibilities, f"a list of \"kind\" or \"kind:subject\"; kinds: {', '.join(wants.KINDS)}"),
    "role": (_one_of("peer", "core"), "peer or core"),
    "port": (_port, "a port number"),
    "node_name": (_optional(_text), "a name or null"),
    "poll_interval": (_positive, "a number of seconds"),
    "model": (_text, "a model name"),
    "api_type": (_one_of("ollama", "openai", "openai-codex", "hermes", "ollama-cloud"),
                 "ollama, openai, openai-codex, hermes or ollama-cloud"),
    "base_url": (_optional(_text), "an address or null"),
    "num_ctx": (_optional(_count), "a number of tokens or null"),
    "auto_start_llama_server": (_flag, "true or false"),
    "llama_model_path": (_text, "a file path"),
    "llama_port": (_port, "a port number"),
    "workers": (lambda value: isinstance(value, dict), "a group of workers"),
    "at_once": (lambda value: _count(value) and value <= workers_config.AT_ONCE_MOST,
                f"a number of jobs, at most {workers_config.AT_ONCE_MOST}"),
}
SECTIONS = {
    "spare_voice": {
        "model": (_text, "a model name"), "api_type": (_one_of("ollama", "openai"), "ollama or openai"),
        "base_url": (_text, "an address on this computer"), "when": (_one_of("offline"), "offline"),
        "limits": (lambda value: isinstance(value, dict), "a group of numbers"),
        "yield_to": (lambda value: isinstance(value, list), "a list of program names"),
        "use": (_one_of("main", "spare", "auto"), "main, spare or auto"),
        "num_ctx": (_count, "a number of tokens"),
    },
    "inner_world": {"enabled": (_flag, "true or false; her home is on unless false")},
    "web": {"alone": (_flag, "true or false; she may look things up alone unless false")},
    "robotics": dict(zip(DEFAULT_ROBOTICS_CONFIG, (
        (_flag, "true or false"), (_one_of("sim", "hardware"), "sim or hardware"),
        (_text, "a device path"), (_count, "a number")))),
}


def python_version(env):
    have = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info[:2] >= MIN_PYTHON:
        return ok(f"Python {have} is new enough.")
    return problem(f"Python {have} is too old; {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer is needed.",
                   "python3 -m venv .venv && .venv/bin/pip install -r requirements.txt")


def _installed(env, name) -> bool:
    """Looks in the project environment the daemon uses, or in this Python without one."""
    sites = [str(path) for path in env.checkout.glob(".venv/lib/python*/site-packages")]
    if sites:
        return PathFinder.find_spec(name, sites) is not None
    return find_spec(name) is not None


def required_packages(env):
    missing = [name for name in REQUIRED if not _installed(env, name)]
    if not missing:
        return ok("The required packages are installed.")
    return problem(f"Required packages are missing: {', '.join(missing)}.",
                   ".venv/bin/pip install -r requirements.txt")


def optional_features(env):
    found = []
    for feature, modules, packages in FEATURES:
        missing = [name for name in modules if not _installed(env, name)]
        found.append(note(f"{feature} is not available: missing {', '.join(missing)}.",
                          f".venv/bin/pip install {packages}") if missing
                     else ok(f"{feature} has its packages."))
    program = next((name for name in CAPTURE_PROGRAMS if shutil.which(name)), None)
    found.append(ok(f"Screen capture can use {program}.") if program else
                 note(f"Screen capture is not available: none of {', '.join(CAPTURE_PROGRAMS)} is installed."))
    return found


def tool_needs(env):
    """Says which tools cannot work here (#136); a precondition never grants anything."""
    from modules.tools import skill_catalogue

    found = skill_catalogue.unusable(lambda name: _installed(env, name))
    if not found:
        return ok("No tool is missing anything that can be checked from here.")
    return [note(f"Tools that cannot work here, missing {what}: {', '.join(names)}.",
                 f"sarah_ctl.py skills {names[0]}") for what, names in found.items()]


def _listed(path) -> set:
    lines = path.read_text(encoding="utf-8").splitlines()
    return {canonical(found[0]) for line in lines if (found := re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", line))}


def _locked(env, python, have) -> tuple:
    """(pins that must be installed, every pin), from the locks of this version."""
    base = _listed(env.checkout / BASE)
    wanted, known = {}, {}
    for name in LOCKED_LISTS:
        lock = env.checkout / lock_of(name)
        if not lock.is_file():
            continue
        pins = locked_pins(lock.read_text(encoding="utf-8"), python)
        known.update(pins)
        if name == BASE or (_listed(env.checkout / name) - base) & have.keys():
            wanted.update(pins)
    return wanted, known


def _plain_version(version) -> str:
    return version if re.fullmatch(r"[0-9][0-9A-Za-z.+!_-]{0,39}", version) else "(oddly numbered)"


def _lock_differences(have, wanted, known) -> list:
    fix = ".venv/bin/pip install --require-hashes --only-binary :all: -r requirements.lock"
    missing = [f"{plain_name(name)} {wanted[name]}" for name in sorted(wanted.keys() - have.keys())]
    different = [f"{plain_name(name)} {_plain_version(have[name])} (locked {known[name]})"
                 for name in sorted(have.keys() & known.keys()) if have[name] != known[name]]
    extra = [plain_name(name) for name in sorted(have.keys() - known.keys() - NOT_COMPARED)]
    found = []
    if missing:
        found.append(warning(f"Locked packages are missing: {', '.join(missing)}.", fix))
    if different:
        found.append(warning(f"Installed versions differ from the lock: {', '.join(different)}.",
                             f"{fix} (and the lock of each feature in use)"))
    if extra:
        found.append(note(f"Installed but in no lock: {', '.join(extra)}."))
    return found


def locked_versions(env):
    """Reads package metadata in .venv only; nothing is imported or changed."""
    sites = sorted(env.checkout.glob(".venv/lib/python*/site-packages"))
    if not sites:
        return note("There is no .venv here, so nothing is compared with the lock files.")
    if not (env.checkout / lock_of(BASE)).is_file():
        return note("This copy has no lock file, so installed versions are not compared.",
                    "python3 scripts/lock_requirements.py")
    version = re.fullmatch(r"python(\d+)\.(\d+)", Path(sites[-1]).parent.name)
    python = tuple(map(int, version.groups())) if version else ()
    if python not in LOCKED_PYTHONS:
        return warning("The lock files have no entry for the Python of .venv.",
                       "python3 scripts/lock_requirements.py")
    have = {canonical(found.metadata["Name"]): found.version
            for found in metadata.distributions(path=[str(sites[-1])]) if found.metadata["Name"]}
    return _lock_differences(have, *_locked(env, python, have)) or ok("The installed packages match the lock.")


def _wrong(values, schema, prefix=""):
    for key, value in values.items():
        if key in schema:
            fits, wanted = schema[key]
            if not fits(value):
                yield warning(f"Config setting {prefix}{key} has the wrong kind of value; it takes {wanted}.",
                              "edit hive_config.json")
            continue
        close = difflib.get_close_matches(key, schema, 1)
        meant = f"; did you mean {prefix}{close[0]}?" if close else "."
        yield warning(f"Config setting {prefix}{plain_name(key)} is not known and does nothing{meant}",
                      "edit hive_config.json")


def _unusable_workers(found):
    for name, spec in found.items() if isinstance(found, dict) else ():
        if why := workers_config.problem(name, spec):
            yield warning(f"Worker {plain_name(name)} cannot be used: {why}.", "edit hive_config.json")


def config_file(env):
    try:
        with open(config.CONFIG_PATH, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return note("There is no config file, so the defaults are used.")
    except (OSError, ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return problem("The config file cannot be read as settings, so every default is used instead.",
                       "python3 -m json.tool hive_config.json")
    plain = {key: value for key, value in data.items() if key not in SECTIONS}
    found = [*_wrong(plain, SCHEMA), *_unusable_workers(data.get("workers"))]
    for name, schema in SECTIONS.items():
        section = data.get(name, {})
        if isinstance(section, dict):
            found += _wrong(section, schema, f"{name}.")
        else:
            found.append(warning(f"Config setting {name} has the wrong kind of value; it takes a group.",
                                 "edit hive_config.json"))
    return found or ok("The config file is valid.")


def voice_model(env):
    line = spare_voice.line()
    return [note(f"Voice model: {line}.")] if line else []


CHECKS = (python_version, required_packages, optional_features, locked_versions, config_file, tool_needs, voice_model)
