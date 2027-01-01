"""What she did to files, and what each file looked like when she last read it (#187). Both live
beside the shared folders in the same file."""
from datetime import datetime

from modules.files import shared

KEEP = 200


def rows() -> list:
    found = shared.stored().get("changes")
    return [row for row in found if isinstance(row, dict)] if isinstance(found, list) else []


def find(number):
    return next((row for row in rows() if row.get("number") == number), None)


def add(what: str, source: str, target: str, digest: str) -> dict:
    """Written before the disk is touched, so nothing she does can be without its row."""
    with shared.changing() as data:
        kept = data.setdefault("changes", [])
        row = {"number": max((old["number"] for old in kept), default=0) + 1, "what": what, "from": source,
               "to": target, "hash": digest, "at": datetime.now().astimezone().isoformat(timespec="seconds")}
        kept.append(row)
        del kept[:-KEEP]
    return row


def drop(number: int) -> None:
    with shared.changing() as data:
        data["changes"] = [row for row in data.get("changes", []) if row["number"] != number]


def mark_undone(number: int) -> None:
    with shared.changing() as data:
        for row in data.get("changes", []):
            if row["number"] == number:
                row["undone"] = True


def stamp(info) -> list:
    return [info.st_size, info.st_mtime_ns]


def seen(path) -> list:
    return shared.stored().get("seen", {}).get(str(path))


def note_seen(path, found: list) -> None:
    """`found` None forgets the file."""
    if seen(path) == found:
        return
    with shared.changing() as data:
        known = data.setdefault("seen", {})
        known.pop(str(path), None)
        if found:
            known[str(path)] = found
        for old in list(known)[:-KEEP]:
            del known[old]
