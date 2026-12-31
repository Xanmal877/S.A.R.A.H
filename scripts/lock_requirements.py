#!/usr/bin/env python3
"""Makes the hashed lock files again from the requirement lists, with pip only. Needs the network.

Nothing is installed: pip resolves each list once per supported CPython (`--dry-run --report`).
pip evaluates environment markers against the running interpreter even with `--python-version`,
so the target's marker values are put in place first."""
from importlib import metadata
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from modules.setup.env import (BASE, FEATURES, LOCKED_PYTHONS, canonical, lock_of,  # noqa: E402
                               locked_pins)

# One .venv holds the first group, so each list is held to what the earlier ones chose.
SHARED = (BASE, *FEATURES.values(), "discord/requirements.txt")
ALONE = ("requirements-soul-mcp.txt",)
PYPI = INDEX = "https://pypi.org/simple"
MIN_AGE = "P3D"  # a hijacked release is usually found within days
PLATFORMS = ("linux_x86_64", "manylinux1_x86_64", "manylinux2010_x86_64", "manylinux2014_x86_64",
             *(f"manylinux_2_{minor}_x86_64" for minor in range(5, 42)))
SHIM = """import json, sys
from pip._vendor.packaging import markers
real, target = markers.default_environment, json.loads(sys.argv.pop(1))
markers.default_environment = lambda: {**real(), **target}
from pip._internal.cli.main import main
sys.exit(main(sys.argv[1:]))
"""


def _age() -> tuple:
    """Another index may not say when a file was uploaded, so the rule is for PyPI."""
    if INDEX != PYPI:
        return ()
    if int(metadata.version("pip").split(".")[0]) < 26:
        raise SystemExit("pip 26 or newer is needed to leave out releases younger than three days.")
    return "--uploaded-prior-to", MIN_AGE


def resolve(list_name, python, held, work) -> dict:
    """{name: (version, sha256)} for one list and one CPython."""
    major_minor = ".".join(map(str, python))
    target = {"python_version": major_minor, "python_full_version": f"{major_minor}.0",
              "implementation_version": f"{major_minor}.0", "platform_machine": "x86_64"}
    constraints, report = work / "constraints.txt", work / "report.json"
    constraints.write_text("".join(f"{name}=={version}\n" for name, version in sorted(held.items())))
    command = [sys.executable, "-c", SHIM, json.dumps(target), "--isolated", "install", "--quiet",
               "--dry-run", "--ignore-installed", "--only-binary", ":all:", "--no-cache-dir",
               "--index-url", INDEX, *_age(), "--implementation", "cp", "--python-version", major_minor,
               "--abi", f"cp{python[0]}{python[1]}", "--target", work / "unused",
               "--report", report, "-c", constraints, "-r", ROOT / list_name]
    for platform in PLATFORMS:
        command += ["--platform", platform]
    done = subprocess.run(command, capture_output=True, text=True, timeout=900)
    if done.returncode:
        raise SystemExit(f"{list_name} does not resolve for Python {major_minor}:\n{done.stderr[-3000:]}")
    return {canonical(item["metadata"]["name"]):
            (item["metadata"]["version"], item["download_info"]["archive_info"]["hashes"]["sha256"])
            for item in json.loads(report.read_text())["install"]}


def lock_text(list_name, resolved) -> str:
    """`resolved` is {python: {name: (version, sha256)}}."""
    pins = {}
    for python, packages in resolved.items():
        for name, (version, digest) in packages.items():
            pythons, hashes = pins.setdefault((name, version), ([], set()))
            pythons.append(".".join(map(str, python)))
            hashes.add(digest)
    supported = " ".join(".".join(map(str, python)) for python in resolved)
    lines = [f"# Made by scripts/lock_requirements.py from {Path(list_name).name}; do not edit.",
             f"# Linux x86-64, CPython {supported}."]
    for (name, version), (pythons, hashes) in sorted(pins.items()):
        marker = "" if len(pythons) == len(resolved) else \
            " ; " + " or ".join(f'python_version == "{python}"' for python in pythons)
        lines.append(" \\\n    ".join([f"{name}=={version}{marker}",
                                       *(f"--hash=sha256:{digest}" for digest in sorted(hashes))]))
    return "\n".join(lines) + "\n"


def changes(before, after) -> list:
    old, new = ({f"{name} {version}" for python in LOCKED_PYTHONS
                 for name, version in locked_pins(text, python).items()} for text in (before, after))
    found = [*(f"  - {pin}" for pin in sorted(old - new)), *(f"  + {pin}" for pin in sorted(new - old))]
    return found or (["  only hashes or layout changed"] if before != after else ["  unchanged"])


def make(list_name, held, work) -> None:
    """Writes one lock and adds what it chose to `held`."""
    resolved = {python: resolve(list_name, python, held[python], work) for python in LOCKED_PYTHONS}
    for python, packages in resolved.items():
        held[python].update({name: version for name, (version, _) in packages.items()})
    path = ROOT / lock_of(list_name)
    before = path.read_text() if path.exists() else ""
    after = lock_text(list_name, resolved)
    path.write_text(after)
    print(f"{lock_of(list_name)}:", *changes(before, after), sep="\n", flush=True)


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        shared = {python: {} for python in LOCKED_PYTHONS}
        for list_name in SHARED:
            make(list_name, shared, Path(folder))
        for list_name in ALONE:
            make(list_name, {python: {} for python in LOCKED_PYTHONS}, Path(folder))
    return 0


if __name__ == "__main__":
    sys.exit(main())
