"""Model files he keeps (#189, BRAIN-12): what each one is, whether it is still that, and
bringing it back from his backup. Weights are copied only by `restore`."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

from modules import audit_log
from modules.memory.json_file_store import locked_json, state_root, write_json_atomic

FILE = "kept_models.json"
VERSION = 1
CHUNK = 4 * 1024 * 1024


def _path() -> Path:
    return state_root() / FILE


def load() -> dict:
    """Name -> record. A damaged list is an error, never an empty one."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or data.get("version") != VERSION or not isinstance(data.get("models"), dict):
        raise ValueError(f"{FILE} is not a list of kept models this code knows")
    return data["models"]


def _record(name: str) -> dict:
    if (row := load().get(name)) is None:
        raise ValueError(f"no kept model is called {name!r} (see: sarah_ctl.py models list)")
    return row


def _regular(path) -> Path:
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f"{path} is not a file")
    return path.resolve()


def _hash(path: Path, say, into=None) -> str:
    """sha256 of the file, saying every tenth; `into` receives a copy of the bytes."""
    size, done, told, digest = path.stat().st_size, 0, 0, hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(CHUNK):
            digest.update(chunk)
            if into is not None:
                into.write(chunk)
            done += len(chunk)
            if (tenth := done * 10 // max(size, 1)) > told:
                told = tenth
                say(f"  {path.name}: {min(tenth, 10) * 10}%")
    return digest.hexdigest()


def keep(file, source: str, licence: str, say, revision: str = "", note: str = "", replace: bool = False) -> dict:
    path = _regular(file)
    row = {"name": path.name, "file": str(path), "size": path.stat().st_size, "sha256": _hash(path, say),
           "licence": licence, "source": re.sub(r"(://)[^/\s@]+@", r"\1", source), "revision": revision,
           "note": note, "kept": datetime.now().astimezone().isoformat(timespec="seconds")}
    with locked_json(_path()) as target:
        models = load()
        if not replace and models.get(path.name, row)["sha256"] != row["sha256"]:
            raise ValueError(f"{path.name} is already kept with other content; --replace records this file instead")
        write_json_atomic(target, {"version": VERSION, "models": {**models, path.name: row}})
    audit_log.note("models.kept", path.name, "recorded", "operator")
    return row


def check(name: str, say) -> str:
    """"ok", or what differs from the record."""
    row = _record(name)
    path = Path(row["file"])
    if not path.is_file():
        return f"missing: {path}"
    try:
        size = path.stat().st_size
        if size != row["size"]:
            return f"differs: {size} bytes, kept as {row['size']}"
        return "ok" if _hash(path, say) == row["sha256"] else "differs: same size, other content"
    except OSError as e:
        return f"cannot be read ({type(e).__name__})"


def restore(name: str, from_file, to_file, say) -> None:
    """Copy his backup to `to_file`; it appears there only when it is the kept file."""
    row, source = _record(name), _regular(from_file)
    target = Path(to_file).expanduser().resolve()
    if target.exists() and (str(target) != row["file"] or target.samefile(source)):
        raise ValueError(f"{target} exists; only the kept file itself is ever replaced")
    if (free := shutil.disk_usage(target.parent).free) < row["size"]:
        raise ValueError(f"not enough room: {free} bytes free, {row['size']} needed")
    if source.stat().st_size != row["size"]:
        raise ValueError("that file is not the kept one (other size)")
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".restore-")
    try:
        with os.fdopen(handle, "wb") as copy:
            if _hash(source, say, copy) != row["sha256"]:
                raise ValueError("that file is not the kept one (other content)")
            copy.flush()
            os.fsync(copy.fileno())
        os.chmod(temporary, source.stat().st_mode & 0o777)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    audit_log.note("models.restored", name, "checked", "operator")


def _say(line: str) -> None:
    print(line, flush=True)


def _list() -> int:
    for row in load().values():
        print(f"{row['name']}  {row['size']} bytes  sha256 {row['sha256']}\n"
              f"  file: {row['file']}\n  from: {row['source']}  revision: {row['revision'] or '-'}\n"
              f"  licence: {row['licence']}\n  template/tokenizer: {row['note'] or '-'}  kept: {row['kept']}")
    if not load():
        print("no model is kept")
    return 0


def _check(args) -> int:
    results = {name: check(name, _say) for name in ([args.name] if args.name else load())}
    for name, result in results.items():
        print(f"{name}: {result}")
    if not results:
        print("no model is kept")
    return 0 if all(result == "ok" for result in results.values()) else 1


def cmd_models(args) -> int:
    try:
        if args.models_action == "keep":
            row = keep(args.file, args.source, args.licence, _say, args.revision, args.note, args.replace)
            print(f"Kept {row['name']}: sha256 {row['sha256']}. No copy was made; back the file up yourself.")
        elif args.models_action == "restore":
            restore(args.name, args.from_file, args.to_file, _say)
            print(f"Restored and checked: {args.to_file}")
        else:
            return _check(args) if args.models_action == "check" else _list()
    except (OSError, ValueError) as e:
        print(f"Not done: {e}", file=sys.stderr)
        return 1
    return 0


def add_kept_model_commands(sub) -> None:
    p = sub.add_parser("models", help="model files you keep: record, list, check and restore them")
    p.set_defaults(func=cmd_models)
    actions = p.add_subparsers(dest="models_action", required=True)
    keep_p = actions.add_parser("keep", help="record one model file; it is not copied")
    keep_p.add_argument("file")
    keep_p.add_argument("--from", dest="source", required=True, help="where it was downloaded from")
    keep_p.add_argument("--licence", required=True)
    keep_p.add_argument("--revision", default="")
    keep_p.add_argument("--note", default="", help="chat template or tokenizer it needs")
    keep_p.add_argument("--replace", action="store_true", help="record new content under a kept name")
    actions.add_parser("list", help="what is kept")
    actions.add_parser("check", help="hash the files again and say what differs").add_argument("name", nargs="?")
    back = actions.add_parser("restore", help="copy from your backup; accepted only if the hash fits")
    for name in ("name", "from_file", "to_file"):
        back.add_argument(name)
