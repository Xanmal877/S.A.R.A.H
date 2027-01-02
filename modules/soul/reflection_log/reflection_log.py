"""
Per-character versioned bounded reflection journal.

This store is SYSTEM-WRITTEN ONLY. It is NOT a tool, is NOT registered in the
tool registry (modules/tools/init_tools.py), and is NOT exposed to Discord. The
autonomous loop (mainAgent) and the outcome interpreter
(modules/soul/experience/outcome_interpreter.py, itself reachable only from the
ToolOrchestrator) append entries; no model tool can read or write it, so the
journal is a trusted record of the runtime's own deterministic action-outcome
reasoning rather than something an LLM (or a Discord caller) can influence.

Each character's journal lives under
~/.sarah/state/{character_id}/reflection_log.json, honoring SARAH_STATE_DIR via
modules.memory.json_file_store.state_dir (the same path rule as goals /
action_proposals). It is versioned so a later phase can migrate without
misreading old files, and bounded to the most recent REFLECTION_LOG_CAP entries
(older entries are dropped, newest kept - FIFO). Unknown versions fail closed
(read as empty, never overwritten) rather than guessing at a shape the code doesn't understand.

Journal layout (a sibling of goals.json / action_proposals.json):

  {
    "version": 1,
    "entries": [                       # ordered oldest -> newest (list() returns newest first)
      {
        "id": "reflection-...",        # stable, per-character store (ids needn't be global)
        "recorded_at": str,            # ISO-8601
        "kind": autonomous | outcome | decision | correction,
        "content": str,                # bounded deterministic text (see below)
        "goal_id": str|None,           # linked goal, when this turn concerned one
        "proposal_id": str|None,       # linked action proposal, for outcome entries
        "outcome": success|failure|None,  # for outcome entries; else None
        "source": str,                 # provenance: "autonomous_loop" | "outcome_interpreter" | "operator"
        "tools": [str],                # autonomous only: tools that really ran (#74)
        "refused": [str],              # autonomous only: tools she tried that were refused (#78)
        "turned": {},                  # her own thoughts only: subject, source, take, consequence
        "corrects": str,               # correction only: the id of the entry it marks inaccurate
      }
    ]
  }

Every field is written by the runtime from deterministic data - never raw tool
args, never unmodified LLM output, never content that encodes anything the
model could use to launder privileged information. `content` for an autonomous
entry is the character's own (scheduler-deduped) reflection output; for an
outcome entry it is the interpreter's bounded reason built only from the
executor success flag + goal state (see outcome_interpreter.py).
"""

import logging
import os
import re
import uuid
from datetime import datetime

from modules.memory import local_mark
from modules.memory.json_file_store import character_store, edit_json, load_json, state_dir
from modules.redaction import redact
from modules.soul.identity_state.identity_state import active_character_id

logger = logging.getLogger("ReflectionLog")

# Schema version for a reflection_log file. Bump + add a migration (don't
# silently rewrite) if the on-disk shape ever changes.
REFLECTION_LOG_VERSION = 1

# Hard bound on how many journal entries a character retains. When the journal
# exceeds this, the OLDEST entries are dropped (newest kept).
REFLECTION_LOG_CAP = 200

# Journal entry kinds: her own inference, an action the runtime ran, an
# operator decision on a proposal (it never ran), an operator correction.
ENTRY_AUTONOMOUS = "autonomous"
ENTRY_OUTCOME = "outcome"
ENTRY_DECISION = "decision"
ENTRY_CORRECTION = "correction"
ENTRY_KINDS = (ENTRY_AUTONOMOUS, ENTRY_OUTCOME, ENTRY_DECISION, ENTRY_CORRECTION)

# Provenance markers for the entry `source` field.
SOURCE_AUTONOMOUS_LOOP = "autonomous_loop"
SOURCE_OUTCOME_INTERPRETER = "outcome_interpreter"
SOURCE_OPERATOR = "operator"
CORRECTION_NOTE_LIMIT = 300


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _new_entry_id() -> str:
    return f"reflection-{uuid.uuid4().hex[:8]}"


def _empty() -> dict:
    return {"version": REFLECTION_LOG_VERSION, "entries": []}


def _trim(entries: list) -> None:
    """Drop the oldest entries beyond the cap (newest kept)."""
    del entries[:-REFLECTION_LOG_CAP]


def _names(tools) -> list:
    return sorted({str(name)[:64] for name in tools})[:20]


class ReflectionLogStore:
    """Per-character versioned, bounded reflection journal.

    Layout:
      { "version": 1, "entries": [ {entry...}, ... ] }
    """

    _version = REFLECTION_LOG_VERSION

    def __init__(self, character_id: str = "sarah", storage_path: str = None):
        self.character_id = character_id
        self.storage_path = storage_path or os.path.join(
            state_dir(character_id), "reflection_log.json"
        )
        self.storage_path = os.path.expanduser(self.storage_path)

    # ── persistence ───────────────────────────────────────────────────
    def to_dict(self) -> dict:
        saved = load_json(self.storage_path, _empty())
        _trim(saved["entries"])
        return saved

    # ── append ───────────────────────────────────────────────────────
    def append(self, *, kind: str, content: str, goal_id: str = None,
               proposal_id: str = None, outcome: str = None,
               source: str = None, local: bool = None, tools=None, refused=None,
               verification: str = None, turned: dict = None) -> int:
        """Append one journal entry (system-written only). Returns the new
        total entry count, or -1 on invalid input/storage failure.

        Never stores raw action args or unmodified model content beyond the
        bounded `content` the caller (autonomous loop / outcome interpreter)
        explicitly hands in. `outcome` must be 'success'/'failure' or None.
        """
        if kind not in ENTRY_KINDS:
            logger.warning("Reflection log refuses unknown kind %r.", kind)
            return -1
        if content is None:
            content = ""
        content = redact(str(content))[:4000]
        outcome = outcome if outcome in ("success", "failure") else None
        source = source or (SOURCE_AUTONOMOUS_LOOP if kind == ENTRY_AUTONOMOUS
                            else SOURCE_OUTCOME_INTERPRETER)
        entry = {
            "id": _new_entry_id(),
            "recorded_at": _now_iso(),
            "kind": kind,
            "content": content,
            "goal_id": goal_id or None,
            "proposal_id": proposal_id or None,
            "outcome": outcome,
            "source": source,
            "local": local if isinstance(local, bool) else None,
        }
        if tools is not None:
            # What really ran, so a reflection cannot claim checks it never made.
            entry["tools"] = _names(tools)
        if refused:
            entry["refused"] = _names(refused)
        if turned:
            # Her own thought: what it was about, her take and what came of it (#191).
            entry["turned"] = turned
        if verification in ("confirmed", "contradicted"):
            entry["verification"] = verification
        if local is not False and local_mark.on():
            entry[local_mark.FIELD] = True
        try:
            with edit_json(self.storage_path, _empty()) as state:
                state["entries"].append(entry)
                _trim(state["entries"])
        except (OSError, ValueError) as e:
            logger.warning("Could not save reflection log to %s: %s", self.storage_path, e)
            return -1
        return len(state["entries"])

    # ── read / query ────────────────────────────────────────────────
    def list(self, *, limit: int = None) -> list:
        """Return journal entries, newest first (bounded)."""
        if limit is not None:
            limit = max(1, min(int(limit), REFLECTION_LOG_CAP))
        return self.to_dict()["entries"][::-1][:limit]

    def count(self) -> int:
        return len(self.to_dict()["entries"])

    def dispute(self, entry_id: str, note: str):
        """Append an operator correction marking entry_id inaccurate. The entry
        itself stays exactly as written; it just stops reaching her prompt.
        Returns the correction, or None when there is no such entry."""
        note = redact(" ".join(str(note or "").split()))[:CORRECTION_NOTE_LIMIT]
        if not note:
            raise ValueError("a correction needs a note saying what was wrong")
        with edit_json(self.storage_path, _empty()) as state:
            target = next((e for e in state["entries"] if e.get("id") == entry_id), None)
            if target is None:
                return None
            if target.get("kind") == ENTRY_CORRECTION:
                raise ValueError("that entry is itself a correction")
            correction = {"id": _new_entry_id(), "recorded_at": _now_iso(), "kind": ENTRY_CORRECTION,
                          "content": note, "goal_id": None, "proposal_id": None, "outcome": None,
                          "source": SOURCE_OPERATOR, "local": False, "corrects": entry_id}
            state["entries"].append(correction)
            _trim(state["entries"])
        return correction

    def erase_where(self, doomed) -> int:
        """Erase every entry whose content `doomed(content)` picks; returns how many."""
        if not os.path.exists(self.storage_path):
            return 0
        with edit_json(self.storage_path, _empty()) as state:
            kept = [entry for entry in state["entries"] if not doomed(entry.get("content"))]
            removed = len(state["entries"]) - len(kept)
            state["entries"] = kept
        return removed


# ── per-character registry + contextvar resolution (same as goals/proposals) ──
_reflection_stores: dict[str, "ReflectionLogStore"] = {}


def get_reflection_log_store(character_id: str = "sarah") -> "ReflectionLogStore":
    """Look up (or lazily create) the reflection journal store for a character."""
    return character_store(_reflection_stores, ReflectionLogStore, character_id)


def _active_store() -> "ReflectionLogStore":
    """Resolve the store for whichever character's runtime is writing journal
    entries (matches the active_character_id used by goals / action_proposals)."""
    return get_reflection_log_store(active_character_id.get())


def _clear_reflection_log_store_cache():
    _reflection_stores.clear()


# ── bounded rendering / query helper (autonomous recall) ───────────────
# A read-only rendering helper for the *autonomous* reasoning context. It is
# NOT a tool, is NOT registered in modules/tools/init_tools.py, and is NOT
# exposed to Discord - it is called only from modules/context
# (assemble_autonomous_context), so it remains read-only system plumbing just
# like the rest of the journal. It emits ONLY the bounded `content` field of the
# newest entries plus their kind, never raw person ids / goal ids / proposal
# ids / action args, and is bounded to RECENT_EXPERIENCE_LIMIT entries.
RECENT_EXPERIENCE_LIMIT = 5
_INTERNAL_REFERENCE_PATTERN = re.compile(r"\b(?:goal|proposal)-[0-9a-f]+\b", re.IGNORECASE)


def recent_experiences_summary(character_id: str = None, *,
                               limit: int = RECENT_EXPERIENCE_LIMIT, local_model: bool = None) -> str:
    """Render the most recent reflection-log entries for a character as a
    bounded context snippet for autonomous reasoning.

    Selects only the newest `limit` entries (default / hard max
    RECENT_EXPERIENCE_LIMIT = 5) from the given character's journal, labels each
    as either prior autonomous reflection or an action outcome, and renders
    ONLY the bounded `content` field - never raw person ids, goal ids, proposal
    ids, or action args. Returns "" when there are no journal entries so the
    caller can omit the entire section.

    Output is bounded by construction: at most `limit` entries, each with
    already-bounded content (see ReflectionLogStore.append), so the returned
    string cannot grow without limit. It is a flat, read-only snapshot fed
    forward into the reasoning prompt; it is never written back to the journal,
    so it cannot recursively add journal text to itself.
    """
    cid = character_id or active_character_id.get()
    try:
        limit = max(1, min(int(limit), RECENT_EXPERIENCE_LIMIT))
    except (TypeError, ValueError):
        limit = RECENT_EXPERIENCE_LIMIT
    try:
        entries = get_reflection_log_store(cid).list()
    except Exception:  # noqa: BLE001 - recall must never break context assembly
        return ""
    disputed = {e.get("corrects") for e in entries if e.get("kind") == ENTRY_CORRECTION}
    entries = [e for e in entries if e.get("id") not in disputed]
    if local_model is False:
        # A local model's reflections may describe the screen; they never reach a cloud one.
        entries = [entry for entry in entries if entry.get("local") is False]
    local_mark.visible(entries[:limit])  # a local model that is given a marked entry is marked
    # Corrections stay in view while they are in the journal, or a restated claim could return.
    shown = entries[:limit]
    shown += [e for e in entries[limit:] if e.get("kind") == ENTRY_CORRECTION][:CORRECTIONS_SHOWN]
    return "\n".join(line for e in shown if (line := _experience_line(e)))


CORRECTIONS_SHOWN = 3
_LABELS = {ENTRY_OUTCOME: "Action outcome", ENTRY_DECISION: "Operator decision",
           ENTRY_CORRECTION: "Operator correction"}


def _experience_line(e) -> str:
    content = (e.get("content") or "").strip()
    if not content:
        return ""
    # Autonomous text can echo a selected-goal/proposal handle from its
    # prompt. Keep those internal IDs out of subsequent model context.
    content = _INTERNAL_REFERENCE_PATTERN.sub("[internal reference]", content)
    if e.get("kind") == ENTRY_CORRECTION:
        content = f"An earlier entry was inaccurate and has been withdrawn: {content}"
    if isinstance(e.get("tools"), list):
        ran = ", ".join(e["tools"]) or "none"
        content += f" (tools that actually ran: {ran})"
    if e.get("refused"):
        content += f" (tried but not run: {', '.join(e['refused'])})"
    return f"- [{_LABELS.get(e.get('kind'), 'Autonomous reflection')}] {content}"
