"""Where an episode came from (#134): a reference and the passage's sha256. A talk passage is also
kept (#157, passages.py), because the recent conversation is gone after a day.

Only the runtime sets a source. A model has no argument for it."""
import hashlib
import json
import logging
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from pathlib import Path

from modules.files import search, shared
from modules.memory import conversation, passages, provenance
from modules.memory.episodic_memory import get_episodic_store
from modules.soul.action_proposals import get_action_proposal_store
from modules.soul.identity_state.identity_state import active_person_id

# The shared files read during this request; None outside a request.
_reads: ContextVar = ContextVar("episode_source_reads", default=None)
# {(person, sha256): words} of the talk passages that an episode of this request points to.
_talked: ContextVar = ContextVar("episode_source_talked", default=None)

logger = logging.getLogger("EpisodeSource")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


@contextmanager
def request():
    token, said = _reads.set([]), _talked.set({})
    try:
        yield _talked.get()
    finally:
        _talked.reset(said)
        _reads.reset(token)


def keep(character: str, said: dict, local_only: bool) -> None:
    """Keep the words of this turn that an episode now points to."""
    try:
        for (person, sha), text in said.items():
            passages.keep(get_episodic_store(character), person, sha, text, local_only)
    except Exception as e:  # noqa: BLE001 - memory must never change the reply
        logger.warning("Could not keep a passage: %s", type(e).__name__)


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
    text = conversation._stored_text(str(words[-1]))
    sha, said = digest(text), _talked.get()
    if said is not None:
        said[person, sha] = text
    return "talk", person, sha


def action_passage(proposal: dict) -> str:
    return json.dumps({key: proposal.get(key) for key in ("tool", "args", "outcome")},
                      sort_keys=True, ensure_ascii=False, default=str)


def action(proposal: dict):
    return "action", proposal["id"], digest(action_passage(proposal))


GONE = "The passage is gone."
CHANGED = "The passage has changed since the memory was made, so it is not shown."
UNSHARED = "The passage is in a folder that is not shared, so it is not read."
LINKED = "The path now goes through a link, so it is not read."
UNREADABLE = "The file may not be read (hidden, secret-looking, too large or binary)."


def _shared_file(path: str):
    """((shared folder, real path), "") for a file still where it was, else (None, why)."""
    real = shared.real_path(path)
    if str(real) != path:
        return None, LINKED
    folders = shared.load()
    root = shared.containing(real, folders)
    if root is None:
        return None, UNSHARED
    return ((root, real), "") if real.exists() else (None, GONE)


def _talk(character, person, sha):
    kept = passages.read(get_episodic_store(character), person, sha)
    if kept is not None and digest(kept) == sha:
        return kept, ""
    turns = conversation.recent_turns(character, person, limit=conversation.MAX_TURNS, max_chars=1 << 30)
    found = next((turn["user"] for turn in turns if digest(turn["user"]) == sha), None)
    return (found, "") if found is not None else (None, GONE)


def _file(character, ref, sha):
    ref = json.loads(ref)
    found, why = _shared_file(ref["path"])
    if why:
        return None, why
    text = file_lines(found, ref["start"], ref["count"])
    if text is None:
        return None, UNREADABLE
    return (text, "") if digest(text) == sha else (None, CHANGED)


def _action(character, ref, sha):
    proposal = get_action_proposal_store(character).get(ref)
    if proposal is None:
        return None, GONE
    text = action_passage(proposal)
    return (text, "") if digest(text) == sha else (None, CHANGED)


def _archive_message(index: Path, rowid: int):
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        row = conn.execute("SELECT * FROM msg WHERE rowid = ?", (rowid,)).fetchone()
    return None if row is None else str(row[0])


def _archive(character, ref, sha):
    """A message of a Claude export index; the index is a file like any other."""
    ref = json.loads(ref)
    found, why = _shared_file(ref["index"])
    if why:
        return None, why
    text = _archive_message(found[1], ref["rowid"])
    if text is None:
        return None, GONE
    return (text, "") if digest(text) == sha else (None, CHANGED)


_READERS = {"talk": _talk, "file": _file, "action": _action, "archive": _archive}


SOURCES_SINCE = "2026-12-30"  # episodes made before this day could not name one (#134)


def unrecorded(episode: dict) -> str:
    """The words for an episode that names no source; never a guess at one."""
    if str(episode.get("recorded_at", "")) < SOURCES_SINCE:
        return "source not recorded (from before December 30)"
    return "source not recorded"


def passage(character: str, episode: dict):
    """(the original passage, "") or (None, why not). For the operator and for forgetting."""
    kind = episode.get("origin_kind")
    if kind == "forgotten":
        return None, "The passage was forgotten."
    if kind not in _READERS:
        return None, f"No source was kept for this memory: {unrecorded(episode)}."
    try:
        read = _READERS[kind]
        return read(character, episode["origin_ref"], episode["origin_sha256"])
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return None, "The source could not be read."


def where(episode: dict) -> str:
    """The reference in words, for the operator."""
    kind, ref = episode["origin_kind"], episode["origin_ref"]
    if kind == "talk":
        return f"your words in a talk ({ref})"
    if kind == "action":
        return f"action proposal {ref}"
    ref = json.loads(ref)
    if kind == "file":
        return f"{ref['path']}, from line {ref['start']}"
    return f"{ref['index']}, message {ref['rowid']}"
