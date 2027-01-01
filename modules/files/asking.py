"""Whether the file she is about to write is the one he asked for: its name and folder follow from
his sentence, and when he names no folder it is the only one open for writing (#187)."""
import re

from modules.files import hands, shared

# Text that is to come from somewhere else, or a request he takes back in the same sentence.
_NOT_NOW = re.compile(
    r"never ?mind|\bnot\b|n['’]t\b|\bactually\b|\bwait\b|\b(?:leave|forget) it\b|https?:|\b(?:pages?|sites?|websites?|"
    r"web|clipboard|e-?mails?|mail|messages?|screen|downloaded|attachments?|says?|said|wrote|told|asks?)\b",
    re.IGNORECASE)
_NAMED = re.compile(r"([^\s\"'“”/\\]+\.(?:txt|md|csv))\b|\b(?:called|named)\s+[\"'“]?([\w.-]*\w)", re.IGNORECASE)
_FOLDER = re.compile(r"\b(?:in|into|to|inside|under)\s+(?:my|the|our)\s+([\w-]+)|\b([\w-]+)\s+folder\b",
                     re.IGNORECASE)
_PATH = re.compile(r"(?<![\w.])(?:~|\.\.)?/[^\s\"'“”]*[\w/]")
_NO_FOLDER = frozenset({"a", "the", "my", "new", "text", "file", "files", "this", "that", "same"})


def _names(sentence: str) -> set:
    """The file names he gave; "called shopping" and "shopping.txt" are one."""
    found = {(a or b).casefold() for a, b in _NAMED.findall(sentence)}
    return {name for name in found if not any(other.startswith(f"{name}.") for other in found)}


def _named_right(sentence: str, name: str) -> bool:
    wanted, name = _names(sentence), name.casefold()
    return not wanted or len(wanted) == 1 and bool(
        wanted & {name, *(name.removesuffix(suffix) for suffix in hands.SUFFIXES)})


def _placed_right(sentence: str, folder_text: str) -> bool:
    try:
        folder = hands.folder_for(folder_text)
    except (hands.Refused, OSError, ValueError):
        return False
    paths = _PATH.findall(sentence)
    if paths:
        return [shared.real_path(path) for path in paths] == [folder]
    words = {(a or b).casefold() for a, b in _FOLDER.findall(sentence)} - _NO_FOLDER
    if words:
        return words == {folder.name.casefold()}
    return shared.writable() == {folder}


def refused(sentence: str) -> bool:
    return bool(_NOT_NOW.search(sentence))


def suits(sentence: str, args: dict) -> bool:
    name, folder = args.get("name"), args.get("folder_or_path")
    if set(args) != {"folder_or_path", "name", "text"} or not isinstance(name, str) or not isinstance(folder, str):
        return False
    return _named_right(sentence, name) and _placed_right(sentence, folder)
