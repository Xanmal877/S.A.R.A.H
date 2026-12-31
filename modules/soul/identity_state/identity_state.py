from contextlib import contextmanager
import contextvars
from copy import deepcopy
from datetime import datetime, timedelta
import json
import os
import stat
from typing import Optional

from modules.memory import local_mark
from modules.memory.json_file_store import character_store, locked_json, state_dir, write_json_atomic
from modules.soul.identity_state import notes as note_rules
from modules.soul.identity_state import opinions as rules


def _open_snapshot(path, flags):
    return os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK)


class IdentityState:
    """A character-scoped handle. Committed JSON, not the handle, owns identity."""

    def __init__(self, storage_path: str = None, character_id: str = "sarah"):
        self.character_id = character_id
        self.storage_path = os.path.abspath(storage_path or os.path.join(state_dir(character_id), "identity_state.json"))

    def to_dict(self, *, require_persisted: bool = False) -> dict:
        state = {"opinions": {}, "interests": [], "dislikes": [], "relationship_notes": [], "goals": []}
        try:
            if os.path.islink(os.path.dirname(self.storage_path)):
                raise ValueError("Aliased identity directory")
            with open(self.storage_path, encoding="utf-8", opener=_open_snapshot) as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                    raise ValueError("Expected a private identity snapshot")
                saved = json.load(stream)
        except FileNotFoundError:
            if require_persisted:
                raise
            saved = {}
        if not isinstance(saved, dict):
            raise ValueError("Identity state must be a JSON object")
        if saved.get("character_id", self.character_id) != self.character_id:
            raise ValueError("Identity belongs to a different character")
        for field, default in state.items():
            if field in saved and not isinstance(saved[field], type(default)):
                raise ValueError(f"Invalid identity field: {field}")
        version = saved.get("schema_version", 1)
        revision = saved.get("revision", 0)
        if type(version) is not int or version != 1 or type(revision) is not int or revision < 0:
            raise ValueError("Unsupported identity schema or revision")
        state.update(saved, schema_version=version, revision=revision)
        return state

    @contextmanager
    def _edit(self):
        with locked_json(self.storage_path) as path:
            committed = self.to_dict()
            working = deepcopy(committed)
            yield working
            if working != committed:
                working["character_id"] = self.character_id
                working["revision"] = committed["revision"] + 1
                write_json_atomic(path, working)

    @property
    def opinions(self):
        return self.to_dict()["opinions"]

    @property
    def interests(self):
        return self.to_dict()["interests"]

    @property
    def dislikes(self):
        return self.to_dict()["dislikes"]

    @property
    def goals(self):
        return self.to_dict()["goals"]

    @property
    def relationship_notes(self):
        return self.to_dict()["relationship_notes"]

    def form_opinion(self, topic: str, opinion: str, reasoning: str = "", kind: str = "",
                     rests_on: str = "") -> list:
        kind, basis, source_time, notes = rules.classify(
            self.character_id, active_person_id.get(), kind, rests_on)
        with self._edit() as state:
            row = {"opinion": opinion, "reasoning": reasoning, "updated_at": _now(),
                   "kind": kind, "basis": basis}
            said = rules.write(state, topic, row, source_time)
        return [said, *notes]

    def said_lately(self, key: str) -> bool:
        return _within_a_day(self.to_dict().get("said", {}).get(key), datetime.now())

    def note_said(self, key: str, now: datetime):
        with self._edit() as state:
            kept = {k: at for k, at in state.get("said", {}).items() if _within_a_day(at, now)}
            state["said"] = {**kept, key: now.isoformat()}

    def forget_quoting(self, quoted):
        if not os.path.exists(self.storage_path):
            return
        with self._edit() as state:
            rules.erase(state, quoted)
            note_rules.erase(state, quoted)

    def get_opinion(self, topic: str):
        return self.to_dict()["opinions"].get(topic)

    def add_interest(self, interest: str, dated: bool = False, why: str = "", basis: str = "") -> bool:
        return self._append_unique("interests", interest, dated, why, basis)

    def add_dislike(self, dislike: str, dated: bool = False, why: str = "", basis: str = "") -> bool:
        return self._append_unique("dislikes", dislike, dated, why, basis)

    def _append_unique(self, field, value, dated, why="", basis="") -> bool:
        """False when the owner removed it: it does not come back by itself."""
        with self._edit() as state:
            if rules.was_removed(state, field.removesuffix("s"), value):
                return False
            if value not in state[field]:
                state[field].append(value)
                if dated:
                    rules.date(state, field, value, "her", why=why, basis=basis)
            elif dated:
                rules.explain(state, field, value, why, basis)
            if local_mark.stamp() and value not in state.get(local_mark.FIELD, {}).get(field, []):
                state.setdefault(local_mark.FIELD, {}).setdefault(field, []).append(value)
        return True

    def add_relationship_note(self, note: str) -> bool:
        """False when the owner removed or replaced these words: they do not come back by themselves."""
        with self._edit() as state:
            if rules.was_removed(state, "note", note):
                return False
            notes = state["relationship_notes"]
            if not any(isinstance(row, dict) and row.get("note") == note for row in notes):
                notes.append(local_mark.mark({"note": note, "timestamp": _now()}))
        return True

    def add_goal(self, goal: str):
        with self._edit() as state:
            if _active_legacy_goal(state, goal) is None:
                row = {"goal": goal, "status": "active", "created_at": _now()}
                state["goals"].append(local_mark.mark(row))

    def complete_goal(self, goal: str) -> bool:
        with self._edit() as state:
            row = _active_legacy_goal(state, goal)
            if row is None:
                return False
            row["status"] = "done"
        return True

    def summary(self, max_opinions: int = 5, max_notes: int = 5) -> str:
        state = self.to_dict()
        parts, kept = [], 0
        for field in ("interests", "dislikes"):
            marks = state.get(local_mark.FIELD, {}).get(field, [])
            values = local_mark.visible(state[field], marks.__contains__)
            kept += values.kept
            if values:
                parts.append(f"{field.capitalize()}: " + ", ".join(
                    value + local_mark.label({local_mark.FIELD: value in marks}) for value in values))
        opinions = local_mark.visible(state["opinions"].items(), lambda item: item[1].get(local_mark.FIELD))
        recent = opinions[-max_opinions:] if max_opinions > 0 else []
        if recent:
            parts.append("Recent opinions: " + "; ".join(
                f"{topic}: {data['opinion']}{local_mark.label(data)} ({_tag(data)})"
                for topic, data in recent))
            if any(_tag(data) == "view" for _, data in recent):
                parts.append("A view is your own opinion, not an established fact.")
        notes = local_mark.visible([] if of_someone_else(active_person_id.get())
                                   else state["relationship_notes"])
        shown = notes[-max_notes:] if max_notes > 0 else []
        if shown:
            parts.append("Relationship notes: " + "; ".join(row["note"] + local_mark.label(row) for row in shown))
        text = "\n".join(parts) if parts else "(no stored opinions/interests/relationship notes yet)"
        return local_mark.with_note(text, kept + opinions.kept + notes.kept, "personal note", "personal notes")


def _tag(row) -> str:
    return rules.kind_of(row) + (", set by the operator" if row.get("by") == rules.OWNER else "")


def _now():
    return datetime.now().isoformat()


def _within_a_day(at, now) -> bool:
    try:
        return now - datetime.fromisoformat(at) < timedelta(days=1)
    except (TypeError, ValueError):
        return False


def _active_legacy_goal(state, title):
    return next((row for row in state["goals"] if isinstance(row, dict)
                 and row.get("goal") == title and row.get("status") == "active"), None)


_identity_states: dict[str, IdentityState] = {}
active_character_id: contextvars.ContextVar[str] = contextvars.ContextVar("active_character_id", default="sarah")
# Set by trusted local/Discord frontends, never by model-supplied arguments.
active_person_id: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("active_person_id", default=None)


OWNER_PERSON_ID = "local:operator"


def of_someone_else(person_id) -> bool:
    """A record the owner's own views and other callers must not show: it is a third person's."""
    return person_id not in (None, OWNER_PERSON_ID)


def get_identity_state(character_id: str = "sarah") -> IdentityState:
    return character_store(_identity_states, IdentityState, character_id)


def _clear_identity_state_cache():
    _identity_states.clear()


identity_state = get_identity_state("sarah")
