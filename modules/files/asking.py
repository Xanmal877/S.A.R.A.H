"""What his sentence asks of a new file, by rule: folder, name and what should be in it. Her own code
reads it with asked_to_write; a model's call is held against the same reading (#187)."""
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
_KIND = r"(?:new\s+)?(?:(?:text|markdown|csv)\s+)?"
# What is not the content: where it goes and what it is called, then the order itself.
_ABOUT_THE_FILE = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"\b(?:as|to|into|in)\s+(?:(?:a|an)\s+{_KIND}file\b(?!\s+(?:called|named))|(?=\S+\.(?:txt|md|csv)\b))",
    rf"\b(?:a|another)\s+{_KIND}file\b",
    r"(?:\b(?:as|to|into|in|called|named)\s+)?[\"'“]?[^\s\"'“”/\\]+\.(?:txt|md|csv)\b[\"'”]?",
    r"\b(?:called|named)\s+[\"'“]?[\w.-]*\w[\"'”]?"))
_ORDER = re.compile(r"^(?:make|create|start|write|save|jot|note|put)\b(?:\s+down\b)?(?:\s+me\b)?", re.IGNORECASE)
_JOINT = re.compile(r"^(?:down\b|with\b|containing\b|of\b|for\b(?=\s+the\s+trip))\s*|(?:\s+(?:down|in|into|to|as))+$", re.IGNORECASE)


def _names(sentence: str) -> set:
    """The file names he gave; "called shopping" and "shopping.txt" are one."""
    found = {(a or b).casefold(): a or b for a, b in _NAMED.findall(sentence)}
    return {name for key, name in found.items() if not any(other.startswith(f"{key}.") for other in found)}


def _places(sentence: str) -> list:
    """The folders he named: paths as he wrote them, else folder names."""
    paths = _PATH.findall(sentence)
    words = {(a or b).casefold() for a, b in _FOLDER.findall(sentence)} - _NO_FOLDER
    return paths or sorted(words)


def _content(sentence: str, places: list) -> str:
    """His words for what goes in it; "this", "that" or "it" mean what was said before."""
    from modules.tools import on_request  # which reads this module's rules

    text = on_request.bare(sentence)
    for place in places:
        word = re.escape(place)
        text = re.sub(rf"(?:\b(?:in|into|to|inside|under)\s+)?(?:(?:my|the|our)\s+)?{word}(?:\s+folder\b)?", " ",
                      text, flags=re.IGNORECASE)
    for pattern in _ABOUT_THE_FILE:
        text = pattern.sub(" ", text)
    text = " ".join(_ORDER.sub("", text.strip()).split()).strip(" ,.:;!")
    return _JOINT.sub("", text).strip(" ,.:;!")


def asked_to_write(text: str):
    """{"folder", "name", "what"} when the whole message plainly asks for one new file, else None.
    "folder" is "" and "name" None where he names none; a name without an ending becomes .txt."""
    from modules.tools import on_request

    found = on_request.asked_for(str(text))
    if len(found) != 1 or found[0][0] != "write_new_file":
        return None
    sentence = found[0][1]
    names, places = _names(sentence), _places(sentence)
    if len(names) > 1 or len(places) > 1:
        return None
    name = next(iter(names), None)
    if name and not name.casefold().endswith(hands.SUFFIXES):
        name += ".txt"
    return {"folder": places[0] if places else "", "name": name, "what": _content(sentence, places)}


def _named_right(sentence: str, name: str) -> bool:
    wanted, name = {found.casefold() for found in _names(sentence)}, name.casefold()
    return not wanted or len(wanted) == 1 and bool(
        wanted & {name, *(name.removesuffix(suffix) for suffix in hands.SUFFIXES)})


def _placed_right(sentence: str, folder_text: str) -> bool:
    try:
        folder = hands.folder_for(folder_text)
    except (hands.Refused, OSError, ValueError):
        return False
    if paths := _PATH.findall(sentence):
        return [shared.real_path(path) for path in paths] == [folder]
    if words := _places(sentence):
        return words == [folder.name.casefold()]
    return shared.writable() == {folder}


def refused(sentence: str) -> bool:
    return bool(_NOT_NOW.search(sentence))


def suits(sentence: str, args: dict) -> bool:
    name, folder = args.get("name"), args.get("folder_or_path")
    if set(args) != {"folder_or_path", "name", "text"} or not isinstance(name, str) or not isinstance(folder, str):
        return False
    return _named_right(sentence, name) and _placed_right(sentence, folder)
