"""Requirement lists, lock files and the installed check (#124). No network: pip is run against a
throwaway index of empty wheels on disk."""
import ast
import base64
import contextlib
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from modules.doctor import finding, setup
from modules.setup import env, system

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("lock_requirements", ROOT / "scripts/lock_requirements.py")
locker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(locker)
LISTS = (*locker.SHARED, *locker.ALONE)
DISTRIBUTION = {"PIL": "pillow", "discord": "discord.py", "dotenv": "python-dotenv", "yt_dlp": "yt-dlp",
                "faster_whisper": "faster-whisper", "piper": "piper-tts",
                "playwright_stealth": "playwright-stealth"}
UNLISTED = {"serial": "pyserial: only for robot hardware, installed by hand; transport.py says so",
            "aiohttp": "installed by discord.py"}
NOT_IMPORTED = {"pynacl": "discord.py imports it for voice", "davey": "discord.py imports it for voice"}


def listed(name) -> set:
    return setup._listed(ROOT / name)


def third_party_imports() -> set:
    files = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*.py"], capture_output=True,
                           text=True, check=True, timeout=30).stdout.split()
    found = set()
    for name in (file for file in files if "tests" not in Path(file).parts):
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                found.add(node.module.split(".")[0])
    return {top for top in found - sys.stdlib_module_names if top == "discord" or not _local(top)}


def _local(top) -> bool:
    return any((folder / f"{top}.py").is_file() or (folder / top).is_dir()
               for folder in (ROOT, ROOT / "discord"))


class Lists(unittest.TestCase):
    def test_every_import_is_on_a_list(self):
        wanted = set().union(*(listed(name) for name in LISTS))
        missing = {top for top in third_party_imports() - set(UNLISTED)
                   if env.canonical(DISTRIBUTION.get(top, top)) not in wanted}
        self.assertEqual(missing, set())

    def test_every_entry_is_imported_or_has_a_reason(self):
        used = {env.canonical(DISTRIBUTION.get(top, top)) for top in third_party_imports()}
        unused = set().union(*(listed(name) for name in LISTS)) - used - set(NOT_IMPORTED)
        self.assertEqual(unused, set())

    def test_every_list_has_a_lock_name(self):
        self.assertEqual(set(setup.LOCKED_LISTS), set(locker.SHARED))
        self.assertEqual(env.lock_of("discord/requirements.txt"), "discord/requirements.lock")


class CommittedLocks(unittest.TestCase):
    def setUp(self):
        self.locks = {name: (ROOT / env.lock_of(name)) for name in LISTS}
        if not any(path.is_file() for path in self.locks.values()):
            self.skipTest("no lock file yet: run scripts/lock_requirements.py with the network")

    def test_every_list_has_its_lock_and_they_agree(self):
        for name, path in self.locks.items():
            for python in env.LOCKED_PYTHONS:
                pins = env.locked_pins(path.read_text(encoding="utf-8"), python)
                for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
                    if found := re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:==(\S+))?", line):
                        package = env.canonical(found[1])
                        self.assertIn(package, pins, f"{path.name} {python}")
                        self.assertEqual(pins[package], found[2] or pins[package], f"{path.name} {python}")

    def test_every_locked_line_has_a_hash(self):
        for path in self.locks.values():
            joined = path.read_text(encoding="utf-8").replace("\\\n", " ")
            for line in joined.splitlines():
                if line and not line.startswith("#"):
                    self.assertRegex(line, r"==.*--hash=sha256:[0-9a-f]{64}", path.name)


def wheel(index, name, version, requires=(), python=None) -> None:
    """An empty wheel, listed with its hash the way PyPI lists one."""
    folder = index / name
    folder.mkdir(parents=True, exist_ok=True)
    info = f"{name}-{version}.dist-info"
    metadata = [f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}",
                *(f"Requires-Dist: {line}" for line in requires),
                *([f"Requires-Python: {python}"] if python else [])]
    files = {f"{info}/METADATA": "\n".join(metadata) + "\n",
             f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    record = [f"{path},sha256={base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).decode()[:-1]},"
              f"{len(text)}" for path, text in files.items()]
    files[f"{info}/RECORD"] = "\n".join([*record, f"{info}/RECORD,,"]) + "\n"
    target = folder / f"{name}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(target, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    links = [f'<a href="{item.name}#sha256={hashlib.sha256(item.read_bytes()).hexdigest()}">{item.name}</a>'
             for item in sorted(folder.glob("*.whl"))]
    (folder / "index.html").write_text("".join(links))


class MadeAndInstalled(unittest.TestCase):
    """The script, then a real hashed install and the doctor, in a throwaway checkout."""

    @classmethod
    def setUpClass(cls):
        top = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.index, cls.checkout = top / "index", top / "checkout"
        wheel(cls.index, "alpha", "1.0", ['beta; python_version < "3.13"'])
        wheel(cls.index, "beta", "1.0")
        wheel(cls.index, "gamma", "1.0")
        wheel(cls.index, "gamma", "2.0", python=">=3.13")
        wheel(cls.index, "delta", "1.0", ["gamma"])
        (cls.checkout / "modules/setup").mkdir(parents=True)
        (cls.checkout / "requirements.txt").write_text("alpha==1.0\ngamma\n")
        (cls.checkout / "modules/setup/requirements-voice.txt").write_text("delta\n")
        env.ensure(system.Host(checkout=cls.checkout))
        cls.said = cls.make()

    @classmethod
    def make(cls) -> str:
        output = io.StringIO()
        python = str(system.Host(checkout=cls.checkout).python)  # the suite's own Python may have no pip
        with patch.object(locker.sys, "executable", python), patch.multiple(locker, ROOT=cls.checkout, INDEX=cls.index.as_uri(), ALONE=(),
                            SHARED=("requirements.txt", "modules/setup/requirements-voice.txt")), \
                contextlib.redirect_stdout(output):
            locker.main()
        return output.getvalue()

    def lock(self, name="requirements.lock"):
        return (self.checkout / name).read_text()

    def test_versions_markers_and_hashes(self):
        newest = {(3, 12): {"alpha": "1.0", "beta": "1.0", "gamma": "1.0"},
                  (3, 13): {"alpha": "1.0", "gamma": "2.0"}, (3, 14): {"alpha": "1.0", "gamma": "2.0"}}
        for python, pins in newest.items():
            self.assertEqual(env.locked_pins(self.lock(), python), pins)
        self.assertIn('beta==1.0 ; python_version == "3.12" \\\n    --hash=sha256:', self.lock())
        self.assertIn("\nalpha==1.0 \\\n    --hash=sha256:", self.lock())
        self.assertIn("  + gamma 2.0", self.said)

    def test_a_later_list_keeps_the_earlier_versions(self):
        voice = self.lock("modules/setup/requirements-voice.lock")
        self.assertEqual(env.locked_pins(voice, (3, 12))["gamma"], "1.0")
        self.assertIn("unchanged", self.make())

    def test_install_and_doctor(self):
        said = []
        host = system.Host(checkout=self.checkout, say=said.append)
        with patch.dict(os.environ, {"PIP_INDEX_URL": self.index.as_uri(), "PIP_CONFIG_FILE": os.devnull}):
            env.install_requirements(host, ["voice"])
        self.assertNotIn("without hashes", " ".join(said))
        found = setup.locked_versions(finding.Env(checkout=self.checkout))
        if sys.version_info[:2] in env.LOCKED_PYTHONS:
            self.assertEqual(found.level, "ok", found)


class Doctor(unittest.TestCase):
    def setUp(self):
        self.checkout = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.checkout / "modules/setup").mkdir(parents=True)
        pin = " \\\n    --hash=sha256:" + "0" * 64 + "\n"
        self.write("requirements.txt", "alpha\n")
        self.write("requirements.lock", "alpha==1.0" + pin + "beta==1.0" + pin
                   + 'old==1.0 ; python_version == "3.12"' + pin)
        self.write("modules/setup/requirements-voice.txt", "delta\n")
        self.write("modules/setup/requirements-voice.lock", "delta==1.0" + pin + "epsilon==1.0" + pin)
        self.site = self.checkout / ".venv/lib/python3.13/site-packages"
        self.site.mkdir(parents=True)

    def write(self, name, text):
        (self.checkout / name).write_text(text)

    def install(self, **packages):
        for name, version in packages.items():
            info = self.site / f"{name}-{version}.dist-info"
            info.mkdir()
            (info / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n")

    def found(self):
        result = setup.locked_versions(finding.Env(checkout=self.checkout))
        return result if isinstance(result, list) else [result]

    def test_a_matching_environment(self):
        self.install(alpha="1.0", beta="1.0", pip="25.0")
        self.assertEqual([item.level for item in self.found()], ["ok"])

    def test_missing_different_and_extra_are_named(self):
        self.install(alpha="2.0", stray="1.0")
        missing, different, extra = self.found()
        self.assertEqual((missing.level, different.level, extra.level), ("warning", "warning", "note"))
        self.assertIn("beta 1.0", missing.text)
        self.assertIn("alpha 2.0 (locked 1.0)", different.text)
        self.assertIn("stray", extra.text)
        self.assertNotIn("old", missing.text)

    def test_a_feature_in_use_must_be_whole(self):
        self.install(alpha="1.0", beta="1.0", delta="1.0")
        self.assertIn("epsilon 1.0", self.found()[0].text)

    def test_no_venv_no_lock_and_an_unlocked_python(self):
        self.site.parent.rename(self.site.parent.with_name("python3.11"))
        self.assertEqual(self.found()[0].level, "warning")
        (self.checkout / "requirements.lock").unlink()
        self.assertEqual(self.found()[0].level, "note")
        (self.checkout / ".venv").rename(self.checkout / "gone")
        self.assertIn("no .venv", self.found()[0].text)


class Installing(unittest.TestCase):
    def setUp(self):
        self.checkout = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls, self.said = [], []
        self.answer = "3 13 linux x86_64"
        self.host = system.Host(checkout=self.checkout, run=self.run_call, say=self.said.append)

    def run_call(self, argv, **options):
        self.calls.append([str(part) for part in argv])
        return 0, self.answer if "-c" in self.calls[-1] else ""

    def installs(self):
        return [call[3:] for call in self.calls if call[1:4] == ["-m", "pip", "install"]]

    def test_the_lock_is_used_with_hashes_and_wheels_only(self):
        (self.checkout / "requirements.lock").write_text("")
        env.install_requirements(self.host, [])
        self.assertEqual(self.installs(), [["install", "--require-hashes", "--only-binary", ":all:",
                                            "-r", "requirements.lock"]])

    def test_an_unlocked_python_installs_nothing(self):
        (self.checkout / "requirements.lock").write_text("")
        for self.answer in ("3 15 linux x86_64", "3 13 linux aarch64", ""):
            with self.assertRaisesRegex(system.Failed, "no entry for"):
                env.install_requirements(self.host, [])
        self.assertEqual(self.installs(), [])

    def test_a_version_without_a_lock_says_so(self):
        env.install_requirements(self.host, [])
        self.assertIn("without hashes", self.said[0])
        self.assertEqual(self.installs(), [["install", "-r", "requirements.txt"]])


if __name__ == "__main__":
    unittest.main()
