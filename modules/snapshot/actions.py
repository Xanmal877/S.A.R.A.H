"""Export her to one file, and open such a file with every check."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory

from modules import upgrade
from modules.memory import forget_record
from modules.memory.json_file_store import private_dirs, state_root
from modules.snapshot import Refused, archive, check, content, form, parts

MANIFEST = "MANIFEST.json"
_PATH = re.compile(r"state/([^/.\x00-\x1f][^/\x00-\x1f]{0,63})/([a-z_.]+)")
_FIELDS = {"format": int, "commit": str, "at": str, "parts": list, "left_out": list, "files": list,
           "seal": str}
_FIELDS_BY_FORMAT = {1: _FIELDS, form.FORMAT: {**_FIELDS, "about": list}}
_ENTRY = {"path": str, "part": str, "bytes": int, "sha256": str, "records": int}


def _seal(manifest: dict) -> str:
    body = {key: value for key, value in manifest.items() if key != "seal"}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def _characters(root) -> list:
    folder = root / "state"
    if folder.is_symlink():
        raise Refused("the state folder is a link")
    return sorted(p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()) if folder.is_dir() else []


def _collect(root, left, growth) -> tuple:
    """(members, manifest entries, names of old fields) of every store file that goes in."""
    members, entries, old = {}, [], set()
    for folder in _characters(root):
        for name, part in parts.table(growth).items():
            path = folder / name
            if part in left and name != forget_record.FILE or not os.path.lexists(path):
                continue
            if not stat.S_ISREG(path.lstat().st_mode):
                raise Refused(f"{name} of {folder.name} is not a plain file")
            data, records, dropped = content.packed(path, name, part, folder.name, left, growth)
            old.update(f"{name}: {field}" for field in dropped)
            _add(members, entries, f"state/{folder.name}/{form.member(name)}", part, data, records)
            if name == "episodes.sqlite":
                kept, number = content.passages_packed(path, folder.name, data)
                if number:  # with none, the file is one an older version still reads
                    _add(members, entries, f"state/{folder.name}/{content.PASSAGES}", part, kept, number)
    if not entries:
        raise Refused("there is nothing of hers here to export")
    return members, entries, old


def _add(members, entries, member, part, data, records):
    members[member] = data
    entries.append({"path": member, "part": part, "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(), "records": records})


def _left_out(left, old, growth) -> list:
    """What a snapshot does not hold, with the reason. The same on every computer, so that an
    imported state exports to the same file."""
    reasons = {**parts.OUT, **{name: "an old field, not used by this version" for name in old}}
    reasons.update({name: "left out with --without" for name, part in parts.table(growth).items()
                    if part in left})
    if "episodes" not in left:  # named even with none to clear: a second export must say the same
        reasons["links from episodes to their passages"] = "only links to files are cleared: where one is means nothing elsewhere"
    if "people" in left:
        reasons["other people's records"] = "left out with --without people"
    return [{"name": name, "why": why} for name, why in sorted(reasons.items())]


def export(dest, growth, without=()) -> dict:
    """Write the snapshot, 0600, never over an existing file; returns its manifest."""
    left = parts.skipped(without)
    root = state_root()
    dest = Path(dest).expanduser().absolute()
    if dest.parent.resolve().is_relative_to(root / "state"):
        raise Refused("a snapshot cannot be written inside the state it copies")
    if os.path.lexists(dest):
        raise Refused(f"{dest} exists already")
    members, entries, old = _collect(root, left, growth)
    included = sorted({entry["part"] for entry in entries})
    docs = form.docs(included)
    manifest = {"format": form.FORMAT, "commit": upgrade.code_version(),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "parts": included, "left_out": _left_out(left, old, growth), "files": entries,
                "about": [_about(name, data) for name, data in docs.items()]}
    manifest["seal"] = _seal(manifest)
    _write(dest, {MANIFEST: json.dumps(manifest, indent=2).encode(), **docs, **members}, growth)
    return manifest


def _about(name, data) -> dict:
    return {"path": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _write(dest, members, growth):
    """Beside the destination first; it gets its name only after it passed every check."""
    private_dirs(dest.parent)
    with NamedTemporaryFile(dir=dest.parent, prefix=".snapshot-", delete=False) as stream:
        partial = Path(stream.name)
        try:
            archive.write(stream, members)
            stream.flush()
            os.fsync(stream.fileno())
            with opened(partial, growth):
                pass
            _place(partial, dest)
        finally:
            partial.unlink(missing_ok=True)


def _place(partial, dest):
    try:
        os.link(partial, dest)  # unlike a rename, never replaces
    except FileExistsError:
        raise Refused(f"{dest} exists already") from None
    except OSError:  # a disk without hard links
        if os.path.lexists(dest):
            raise Refused(f"{dest} exists already") from None
        os.rename(partial, dest)


def _manifest(members: dict, growth) -> dict:
    manifest = json.loads(members.pop(MANIFEST).decode("utf-8"))
    version = manifest.get("format")
    if type(version) is int and version > form.FORMAT:
        raise Refused("a newer S.A.R.A.H wrote this file; update this installation first")
    if type(version) is not int or {key: type(value) for key, value in manifest.items()} \
            != _FIELDS_BY_FORMAT.get(version):
        raise Refused("its list of contents is not one this code knows")
    if manifest["seal"] != _seal(manifest):
        raise Refused("its list of contents was changed")
    listed = [entry["path"] for entry in [*manifest["files"], *manifest.get("about", [])]]
    if len(set(listed)) != len(listed) or set(listed) != set(members):
        raise Refused("its files do not match its list of contents")
    table = parts.table(growth) if version == 1 else form.table(parts.table(growth))
    for entry in manifest["files"]:
        _check_entry(entry, members, table)
    if manifest["parts"] != sorted({entry["part"] for entry in manifest["files"]}):
        raise Refused("its parts do not match its files")
    if version != 1:
        _check_docs(manifest, members)
    return manifest


def _check_docs(manifest, members):
    """The README and schemas are there and whole. Nothing ever reads what they say."""
    wanted = [form.README, *map(form.doc_name, manifest["parts"])]
    if [entry["path"] for entry in manifest["about"]] != wanted or any(
            entry != _about(entry["path"], members[entry["path"]]) for entry in manifest["about"]):
        raise Refused("its README or schemas are not the ones its list says")


def _check_entry(entry, members, table):
    match = _PATH.fullmatch(entry["path"])
    if ({key: type(value) for key, value in entry.items()} != _ENTRY or not match
            or table.get(match[2]) != entry["part"]):
        raise Refused("it holds a file, or a path, that does not belong in a snapshot")
    data = members[entry["path"]]
    if len(data) != entry["bytes"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise Refused(f"{match[2]} does not have the content its list says (wrong hash)")


def _unpack(members, manifest, scratch, growth):
    """Write every store file anew into the scratch root, checking its content."""
    # The passages go into the database of the episodes, so that one is built first.
    for entry in sorted(manifest["files"], key=lambda entry: entry["path"].endswith(content.PASSAGES)):
        _, character, name = entry["path"].split("/")
        data = members[entry["path"]]
        store = name if manifest["format"] == 1 else form.stored(name)
        path = scratch / "state" / character / store
        private_dirs(path.parent)
        if store == content.PASSAGES:
            database = path.with_name("episodes.sqlite")
            if not database.is_file():
                raise Refused("it holds passages without the memories that point to them")
            records = content.add_passages(database, data, character)
        elif manifest["format"] != 1 and store in content.DATABASES:
            data, records = content.built(data, store, character, entry["part"])
            _create(path, data)
        else:
            _create(path, data)
            records = _unpacked(path, store, character, data, manifest["format"], entry["part"], growth)
        if records != entry["records"]:
            raise Refused(f"{name} does not hold the number of records its list says")


def _create(path, data):
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
        stream.write(data)


def _unpacked(path, name, character, data, version, part, growth) -> int:
    """The number of records of a file written as it came; a format 1 database is rebuilt."""
    if name in content.DATABASES:
        rows = content.rows_of(path, name, character, sealed=True)
        path.write_bytes(content.database_bytes(name, rows))
        return len(rows)
    parsed = content.parse(data, name, growth)
    if version != 1:
        form.fits(parsed, part, name, name)
    return content.count(name, parsed)


@contextmanager
def opened(path, growth):
    """(manifest, scratch state root) of a snapshot that passed every check."""
    with TemporaryDirectory(prefix="sarah-snapshot-") as folder:
        scratch = Path(folder).resolve()
        try:
            manifest = _checked(Path(path).expanduser(), scratch, growth)
        except Refused:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError,
                RecursionError, sqlite3.Error) as e:
            raise Refused(f"not a snapshot I can trust ({type(e).__name__})") from None
        yield manifest, scratch


_NOUNS = {"identity": "opinions, interests, dislikes and notes", "personality": "changes to her personality",
          "mood": "needs of her mood", "people": "people she has a profile of", "facts": "facts",
          "episodes": "memories of events", "saved": "saved notes and past changes",
          "journal": "journal entries", "lessons": "lessons from past actions", "goals": "goals",
          "inbox": "inbox items", "home": "things done in her simulated home"}


def described(manifest) -> list:
    """What a checked snapshot holds, in plain words."""
    totals = {}
    for entry in manifest["files"]:
        if not entry["path"].endswith((".local_only", content.PASSAGES, forget_record.FILE)):
            totals[entry["part"]] = totals.get(entry["part"], 0) + entry["records"]
    who = sorted({entry["path"].split("/")[1] for entry in manifest["files"]})
    lines = [f"A snapshot of {', '.join(who)}, made {manifest['at']} by code {manifest['commit']} "
             f"(format {manifest['format']}). Every check passed.", "It holds:"]
    lines += [f"  {totals[part]} {_NOUNS[part]}" for part in parts.PARTS if part in totals]
    passages = sum(entry["records"] for entry in manifest["files"] if entry["path"].endswith(content.PASSAGES))
    if passages:
        lines.append(f"  {passages} passages of talks behind those memories")
    if manifest["left_out"]:
        lines.append("It does not hold:")
        lines += [f"  {row['name']}: {row['why']}" for row in manifest["left_out"]]
    return lines


def _checked(path, scratch, growth) -> dict:
    with open(path, "rb", opener=lambda p, flags: os.open(p, flags | os.O_NONBLOCK)) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > archive.MAX_BYTES + archive.MAX_MEMBERS * 2048:
            raise Refused("it is not a plain file, or far too large")
        members = archive.read(stream)
    if MANIFEST not in members:
        raise Refused("it has no list of contents")
    manifest = _manifest(members, growth)
    _unpack(members, manifest, scratch, growth)
    check.run(scratch)
    return manifest
