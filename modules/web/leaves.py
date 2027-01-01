"""What may leave this computer in a web search (#186). The rules' data is in leaves.json.

He typed it or a cloud model was already allowed to see it; with a local engine, or after anything
local-only was read, only words of his own message. A refusal names the rule, never the word."""
from contextvars import ContextVar
import ipaddress
import json
from pathlib import Path
import re
import socket
import unicodedata

from modules.files import shared
from modules.memory import local_mark, provenance
from modules.memory.recall import _STOPWORDS
from modules.projects.find import Finder
from modules.redaction import redact
from modules.soul.identity_state.identity_state import active_character_id
from modules.soul.person_profiles import get_person_profile_store

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_RULES = [(what, re.compile(pattern, re.IGNORECASE)) for what, pattern in RULES["rules"]]


class Request:
    """What one request has already sent and been shown."""
    def __init__(self):
        self.sent, self.seen = [], ""


this_request: ContextVar = ContextVar("web_request", default=None)


def words(text) -> list:
    return re.findall(r"\w+", unicodedata.normalize("NFKC", str(text)).casefold())


def _long_number(query: str) -> bool:
    for run in re.findall(RULES["long_number"], query):
        if not all(re.fullmatch(RULES["year"], group) for group in re.findall(r"\d+", run)):
            return True
    return False


def _ipv6(word: str) -> bool:
    try:
        return bool(ipaddress.IPv6Address(word.strip("[](),.;").split("%")[0].split("/")[0]))
    except ValueError:
        return False


def _path(word: str) -> bool:
    plain = word.casefold().strip("\"'(),.;:?!")
    return "\\" in word or word.startswith("~") or "/" in word and plain not in RULES["slashed"]


def _shape(query: str):
    """The rule its form breaks, or None."""
    parts = query.split()
    if not 1 <= len(parts) <= RULES["words"] or any(len(part) > RULES["word_chars"] for part in parts):
        return f"it must be 1 to {RULES['words']} words"
    if not query.isprintable():
        return "it holds characters that do not print"
    if redact(query) != query:
        return "it holds a key or password"
    for what, pattern in _RULES:
        if pattern.search(query):
            return f"it holds {what}"
    if any(map(_ipv6, parts)):
        return "it holds an IP address"
    if any(map(_path, parts)):
        return "it holds a path"
    return "it holds a phone number or another long number" if _long_number(query) else None


def _people() -> list:
    """(name, whether each part of it counts alone) of everyone she has a profile of."""
    found = []
    people = get_person_profile_store(active_character_id.get()).to_dict()["people"]
    for person_id, profile in people.items():
        kind, _, tail = person_id.partition(":")
        named = [row.get("value") for key, row in (profile.get("preferences") or {}).items() if "name" in key]
        found += [(name, True) for name in (profile.get("display_name"), *named, tail if kind == "person" else "")]
    return found


def names() -> list:
    """The word runs that name him, her, someone she knows, or a folder or project of his."""
    found = [*_people(), *((name, True) for name in RULES["private_names"]),
             (active_character_id.get(), True), (Path.home().name, False), (socket.gethostname(), False)]
    found += [(folder.name, False) for folder in (*shared.load(), *Finder(local=True).repositories())]
    runs = set()
    for name, each in found:
        parts = words(name or "")
        runs.add(" ".join(parts))
        if each:
            runs.update(part for part in parts if len(part) > 2 and part not in _STOPWORDS)
    return sorted(runs - {""})


def _named(query: str, his: set, known: list) -> bool:
    said = f" {' '.join(words(query))} "
    return any(f" {run} " in said and not set(run.split()) <= his for run in (names() if known is None else known))


def refusal(query: str, known: list = None):
    """Why this query may not leave, or None. Fails closed: what cannot be checked is not sent.
    `known` is names() when the caller already has it."""
    query = unicodedata.normalize("NFKC", query)
    his = {word for text in provenance.caller_words.get() for word in words(text)}
    request = this_request.get() or Request()
    if len(request.sent) >= RULES["a_request"]:
        return f"at most {RULES['a_request']} look-ups in one request"
    if broken := _shape(query):
        return broken
    try:
        if _named(query, his, known):
            return "it holds a name of a person, folder or project that he did not say just now"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "the names that must stay here cannot be read"
    asked = set(words(query))
    if not local_mark.cloud() and not asked <= his:
        return "on this route only words from his own message may leave"
    if request.sent and not asked <= his | set(words(" ".join(request.sent) + " " + request.seen)) | set(
            RULES["filler"]):
        return "after a look-up, only words of his message, your earlier query or its results may leave"
    return None
