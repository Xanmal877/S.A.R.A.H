"""Where an episode came from (#134): a reference and the passage's sha256, never the passage.

Only the runtime sets a source. A model has no argument for it."""
import hashlib
import json
from contextlib import contextmanager
from contextvars import ContextVar

from modules.files import search
from modules.memory import conversation, provenance
from modules.soul.identity_state.identity_state import active_person_id

# The shared files read during this request; None outside a request.
_reads: ContextVar = ContextVar("episode_source_reads", default=None)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


@contextmanager
def request():
    token = _reads.set([])
    try:
        yield
    finally:
        _reads.reset(token)


def file_lines(found, start: int, count: int):
    """The redacted lines of a (shared folder, real path) pair, or None if it may not be read."""
    loaded = search._open_shared(*found) if found else None
    if loaded is None:
        return None
    return "\n".join(search._lines(search.redact(loaded[0]))[start - 1:start - 1 + count])


def note_file(path: str, start_line: int, lines: int, local: bool) -> None:
    reads = _reads.get()
    found = search._resolve(path, local) if reads is not None else None
    start, count = max(1, start_line), max(1, min(lines, search.MAX_LINES))
    text = file_lines(found, start, count)
    if text:
        ref = json.dumps({"path": str(found[1]), "start": start, "count": count})
        reads.append(("file", ref, digest(text)))


def current():
    """(kind, reference, sha256) for an episode recorded now: the one shared file this
    request read, else what the caller said. None when the runtime does not know."""
    reads = _reads.get() or []
    if len({json.loads(ref)["path"] for _, ref, _ in reads}) == 1:
        return reads[-1]
    words, person = provenance.caller_words.get(), active_person_id.get()
    if not (words and person):
        return None
    return "talk", person, digest(conversation._stored_text(str(words[-1])))


def action_passage(proposal: dict) -> str:
    return json.dumps({key: proposal.get(key) for key in ("tool", "args", "outcome")},
                      sort_keys=True, ensure_ascii=False, default=str)


def action(proposal: dict):
    return "action", proposal["id"], digest(action_passage(proposal))
