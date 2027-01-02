"""find, search and read inside shared folders (#99). Nothing here writes. Every
file is opened one path part at a time without following links, so a folder or
file swapped for a link after the check is refused."""
import os
import stat
import time
from contextlib import contextmanager
from fnmatch import fnmatchcase
from pathlib import Path

from modules.files import shared
from modules.redaction import redact

MAX_FILES = 20_000
MAX_SECONDS = 5.0
MAX_RESULTS = 30
MAX_NEWEST = 10
MAX_HIT = 400
MAX_LINES = 200
MAX_CHARS = 12_000
MAX_BYTES = 2 * 1024 * 1024

SKIPPED_DIRS = frozenset({"node_modules", "venv", "virtualenv"})
SECRET_NAMES = ("*.env", "*.pem", "*.key", "id_*", "*secret*", "*password*", "*token*",
                "*credential*", "*api*key*", "*.kdbx")
NOT_READ = "Not read: outside the shared folders, hidden, secret-looking, too large, binary or missing."
NOTHING_SHARED = "No folder is shared. The operator shares one with `sarah_ctl.py files share PATH`."


def _skipped_name(name: str) -> bool:
    return name.startswith(".") or any(fnmatchcase(name.casefold(), pattern) for pattern in SECRET_NAMES)


def shown(text: str) -> str:
    """A newline or control character in a name or line cannot start a new line of output."""
    return "".join(c if c.isprintable() or c == "\t" else repr(c)[1:-1] for c in text)


@contextmanager
def _open_dir(path: Path):
    step = os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, os.O_PATH | step)
    try:
        for index, part in enumerate(path.parts[1:], 2):
            mode = os.O_RDONLY if index == len(path.parts) else os.O_PATH
            inner = os.open(part, mode | step, dir_fd=fd)
            os.close(fd)
            fd = inner
        yield fd
    finally:
        os.close(fd)


def _is_venv(dir_fd: int) -> bool:
    try:
        os.stat("pyvenv.cfg", dir_fd=dir_fd, follow_symlinks=False)
    except OSError:
        return False
    return True


def _decode(data: bytes):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    return None if b"\0" in data else data.decode("utf-8-sig", "replace")


def _load(dir_fd: int, name: str):
    """(text, changed while reading), or None for anything that is not a small text file."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
                return None
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(MAX_BYTES + 1)
            after = os.fstat(fd)
        finally:
            os.close(fd)
    except OSError:
        return None
    text = None if len(data) > MAX_BYTES else _decode(data)
    if text is None:
        return None
    return text, (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns)


def _lines(text: str) -> list:
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    return lines[:-1] if lines[-1] == "" else lines


class _Scan:
    """One bounded walk over the folders this caller may see."""

    def __init__(self, local: bool):
        self.local = local
        self.folders = shared.load()
        self.roots = sorted(path for path, cloud in self.folders.items() if local or cloud)
        self.blocked = shared.blocked_dirs()
        self.deadline = time.monotonic() + MAX_SECONDS
        self.count = 0
        self.cut = None

    def files(self):
        """(open directory, file path) pairs. A shared folder inside another is walked
        only as itself, so a local-only one stays out of its cloud parent."""
        pending = list(reversed(self.roots))
        while pending and not self._over():
            folder = pending.pop()
            try:
                with _open_dir(folder) as fd:
                    if not _is_venv(fd):
                        yield from self._entries(folder, fd, pending)
            except OSError:
                continue

    def _entries(self, folder, fd, pending):
        with os.scandir(fd) as entries:
            for entry in entries:
                if self._over():
                    return
                if _skipped_name(entry.name):
                    continue
                path = folder / entry.name
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIPPED_DIRS and path not in self.folders and path not in self.blocked:
                        pending.append(path)
                elif entry.is_file(follow_symlinks=False):
                    self.count += 1
                    yield fd, path

    def _over(self) -> bool:
        if self.count >= MAX_FILES:
            self.cut = self.cut or f"stopped after {MAX_FILES} files"
        elif time.monotonic() >= self.deadline:
            self.cut = self.cut or f"stopped after {MAX_SECONDS:g} seconds"
        return self.cut is not None

    def report(self, hits: list) -> str:
        if not self.roots:
            return NOTHING_SHARED
        lines = hits or ["No match."]
        if self.cut:
            lines.append(f"(cut: {self.cut}; there may be more)")
        if not self.local:
            lines.append("(only folders marked cloud were searched)")
        return "\n".join(lines)


def newest(folder: str, local: bool = True) -> str:
    """The files last written in one shared folder, or in all of them for "*"."""
    scan = _Scan(local)
    if folder != "*":
        scan.roots = [root for root in scan.roots if root.name.casefold() == folder.casefold()]
        if not scan.roots:
            return "No shared folder of that name."
    found = []
    for fd, path in scan.files():
        try:
            found.append((os.stat(path.name, dir_fd=fd, follow_symlinks=False).st_mtime, str(path)))
        except OSError:
            continue
    return scan.report([f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(at))}  {shown(path)}"
                        for at, path in sorted(found, reverse=True)[:MAX_NEWEST]])


def find(name: str, local: bool = True) -> str:
    """Files whose name holds `name`, or matches it when it has * or ?."""
    needle = name.strip().casefold()
    if not needle:
        return "Error: give part of a file name."
    pattern = needle if any(c in needle for c in "*?") else None
    scan, hits = _Scan(local), []
    for fd, path in scan.files():
        folded = path.name.casefold()
        if not (fnmatchcase(folded, pattern) if pattern else needle in folded):
            continue
        if _load(fd, path.name) is None:
            continue
        if len(hits) == MAX_RESULTS:
            scan.cut = f"more than {MAX_RESULTS} results"
            break
        hits.append(shown(str(path)))
    return scan.report(hits)


def _excerpt(line: str, at: int) -> str:
    """At most MAX_HIT characters of the line, around the match."""
    start = max(0, min(at - MAX_HIT // 4, len(line) - MAX_HIT))
    text = shown(line[start:start + MAX_HIT])
    if start == 0 and len(line) <= MAX_HIT and len(text) <= MAX_HIT:
        return text
    return ("…" if start else "") + text[:MAX_HIT - 2] + "…"


def _matching_lines(path: Path, text: str, needle: str):
    if needle not in text.casefold():
        return
    for number, line in enumerate(_lines(redact(text)), 1):
        at = line.casefold().find(needle)
        if at >= 0:
            yield f"{shown(str(path))}:{number}: {_excerpt(line, at)}"


def search(text: str, local: bool = True) -> str:
    """Lines holding `text`, ignoring case, after redaction."""
    needle = text.casefold()
    if not needle.strip():
        return "Error: give the text to look for."
    scan, hits = _Scan(local), []
    for fd, path in scan.files():
        loaded = _load(fd, path.name)
        if loaded is None:
            continue
        for hit in _matching_lines(path, loaded[0], needle):
            if len(hits) == MAX_RESULTS:
                scan.cut = f"more than {MAX_RESULTS} results"
                break
            hits.append(hit)
        if scan.cut:
            break
    return scan.report(hits)


def _resolve(path: str, local: bool):
    """(shared folder, real file path) the caller may open, or None. A relative
    path is looked for in each folder the caller may see."""
    folders = shared.load()
    named = Path(os.path.expanduser(path))
    visible = sorted(folder for folder, cloud in folders.items() if local or cloud)
    for candidate in [named] if named.is_absolute() else [folder / named for folder in visible]:
        try:
            real = shared.real_path(candidate)
            root = shared.containing(real, folders)
            if root is None or not (local or folders[root]):
                continue
            if named.is_absolute() or real.exists():
                return root, real
        except (OSError, ValueError):
            continue
    return None


def cloud_may_read(path: str) -> bool:
    return _resolve(path, local=False) is not None


def _open_shared(root: Path, real: Path):
    """The same rules as the walk, for a path someone named."""
    parts = real.relative_to(root).parts
    if not parts or any(map(_skipped_name, parts)) or SKIPPED_DIRS.intersection(parts[:-1]):
        return None
    blocked = shared.blocked_dirs()
    if any(real.is_relative_to(folder) for folder in blocked):
        return None
    folder = root
    try:
        for part in parts[:-1]:
            with _open_dir(folder) as fd:
                if _is_venv(fd):
                    return None
            folder = folder / part
        with _open_dir(folder) as fd:
            return None if _is_venv(fd) else _load(fd, parts[-1])
    except OSError:
        return None


def _page(real: Path, lines: list, start: int, count: int) -> str:
    body = "\n".join(map(shown, lines[start - 1:start - 1 + count]))
    end = min(start - 1 + count, len(lines))
    notes = []
    if len(body) > MAX_CHARS:
        body = body[:MAX_CHARS]
        end = start + body.count("\n")
        notes.append(f"(cut at {MAX_CHARS} characters, inside line {end})")
    elif end < len(lines):
        notes.append(f"(cut: the file goes on; continue from line {end + 1})")
    header = f"{shown(str(real))} (lines {start}-{end} of {len(lines)})"
    return "\n".join([header, body, *notes])


def read(path: str, start_line: int = 1, lines: int = MAX_LINES, local: bool = True) -> str:
    found = _resolve(path, local)
    loaded = _open_shared(*found) if found else None
    if loaded is None:
        return NOT_READ
    text, changed = loaded
    every = _lines(redact(text))
    start = max(1, start_line)
    if start > max(1, len(every)):
        return f"Error: the file has {len(every)} lines."
    page = _page(found[1], every, start, max(1, min(lines, MAX_LINES)))
    return page + ("\n(the file changed while it was being read; read it again)" if changed else "")
