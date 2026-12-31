"""`sarah_ctl.py try`: the operator runs a proposed command once in a bubblewrap sandbox (#161).

Never a tool and never started by the program. A sandbox that cannot be set up in full runs nothing."""
import glob
import hashlib
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from modules import operator_stop
from modules.files import shared

SECONDS = 20
MEMORY = 256 * 1024 * 1024
PROCESSES = 32
COPY_BYTES = 20 * 1024 * 1024
COPY_FILES = 2000
MOST_SEEN = 10 * COPY_FILES
WRITTEN_BYTES = 100 * 1024 * 1024
OUTPUT_BYTES = 8000
LIMITS = (f"--nproc={PROCESSES}", f"--as={MEMORY}", f"--cpu={SECONDS}",
          f"--fsize={32 * 1024 * 1024}", "--core=0", "--nofile=256")
SEALED = ("--unshare-all", "--unshare-user", "--unshare-cgroup", "--disable-userns", "--die-with-parent",
          "--new-session", "--clearenv", "--cap-drop", "ALL", "--hostname", "tryout")
SYSTEM_LINKS = ("/bin", "/sbin", "/lib", "/lib32", "/lib64")
ETC = ("/etc/ld.so.cache", "/etc/ld.so.conf", "/etc/ld.so.conf.d", "/etc/alternatives",
       "/etc/localtime", "/etc/nsswitch.conf")
# Empty folders of its own, with the most each may hold.
EMPTY = (("/tmp", 64), ("/home", 16), ("/root", 1), ("/run", 1), ("/var", 1))
NOT_BOUND = ("/usr", "/etc", "/proc", "/dev", *SYSTEM_LINKS)


class Refused(Exception):
    """Nothing was run, and this says why."""


def programs() -> tuple:
    """(bwrap, prlimit), or a refusal: there is no weaker way to try a command."""
    found = shutil.which("bwrap"), shutil.which("prlimit")
    if not all(found):
        raise Refused("bwrap (bubblewrap) and prlimit are needed, and one is not here")
    if os.getuid() == 0:
        raise Refused("as root a process limit does not hold")
    release = re.match(r"(\d+)\.(\d+)", platform.release())
    if not release or (int(release[1]), int(release[2])) < (5, 14):
        raise Refused("this kernel counts the process limit for the whole user (Linux 5.14 is needed)")
    return found


def _system() -> list:
    args = ["--ro-bind", "/usr", "/usr"]
    for path in SYSTEM_LINKS:
        if os.path.islink(path):
            args += ["--symlink", os.readlink(path), path]
        elif os.path.isdir(path):
            args += ["--ro-bind", path, path]
    for path in ETC:
        args += ["--ro-bind-try", path, path]
    return args


def argv(command: str, home: str, binds=(), found=("bwrap", "prlimit")) -> list:
    """`binds` are (throwaway copy, the path it appears at)."""
    bwrap, prlimit = found
    args = [bwrap, *SEALED, *_system(), "--proc", "/proc", "--dev", "/dev"]
    for path, megabytes in EMPTY:
        args += ["--size", str(megabytes * 1024 * 1024), "--tmpfs", path]
    args += ["--dir", "/var/tmp", "--dir", home]
    for copy, path in binds:
        args += ["--bind", str(copy), str(path)]
    args += ["--remount-ro", "/dev", "--remount-ro", "/"]
    for name, value in (("PATH", "/usr/bin:/bin"), ("HOME", home), ("LANG", "C.UTF-8")):
        args += ["--setenv", name, value]
    return [*args, "--chdir", home, "--", prlimit, *LIMITS, "--", "/bin/sh", "-c", command]


def named(command: str) -> list:
    """The absolute paths the command's words name; a relative name is not guessed at."""
    words = shlex.shlex(command, posix=True, punctuation_chars=True)
    words.whitespace_split = True
    try:
        tokens = list(words)
    except ValueError:
        raise Refused("its quoting cannot be read, so the files it names are unknown") from None
    paths = []
    for token in (part for word in tokens for part in (word, word.partition("=")[2])):
        token = os.path.expanduser(re.sub(r"^\$\{?HOME\}?(?=/|$)", "~", token))
        if token.startswith("/") and "\0" not in token:
            paths.append(os.path.normpath(token))
    return list(dict.fromkeys(paths))


def _root_of(path: str, folders) -> Path:
    """The outermost shared folder holding it, so that bound folders never nest."""
    holding = [folder for folder in folders if Path(path).is_relative_to(folder)]
    return min(holding, key=lambda folder: len(folder.parts), default=None)


def _plain(path: str) -> bool:
    """No link anywhere on the way, and nothing private or hidden."""
    return os.path.realpath(path) == path and shared.refusal(Path(path)) is None


def _expand(path: str, folders) -> list:
    if not glob.has_magic(path):
        return [path]
    fixed = path[:re.search(r"[*?\[]", path).start()]
    if not _root_of(os.path.dirname(fixed), folders) or "**" in path:
        return []
    return sorted(glob.glob(path))[:COPY_FILES] or [path]


class Copies:
    """Throwaway copies of the named files of shared folders, at most COPY_BYTES in all."""

    def __init__(self, staging: str):
        self.staging, self.roots, self.left, self.files, self.skipped = Path(staging), {}, COPY_BYTES, 0, []

    def add(self, path: str, folders) -> None:
        root = _root_of(path, folders)
        if root is None:
            if os.path.lexists(path) and not any(Path(path).is_relative_to(system) for system in NOT_BOUND):
                self.skipped.append(path)  # the command will not find it, and he should know why
            return
        if any(root.is_relative_to(system) for system in NOT_BOUND):
            raise Refused("a shared folder lies inside the system, which stays read-only")
        if root not in self.roots:
            self.roots[root] = self.staging / str(len(self.roots))
            self.roots[root].mkdir()
        if os.path.lexists(path) and not _plain(path):
            self.skipped.append(path)
            return
        self._folders(root, Path(path).parent)
        if os.path.isdir(path):
            self._tree(root, path)
        elif os.path.lexists(path):
            self._file(root, path)

    def _copy_of(self, root: Path, path) -> Path:
        return self.roots[root] / Path(path).relative_to(root)

    def _folders(self, root: Path, path: Path) -> None:
        if path.is_relative_to(root) and path.is_dir() and _plain(str(path)):
            self._copy_of(root, path).mkdir(parents=True, exist_ok=True)

    def _tree(self, root: Path, top: str) -> None:
        for folder, names, files in os.walk(top):
            self._folders(root, Path(folder))
            self.skipped += [os.path.join(folder, n) for n in names if not _plain(os.path.join(folder, n))]
            names[:] = [n for n in names if _plain(os.path.join(folder, n))]
            for name in files:
                self._file(root, os.path.join(folder, name))

    def _file(self, root: Path, path: str) -> None:
        target = self._copy_of(root, path)
        if target.exists():
            return
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with open(fd, "rb") as source:
                mode = os.fstat(fd).st_mode
                if not stat.S_ISREG(mode) or not _plain(path):
                    self.skipped.append(path)
                    return
                data = source.read(self.left + 1)
        except OSError:
            self.skipped.append(path)
            return
        self.left -= len(data)
        self.files += 1
        if self.left < 0 or self.files > COPY_FILES:
            raise Refused(f"the files it names are more than {COPY_BYTES // 1024 // 1024} MB "
                          f"or {COPY_FILES} files")
        target.write_bytes(data)
        target.chmod(stat.S_IMODE(mode) | stat.S_IRUSR | stat.S_IWUSR)


def _digest(path: str, size: int) -> str:
    if size > COPY_BYTES:
        return f"size {size}"
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with open(fd, "rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _look_at(path: str) -> tuple:
    """(what it is, mode, content); links and special files are never opened."""
    mode = os.lstat(path).st_mode
    kept = stat.S_IMODE(mode)
    if stat.S_ISDIR(mode):
        os.chmod(path, kept | stat.S_IRWXU)  # nothing runs any more, and it must be read and removed
        return "folder", kept, ""
    if stat.S_ISREG(mode):
        os.chmod(path, kept | stat.S_IRUSR)
        return "file", kept, _digest(path, os.lstat(path).st_size)
    return ("link" if stat.S_ISLNK(mode) else "special file"), kept, ""


def picture(roots: dict) -> dict:
    """{path as the command sees it: what is there} for every bound copy."""
    seen, todo = {}, [(str(copy), str(root)) for root, copy in roots.items()]
    while todo:
        if len(seen) >= MOST_SEEN:
            seen["(more than this was not looked at)"] = ("cut", 0, "")
            break
        copy, shown = todo.pop()
        try:
            found = _look_at(copy)
            if found[0] == "folder":
                todo += [(os.path.join(copy, n), os.path.join(shown, n)) for n in os.listdir(copy)]
        except OSError:
            found = ("unreadable", 0, "")
        seen[shown] = found
    return seen


def differences(before: dict, after: dict) -> dict:
    return {"changed": sorted(p for p in before.keys() & after.keys() if before[p] != after[p]),
            "made": sorted(after.keys() - before.keys()), "removed": sorted(before.keys() - after.keys())}


def _used(pid: int) -> int:
    """Resident memory of everything below `pid`."""
    below = {}
    for name in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{name}/stat", "rb") as f:
                fields = f.read().rpartition(b")")[2].split()
        except OSError:
            continue
        below.setdefault(int(fields[1]), []).append((int(name), int(fields[21])))
    total, todo = 0, [pid]
    while todo:
        for child, pages in below.get(todo.pop(), []):
            total += pages
            todo.append(child)
    return total * os.sysconf("SC_PAGE_SIZE")


def _written(staging) -> int:
    total = entries = 0
    for folder, folders, files in os.walk(staging):
        entries += len(folders) + len(files)
        if entries > MOST_SEEN:  # empty files take no blocks, only the disk's room for names
            return WRITTEN_BYTES + 1
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_blocks * 512
            except OSError:
                pass
    return total


def _why_stop(proc, started: float, staging) -> str:
    if time.monotonic() - started > SECONDS:
        return f"it ran longer than {SECONDS} s"
    if operator_stop.is_stopped():
        return "the operator stop was set"
    if _used(proc.pid) > MEMORY:
        return f"it used more than {MEMORY // 1024 // 1024} MB of memory"
    if _written(staging) > WRITTEN_BYTES:
        return "it wrote too much"
    return ""


def _sealed_run(args: list, staging) -> tuple:
    """(exit status, why it was stopped, output, whether output was cut)."""
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, env={"PATH": "/usr/bin:/bin"})
    kept, cut = bytearray(), []

    def drain():
        while chunk := proc.stdout.read1(65536):
            room = OUTPUT_BYTES - len(kept)
            kept.extend(chunk[:room])
            if len(chunk) > room:
                cut.append(True)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    started, why = time.monotonic(), ""
    try:
        while proc.poll() is None and not (why := _why_stop(proc, started, staging)):
            time.sleep(0.1)
    finally:
        proc.kill()  # the sandbox dies with it, and everything inside with the sandbox
        proc.wait()
        reader.join(5)
        if not reader.is_alive():  # closing under a blocked read would wait with it
            proc.stdout.close()
    return proc.returncode, why, kept.decode(errors="replace"), bool(cut)


def _prove(found, home: str, binds, staging) -> None:
    """The same sandbox first runs only a look at its own limits; anything amiss refuses."""
    probe = "grep -E '^Max (processes|address space) ' /proc/self/limits"
    status, why, output, _ = _sealed_run(argv(probe, home, binds, found), staging)
    limits = dict(re.findall(r"^Max (processes|address space) +(\d+)", output, re.MULTILINE))
    if status != 0 or why or limits != {"processes": str(PROCESSES), "address space": str(MEMORY)}:
        raise Refused(f"the sandbox could not be set up in full: {why or output.strip()[:300]}")


def attempt(command: str) -> dict:
    """Run it once, sealed off, on copies; what it printed and did to the copies."""
    found, home = programs(), os.path.realpath(os.path.expanduser("~"))
    if home == "/" or any(Path(home).is_relative_to(system) for system in NOT_BOUND):
        raise Refused("the home folder lies where the sandbox cannot make an empty one")
    folders = list(shared.load())
    staging = tempfile.mkdtemp(prefix="sarah-try-")
    try:
        copies = Copies(staging)
        for path in named(command):
            for one in _expand(path, folders):
                copies.add(one, folders)
        binds = [(copy, root) for root, copy in copies.roots.items()]
        _prove(found, home, binds, staging)
        before = picture(copies.roots)
        status, why, output, cut = _sealed_run(argv(command, home, binds, found), staging)
        did = differences(before, picture(copies.roots))
        return {"status": status, "stopped": why, "output": output, "cut": cut,
                "copied": sorted(p for p, seen in before.items() if seen[0] == "file"),
                "skipped": copies.skipped, **did}
    finally:
        picture({Path("/"): Path(staging)})  # opens folders the command closed
        shutil.rmtree(staging, ignore_errors=True)
