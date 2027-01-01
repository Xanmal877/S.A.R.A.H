"""In folders shared for writing: make a new file, move or bin one file, and take it back (#187).
Nothing is ever overwritten. Directories are opened one part at a time without following links.

write, move, to_bin and undo are the interface, for her own code as for the tools: each returns a
dict, {"ok": False, "error", "free"} or {"ok": True, "did", "change", ...}. None of them asks for
approval: whoever calls them holds his yes or his plain request."""
import ctypes
import errno
import functools
import hashlib
import os
import stat
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from modules import audit_log
from modules.files import changes, search, shared
from modules.memory import local_mark, remember
from modules.memory.json_file_store import private_dirs

SUFFIXES = (".md", ".txt", ".csv")
MAX_BYTES = 200_000
MAX_NAME = 200
RENAME_NOREPLACE = 1
NO_FOLDER = ("no folder is open for writing; he opens one with "
             "`sarah_ctl.py files share PATH --write`")

_libc = ctypes.CDLL(None, use_errno=True)


class Refused(Exception):
    def __init__(self, reason: str, free: str = None):
        super().__init__(reason)
        self.free = free  # an unused name, when the one asked for is taken


def _no(error: str, free: str = None) -> dict:
    return {"ok": False, "error": error, "free": free}


def answered(act):
    """A refusal or a disk error is a result too."""
    @functools.wraps(act)
    def run(*args):
        try:
            return act(*args)
        except Refused as e:
            return _no(str(e), e.free)
        except (OSError, ValueError) as e:
            return _no(getattr(e, "strerror", None) or type(e).__name__)
    return run


def label(path: Path) -> str:
    """The shared folder's name and the way inside it: never the whole path."""
    root = shared.containing(path, shared.load())
    return search.shown(str(Path(root.name) / path.relative_to(root)) if root else path.name)


def _odd(text: str) -> bool:
    return any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp") for c in text)


def _check_name(name: str) -> None:
    if not name or not name.strip() or name in (".", "..") or "/" in name or "\\" in name:
        raise Refused("that is not a plain file name")
    if _odd(name):
        raise Refused("the name holds control or hidden characters")
    if name.startswith((".", "-")):
        raise Refused("a name may not start with a dot or a dash")
    if len(name.encode()) > MAX_NAME:
        raise Refused("the name is too long")
    if search._skipped_name(name):
        raise Refused("that name looks like a secret, which stays out of reach")


def _allowed(path: Path) -> Path:
    """The writable share that decides about this path."""
    folders = shared.load()
    root = shared.containing(path, folders)
    if root is None or root not in shared.writable() or path == root:
        raise Refused("that is not inside a folder open for writing")
    parts = path.relative_to(root).parts
    if any(map(search._skipped_name, parts)) or search.SKIPPED_DIRS.intersection(parts[:-1]) \
            or any(path.is_relative_to(blocked) for blocked in shared.blocked_dirs()):
        raise Refused("hidden and secret-looking files stay as they are")
    return root


def _named(text: str) -> list:
    """The full paths his or her words could mean."""
    named = Path(os.path.expanduser(text.strip()))
    if not text.strip() or ".." in named.parts or _odd(text):
        raise Refused("that is not a usable path")
    if named.is_absolute():
        return [Path(os.path.normpath(named))]
    roots = sorted(shared.writable())
    return [root / named for root in roots] + \
        [root.parent / named for root in roots if named.parts[:1] == (root.name,)]


def _one(found: list, missing: str) -> Path:
    if len(found) == 1:
        return found[0]
    raise Refused("that could be more than one of them; ask which" if found else missing)


@contextmanager
def _directory(path: Path):
    with search._open_dir(path) as fd:
        if search._is_venv(fd):
            raise Refused("program environments stay as they are")
        yield fd


def _there(fd: int, name: str):
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _hash(name, fd=None) -> str:
    handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(handle, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest_at(path) -> str:
    try:
        return _hash(path) if stat.S_ISREG(os.lstat(path).st_mode) else None
    except OSError:
        return None


def _examine(fd: int, path: Path) -> tuple:
    info = _there(fd, path.name)
    if info is None:
        raise Refused("there is no such file")
    if not stat.S_ISREG(info.st_mode):
        raise Refused("only one ordinary file can be moved or binned, never a folder or a link")
    known = changes.seen(path)
    if known and known != changes.stamp(info):
        raise Refused(f"{label(path)} changed since you last read it; read it again first")
    return info, _hash(path.name, fd)


def _free_name(fd: int, name: str) -> str:
    stem, suffix = os.path.splitext(name)
    return next(other for other in (f"{stem}-{n}{suffix}" for n in range(2, 10_000)) if not _there(fd, other))


def _rename_new(source_fd: int, source: str, target_fd: int, target: str) -> None:
    """A rename that fails instead of replacing."""
    if _libc.renameat2(source_fd, os.fsencode(source), target_fd, os.fsencode(target), RENAME_NOREPLACE):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _rename_checked(source_fd: int, source: str, target_fd: int, target: str, info) -> None:
    try:
        _rename_new(source_fd, source, target_fd, target)
    except FileExistsError:
        free = _free_name(target_fd, target)
        raise Refused(f"something is already there; {free} is free", free) from None
    except OSError as e:
        if e.errno == errno.EXDEV:
            raise Refused("that is on another file system, so it stays where it is") from None
        raise
    if _there(target_fd, target).st_ino != info.st_ino:
        _rename_new(target_fd, target, source_fd, source)
        raise Refused("the file was swapped while you were at it; nothing was changed")


def holds(row: dict) -> bool:
    """Whether the disk shows what the row says, or shows it taken back."""
    source, target, digest = row["from"], row["to"], row["hash"]
    if row.get("undone"):
        return not os.path.lexists(target) and (not source or digest_at(source) == digest)
    return digest_at(target) == digest and (not source or not os.path.lexists(source))


def _done(row: dict, source: str, target: str, path: str, **more) -> dict:
    """`source` and `target` are labels fit to say; `path` is where the file is now."""
    audit_log.note("file.changed", "file", f"{row['what']} {row['number']}")
    if not holds(row):
        return _no(f"change {row['number']} ran, but the disk does not show it; look before you say it is done")
    return {"ok": True, "did": row["what"], "change": row["number"], "from": source, "to": target, "path": path,
            **more}


def _words_may_go(cloud: bool) -> None:
    """What stays on this computer is not written where a cloud model may read it."""
    if cloud and local_mark.on():
        raise Refused("you have read something that stays on this computer, and a cloud model may see that folder")


def _words_may_come(cloud: bool) -> None:
    """A cloud model writes into a local-only folder only what was made here from his words and hers."""
    request = remember.request.get()
    if not cloud and local_mark.cloud() and (request is None or request.outside):
        raise Refused("that folder is for this computer only: nothing you read elsewhere goes in there")


def folder_for(text: str) -> Path:
    """The folder a new file goes in: the one he named, or the only writable share."""
    roots = sorted(shared.writable())
    if not roots:
        raise Refused(NO_FOLDER)
    wanted = text.strip().rstrip("/")
    wanted = wanted[:-len(" folder")] if wanted.casefold().endswith(" folder") else wanted
    if not wanted:
        found = roots
    elif Path(wanted).is_absolute() or wanted.startswith("~"):
        found = _named(wanted)
    else:
        found = [root for root in roots if root.name.casefold() == wanted.casefold()] \
            or [path for path in _named(wanted) if path.is_dir()]
    folder = _one(found, "there is no such folder open for writing")
    if folder not in roots:
        _allowed(folder)
    return folder


def _create(fd: int, name: str, data: bytes) -> None:
    handle = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            os.fchmod(handle, 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(handle)
        os.fsync(fd)
    except BaseException:
        os.unlink(name, dir_fd=fd)
        raise


def _bytes_of(name: str, text: str) -> bytes:
    _check_name(name)
    if not name.casefold().endswith(SUFFIXES):
        raise Refused("you only write .md, .txt or .csv files")
    data = text.encode("utf-8")
    if len(data) > MAX_BYTES:
        raise Refused(f"that is more than {MAX_BYTES // 1000} kB")
    return data


@answered
def write(folder_or_path: str, name: str, text: str) -> dict:
    data = _bytes_of(name, text)
    folder = folder_for(folder_or_path)
    folders = shared.load()
    cloud = folders[shared.containing(folder, folders)]
    _words_may_go(cloud)
    _words_may_come(cloud)
    target = folder / name
    with _directory(folder) as fd:
        row = changes.add("wrote", "", str(target), hashlib.sha256(data).hexdigest())
        try:
            _create(fd, name, data)
        except FileExistsError:
            changes.drop(row["number"])
            free = _free_name(fd, name)
            raise Refused(f"{label(target)} is already there and stays as it is; {free} is free", free) from None
        except OSError as e:
            changes.drop(row["number"])
            raise Refused(f"it could not be written ({e.strerror}); nothing was left behind") from None
        changes.note_seen(target, changes.stamp(_there(fd, name)))
    return _done(row, None, label(target), str(target), bytes=len(data))


def _existing(text: str) -> Path:
    path = _one([found for found in _named(text) if os.path.lexists(found)], "there is no such file")
    _allowed(path)
    return path


def _destination(to: str, source: Path) -> Path:
    """`to` is a folder to move into, a new path, or a new name beside the old one."""
    text = to.strip().rstrip("/")
    found = _named(text)
    bare = "/" not in text and not text.startswith("~")
    folders = [path for path in ([source.parent / text] if bare else []) + found if path.is_dir()]
    folders = list(dict.fromkeys(folders))
    if folders:
        target = _one(folders, "") / source.name
    elif bare:
        target = source.parent / text
    else:
        target = _one([path for path in found if path.parent.is_dir()], "there is no such folder to move it into")
    if target.name != source.name:
        _check_name(target.name)
    return target


@answered
def move(path: str, to: str) -> dict:
    source = _existing(path)
    target = _destination(to, source)
    folders = shared.load()
    here, there = folders[_allowed(source)], folders[_allowed(target)]
    if there and not here:
        raise Refused("that would show a file of this computer only to a cloud model; he can move it himself")
    if target.name != source.name:
        _words_may_go(there)
    with _directory(source.parent) as old, _directory(target.parent) as new:
        info, digest = _examine(old, source)
        row = changes.add("moved", str(source), str(target), digest)
        try:
            _rename_checked(old, source.name, new, target.name, info)
        except (OSError, Refused):
            changes.drop(row["number"])
            raise
    _follow(source, target)
    return _done(row, label(source), label(target), str(target))


def _follow(source: Path, target: Path) -> None:
    if known := changes.seen(source):
        changes.note_seen(source, None)
        changes.note_seen(target, known)


def trash() -> Path:
    """The desktop's own bin (freedesktop home trash)."""
    data = os.environ.get("XDG_DATA_HOME", "")
    base = Path(data) if os.path.isabs(data) else Path.home() / ".local" / "share"
    return shared.real_path(base) / "Trash"


def _reserve(infos: int, files: int, source: Path) -> str:
    """The trash entry's name, taken by creating its info file first."""
    text = (f"[Trash Info]\nPath={quote(os.fsencode(source))}\n"
            f"DeletionDate={datetime.now().isoformat(timespec='seconds')}\n")
    for number in range(1, 1000):
        name = source.name if number == 1 else f"{source.stem} {number}{source.suffix}"
        try:
            _create(infos, f"{name}.trashinfo", text.encode())
        except FileExistsError:
            continue
        if not _there(files, name):
            return name
        os.unlink(f"{name}.trashinfo", dir_fd=infos)
    raise Refused("the bin holds too many files of that name")


@contextmanager
def _bin_slot(source: Path):
    """(open bin folder, name) to move `source` to; the entry is removed again if that fails."""
    for part in ("files", "info"):
        private_dirs(trash() / part)
    with search._open_dir(trash() / "files") as files, search._open_dir(trash() / "info") as infos:
        name = _reserve(infos, files, source)
        try:
            yield files, name
        except BaseException:
            os.unlink(f"{name}.trashinfo", dir_fd=infos)
            raise


@answered
def to_bin(path: str) -> dict:
    source = _existing(path)
    with _directory(source.parent) as old:
        info, digest = _examine(old, source)
        with _bin_slot(source) as (files, name):
            row = changes.add("binned", str(source), str(trash() / "files" / name), digest)
            try:
                _rename_checked(old, source.name, files, name, info)
            except (OSError, Refused):
                changes.drop(row["number"])
                raise
    changes.note_seen(source, None)
    return _done(row, label(source), None, row["to"])


def _unchanged(fd: int, path: Path, row: dict):
    info = _there(fd, path.name)
    if info is None:
        gone = "is no longer in the bin" if row["what"] == "binned" else "is no longer where you left it"
        raise Refused(f"{search.shown(path.name)} {gone}")
    if not stat.S_ISREG(info.st_mode) or _hash(path.name, fd) != row["hash"]:
        raise Refused(f"{search.shown(path.name)} has changed since, so it stays as it is")
    return info


def _take_back_written(row: dict, current: Path) -> tuple:
    """(label, where it is now: None for the bin)"""
    _allowed(current)
    with _directory(current.parent) as fd:
        info = _unchanged(fd, current, row)
        with _bin_slot(current) as (files, name):
            _rename_checked(fd, current.name, files, name, info)
    changes.note_seen(current, None)
    return label(current), None


def _put_back(row: dict, current: Path, back: Path) -> tuple:
    _allowed(back)
    binned = row["what"] == "binned"
    if binned and current.parent != trash() / "files":
        raise Refused("that is not in the bin")
    if not binned:
        _allowed(current)
    with search._open_dir(current.parent) as old, _directory(back.parent) as new:
        info = _unchanged(old, current, row)
        _rename_checked(old, current.name, new, back.name, info)
    if binned:
        (trash() / "info" / f"{current.name}.trashinfo").unlink(missing_ok=True)
    _follow(current, back)
    return label(back), str(back)


@answered
def undo(number: int) -> dict:
    row = changes.find(number)
    if row is None:
        raise Refused(f"there is no change {number}")
    if row.get("undone"):
        raise Refused(f"change {number} is already undone")
    current = Path(row["to"])
    name, path = (_take_back_written(row, current) if row["what"] == "wrote"
                  else _put_back(row, current, Path(row["from"])))
    changes.mark_undone(number)
    audit_log.note("file.undone", "file", f"{row['what']} {number}")
    if not holds(dict(row, undone=True)):
        return _no(f"change {number} was undone, but the disk does not show it")
    return {"ok": True, "did": "undone", "change": number, "was": row["what"], "name": name, "path": path}


def line(row: dict) -> str:
    """One change as he reads it: full paths, since only he sees this."""
    way = f"{row['from']} -> {row['to']}" if row["from"] else row["to"]
    undone = " (undone)" if row.get("undone") else ""
    return search.shown(f"{row['number']:>3}  {row['at'][:16].replace('T', ' ')}  {row['what']}  {way}{undone}")
