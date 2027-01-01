"""
Versioned, per-character persistent goal lifecycle.

A character (Sarah, Tama, Saki, ...) maintains an explicit, persistent set of
goals with a full lifecycle - proposed / active / blocked / awaiting_approval /
completed / abandoned - rather than the flat "active/done" list in
identity_state. Each goal lives under
~/.sarah/state/{character_id}/goals.json (honoring SARAH_STATE_DIR via
modules.memory.json_file_store.state_dir), is versioned so a later phase can
migrate without misreading old files, and keeps an append-only audit `history`
for every status/content/priority change instead of silently overwriting.

Goal layout (this is a sibling to identity_state / person_profiles):

  {
    "version": 1,
    "goals": {
      "<goal_id>": {
        "goal_id": "goal-...",            # stable id (tools reference goals by this)
        "title": str,
        "rationale": str,                 # why this goal exists
        "source": str,                   # provenance (who/what raised it; free text)
        "priority": int 1..5,            # bounded
        "status": one of proposed|active|blocked|awaiting_approval|completed|abandoned
        "created_at": str, "updated_at": str,
        "next_action": str,               # the concrete next step
        "blockers": [str],                # reasons it is currently blocked
        "completion_outcome": str,        # set when completed
        "person_id": str|None,            # optional; None = character-general
        "linked_episode_ids": [int],      # optional links into episodic memory
        "linked_fact_ids": [int],         # optional links into semantic memory
        "history": [{ at, action, field?, old?, new?, source? }]   # append-only audit
      }
    }
  }

Unknown versions fail closed (raise ValueError) rather than guessing at a shape
the code doesn't understand - same rule as person_profiles.

Model-visible rendering never leaks raw person/linked ids (see render_goals),
but goals are addressed by their stable `goal_id` handle so the tools stay
usable across turns.

The store is character-scoped: a goal a character writes is isolated from every
other character's goals. Person isolation for *callers* (active_person_id) is
enforced at the tool layer (modules/memory/goal_tools.py), not here, mirroring
how person profiles keep the write-authorization decision at the tool boundary.
"""

import json
import re
import logging
import os
import uuid
from datetime import datetime
from typing import Optional

from modules.memory import local_mark
from modules.memory.json_file_store import ALL_PEOPLE, character_store, locked_json, state_dir, write_json_atomic, strings
from modules.soul.goals import seen
from modules.soul.goals import family
from modules.soul.identity_state.identity_state import active_character_id

logger = logging.getLogger("GoalStore")

# Schema version for a goals file. Bump + add a migration (don't silently
# rewrite) if the on-disk shape ever changes.
GOALS_VERSION = 1

# Goal lifecycle states.
GOAL_STATUSES = (
    "proposed", "active", "blocked", "awaiting_approval", "completed", "abandoned",
)
# Statuses that count as "still in play" for the [ACTIVE GOALS] context section
# and list_active_goals() - i.e. everything except the terminal states.
NON_TERMINAL_STATUSES = ("proposed", "active", "blocked", "awaiting_approval")

# Priority is bounded to an int 1..5 (5 = highest). The bounds are enforced on
# write so stored priority always stays within range regardless of caller input.
PRIORITY_MIN = 1
PRIORITY_MAX = 5
PRIORITY_DEFAULT = 3

OPTIONAL_FIELDS = ("origin", "template", "desired_outcome", "deadline", "paused", "paused_at",
                   "checkpoint", "local_only", "cause",
                   "question", "steps", "worth", "word")

# Whose goals she works on by herself: general ones and the owner's. Nobody else's enter a round.
UNATTENDED = (None, "local:operator")

# Bound for context / model-visible goal recall.
ACTIVE_GOALS_LIMIT = 6


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _clamp_priority(value, default: int = PRIORITY_DEFAULT) -> int:
    try:
        v = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(PRIORITY_MIN, min(PRIORITY_MAX, v))


def _new_goal_id() -> str:
    """A short, stable, opaque id for a goal. Collision-resistant enough for a
    per-character store (8 hex chars); the store is per-character so ids never
    need to be globally unique across characters."""
    return f"goal-{uuid.uuid4().hex[:8]}"


_STEP_TYPES = {"id": int, "text": str, "state": str, "after": list, "failures": int, "reason": str}


def _sound_check(check) -> bool:
    return isinstance(check, str) or (isinstance(check, dict) and {"tool", "args", "path", "want", "value"} <= set(check))


def sound_work(goal: dict) -> bool:
    """Whether steps and checkpoint have the types their readers expect; both may be absent."""
    rows, checkpoint = goal.get("steps", []), goal.get("checkpoint") or {}
    if not (isinstance(rows, list) and isinstance(checkpoint, dict) and isinstance(goal.get("parent", ""), str)
            and all(isinstance(goal.get(key) or {}, dict) for key in ("cause", "question", "worth", "word"))):
        return False
    stopped = checkpoint.get("cancelled")
    if stopped and not (isinstance(stopped, dict) and isinstance(stopped.get("why"), str)
                        and isinstance(stopped.get("next"), str) and isinstance(stopped.get("running"), list)):
        return False
    return all(isinstance(step, dict)
               and all(isinstance(step.get(key), kind) for key, kind in _STEP_TYPES.items())
               and all(type(n) is int for n in step["after"]) and _sound_check(step.get("check"))
               for step in rows)


def _erase_stopped(goal: dict, quoted) -> int:
    """Where a cancelled round was. It may be a shortened copy of a longer text."""
    stopped = (goal.get("checkpoint") or {}).get("cancelled")
    if not stopped:
        return 0
    sources = [goal.get("title"), goal.get("next_action"), *(s["text"] for s in goal.get("steps") or [])]
    if not (quoted(stopped["next"]) or any(quoted(t) and t.startswith(stopped["next"]) for t in sources)):
        return 0
    stopped["next"] = "[forgotten]"
    return 1


def _erase_step(step: dict, quoted) -> int:
    found = 0
    if step["check"] != "owner" and any(map(quoted, strings(step["check"]))):
        step.update(check="owner", reason="")
        found = 1
    for key, blank in (("text", "[forgotten]"), ("reason", "")):
        if quoted(step[key]):
            step[key] = blank
            found += 1
    return found


def _erase_blockers(goal: dict, quoted) -> int:
    found = 0
    for number, blocker in enumerate(goal.get("blockers") or []):
        if quoted(blocker):
            step = re.match(r"needs you at step \d+", blocker)  # step_edits.BLOCKER: still unblockable
            goal["blockers"][number] = f"{step[0]} ([forgotten])" if step else "[forgotten]"
            found += 1
    for entry in goal.get("history") or []:
        for key, value in entry.items():
            if quoted(value):
                entry[key] = "[forgotten]"
                found += 1
    return found


def _erase_notes(goal: dict, quoted) -> int:
    found = _erase_stopped(goal, quoted)  # first: it compares with the texts blanked below
    checkpoint = goal.get("checkpoint") or {}
    if quoted(checkpoint.get("inference")):
        checkpoint["inference"] = ""
        found += 1
    found += sum(_erase_step(step, quoted) for step in goal.get("steps") or [])
    return found + _erase_blockers(goal, quoted)


class GoalStore:
    """Persistent, versioned goal store for a single character.

    Layout:
      { "version": 1,
        "goals": { "<goal_id>": { ...goal... } } }
    """

    def __init__(self, character_id: str = "sarah", storage_path: str = None):
        self.character_id = character_id
        self.storage_path = storage_path or os.path.join(
            state_dir(character_id), "goals.json"
        )
        self.storage_path = os.path.expanduser(self.storage_path)

    def _load(self):
        try:
            with open(self.storage_path, encoding="utf-8") as stream:
                saved = json.load(stream)
        except FileNotFoundError:
            return {}
        if (not isinstance(saved, dict) or type(saved.get("version")) is not int
                or saved["version"] != GOALS_VERSION or not isinstance(saved.get("goals"), dict)):
            raise ValueError("Unsupported or malformed goal store")
        goals = saved["goals"]
        for gid, goal in goals.items():
            if (not isinstance(goal, dict) or goal.get("goal_id") != gid
                    or goal.get("status") not in GOAL_STATUSES or not sound_work(goal)):
                raise ValueError("Invalid goal record")
        return goals

    def _save(self, goals):
        seen.before_save(self._load)
        write_json_atomic(self.storage_path, {"version": GOALS_VERSION, "goals": goals})

    # ── lifecycle ────────────────────────────────────────────────────
    def create_goal(self, title: str, *, rationale: str = "", source: str = "internal",
                    priority: int = PRIORITY_DEFAULT, next_action: str = "",
                    person_id: str = None, blocker: str = None,
                    linked_episode_ids=None, linked_fact_ids=None,
                    status: str = "proposed", **extra) -> Optional[str]:
        """Reuse an exact live request. Never merge different owners or evidence."""
        title = (title or "").strip()
        if not title:
            logger.warning("Goal title must be non-empty; refusing to create.")
            return None
        status = status if status in GOAL_STATUSES else "proposed"
        entry = self._new_entry(title, status, rationale=rationale, source=source,
                                priority=priority, next_action=next_action, person_id=person_id,
                                blocker=blocker, linked_episode_ids=linked_episode_ids,
                                linked_fact_ids=linked_fact_ids, local_only=local_mark.stamp(), **extra)
        with locked_json(self.storage_path):
            goals = self._load()
            if status in NON_TERMINAL_STATUSES:
                existing = self._find_live_duplicate(goals, entry, status)
                if existing is not None:
                    return existing["goal_id"]
            goals[entry["goal_id"]] = entry
            self._save(goals)
            return entry["goal_id"]

    def create_chosen(self, choose) -> Optional[str]:
        """Create what `choose(goals)` asks for, deciding and writing under one lock."""
        with locked_json(self.storage_path):
            goals = self._load()
            fields = choose(family.seen_all(goals))
            if fields is None:
                return None
            entry = self._new_entry(**fields)
            goals[entry["goal_id"]] = entry
            self._save(goals)
            return entry["goal_id"]

    def _new_entry(self, title: str, status: str = "proposed", *, rationale: str = "",
                   source: str = "internal", priority: int = PRIORITY_DEFAULT,
                   next_action: str = "", person_id: str = None, blocker: str = None,
                   linked_episode_ids=None, linked_fact_ids=None, created_at: str = None,
                   **optional) -> dict:
        if optional.keys() - set(OPTIONAL_FIELDS):
            raise TypeError("Unknown goal field(s)")
        created = created_at or _now_iso()
        first = {"title": title, "status": status, "priority": _clamp_priority(priority),
                 "source": source or "internal"}
        return {
            "goal_id": _new_goal_id(),
            "title": title,
            "rationale": rationale or "",
            "source": first["source"],
            "priority": first["priority"],
            "status": status,
            "created_at": created,
            "updated_at": created,
            "next_action": next_action or "",
            "blockers": [blocker] if blocker else [],
            "completion_outcome": "",
            "person_id": person_id or None,
            "linked_episode_ids": [int(i) for i in (linked_episode_ids or []) if i is not None],
            "linked_fact_ids": [int(i) for i in (linked_fact_ids or []) if i is not None],
            "history": [{"at": created, "action": "create", "new": first,
                         "source": first["source"]}],
            # Only set values are stored, so a goal without them looks as it always did.
            **{key: value for key, value in optional.items() if value},
        }

    def set_fields(self, goal_id: str, *, audit_actor: str = None, **optional) -> Optional[dict]:
        """Operator and runtime fields of a live goal; no model tool reaches this."""
        if optional.keys() - set(OPTIONAL_FIELDS):
            raise TypeError("Unknown goal field(s)")
        with locked_json(self.storage_path):
            goals = self._load()
            g = goals.get(goal_id)
            if g is None or g["status"] in ("completed", "abandoned"):
                return None
            g.update(optional)
            if audit_actor:
                g["history"].append({"at": _now_iso(), "action": "set", "new": optional,
                                     "source": audit_actor})
            self._save(goals)
            return dict(g)

    def edit_steps(self, goal_id: str, change, *, audit_actor: str) -> Optional[dict]:
        """`change(goal)` edits goal["steps"] under the lock; None when the goal is gone or ended."""
        with locked_json(self.storage_path):
            goals = self._load()
            g = goals.get(goal_id)
            if g is None or g["status"] in ("completed", "abandoned"):
                return None
            g.setdefault("steps", [])
            change(g)
            now = _now_iso()
            g["updated_at"] = now
            if local_mark.stamp():
                g[local_mark.FIELD] = True
            g["history"].append({"at": now, "action": "steps", "source": audit_actor})
            self._save(goals)
            return dict(g)

    def erase_checkpoints(self, quoted) -> int:
        """Operator forgot a memory: blank her round notes that quote it, ended goals too."""
        with locked_json(self.storage_path):
            goals = self._load()
            found = sum(_erase_notes(goal, quoted) for goal in goals.values())
            if found:
                self._save(goals)
        return found

    def rewrite(self, goal_id: str, change) -> None:
        """Operator forgot something: `change(goal)` edits the record, ended or not."""
        with locked_json(self.storage_path):
            goals = self._load()
            if goal_id not in goals:
                raise ValueError(f"No goal with id '{goal_id}'.")
            change(goals[goal_id])
            self._save(goals)

    def _find_live_duplicate(self, goals: dict, entry: dict, status: str) -> Optional[dict]:
        fields = entry.keys() - {"goal_id", "created_at", "updated_at", "history", "status"}
        for existing in goals.values():
            if existing["status"] not in NON_TERMINAL_STATUSES:
                continue
            history = existing.get("history") or []
            initial = history[0].get("new", {}) if history else {}
            if initial.get("status", existing["status"]) != status:
                continue
            if all(existing.get(key) == entry[key] for key in fields):
                return existing
        return None

    def get_goal(self, goal_id: str) -> Optional[dict]:
        return family.seen(self._load(), goal_id)

    def update_goal(self, goal_id: str, *, title: str = None, rationale: str = None,
                    source: str = None, priority: int = None, next_action: str = None,
                    person_id: str = None, linked_episode_ids=None,
                    linked_fact_ids=None, audit_actor: str = None, append_episode_id: int = None,
                    episode_person_id: str = None) -> Optional[dict]:
        """In-place content update of a live goal. Every changed field is
        appended to the goal's audit history (old -> new) rather than silently
        overwriting. Returns the updated goal (or None if the goal is missing/
        terminal/invalid)."""
        with locked_json(self.storage_path):
            goals = self._load()
            g = goals.get(goal_id)
            if g is None or g["status"] in ("completed", "abandoned"):
                return None
            now = _now_iso()
            changes = self._apply_field_changes(g, title, rationale, source, priority,
                                                next_action, person_id)
            if append_episode_id is not None:
                if g.get("person_id") not in (None, episode_person_id) or linked_episode_ids is not None:
                    return None
                linked_episode_ids = [*g.get("linked_episode_ids", []), append_episode_id]
            self._apply_linked_ids(g, "linked_episode_ids", linked_episode_ids, changes)
            self._apply_linked_ids(g, "linked_fact_ids", linked_fact_ids, changes)
            if not changes:
                return dict(g)
            if local_mark.stamp() and any(key not in ("linked_episode_ids", "linked_fact_ids")
                                          for key, _, _ in changes):
                g[local_mark.FIELD] = True
            g["updated_at"] = now
            g["history"].append({
                "at": now,
                "action": "content",
                "changes": [{"field": key, "old": old, "new": new} for key, old, new in changes],
                "source": audit_actor or g["source"],
            })
            self._save(goals)
            return dict(g)

    def _apply_field_changes(self, g: dict, title, rationale, source, priority,
                             next_action, person_id) -> list:
        """Set each supplied field that differs; return (field, old, new) rows."""
        changes = []
        if title is not None and title.strip() and title.strip() != g["title"]:
            changes.append(("title", g["title"], title.strip()))
            g["title"] = title.strip()
        if rationale is not None and rationale != g["rationale"]:
            changes.append(("rationale", g["rationale"], rationale))
            g["rationale"] = rationale
        if source is not None and source != g["source"]:
            changes.append(("source", g["source"], source))
            g["source"] = source
        if priority is not None:
            newp = _clamp_priority(priority)
            if newp != g["priority"]:
                changes.append(("priority", g["priority"], newp))
                g["priority"] = newp
        if next_action is not None and next_action != g["next_action"]:
            changes.append(("next_action", g["next_action"], next_action))
            g["next_action"] = next_action
        if person_id is not None and person_id != g.get("person_id"):
            changes.append(("person_id", g.get("person_id"), person_id or None))
            g["person_id"] = person_id or None
        return changes

    def _apply_linked_ids(self, g: dict, field: str, ids, changes: list) -> None:
        if ids is not None:
            newids = [int(i) for i in ids if i is not None]
            if newids != g.get(field, []):
                changes.append((field, g.get(field, []), newids))
                g[field] = newids

    # ── status transitions (each appends an audit entry) ─────────────
    def _transition(self, goal_id: str, new_status: str, *, note: str = "",
                    outcome: str = "", audit_actor: str = None,
                    allowed_from: tuple) -> Optional[dict]:
        with locked_json(self.storage_path):
            goals = self._load()
            g = goals.get(goal_id)
            if g is None:
                return None
            if g["status"] in ("completed", "abandoned"):
                return None
            if g["status"] not in allowed_from or (new_status == "completed" and family.has_open(goals, goal_id)):
                return None
            old = g["status"]
            now = _now_iso()
            g["status"] = new_status
            g["updated_at"] = now
            # The runtime's own reasons are fixed words.
            if (note or outcome) and audit_actor not in ("outcome_interpreter", "self") and local_mark.stamp():
                g[local_mark.FIELD] = True
            if note:
                g["blockers"] = (g["blockers"] or []) + [note]
            if new_status == "completed" and outcome:
                g["completion_outcome"] = outcome
            elif new_status == "completed" and not outcome:
                g["completion_outcome"] = g["completion_outcome"] or note or "completed"
            g["history"].append({
                "at": now,
                "action": "status",
                "field": "status",
                "old": old,
                "new": new_status,
                "note": note or None,
                "source": audit_actor or g["source"],
            })
            self._save(goals)
        _note_end(self.character_id, g, audit_actor)
        if new_status in ("completed", "abandoned"):
            family.ended(self, g)
        return dict(g)

    def activate_goal(self, goal_id: str, audit_actor: str = None) -> Optional[dict]:
        """Move a proposed/blocked/awaiting_approval goal to active."""
        return self._transition(goal_id, "active", audit_actor=audit_actor,
                                allowed_from=("proposed", "blocked", "awaiting_approval"))

    def mark_blocked(self, goal_id: str, reason: str, audit_actor: str = None) -> Optional[dict]:
        """Block a live goal, recording the blocker reason (audited)."""
        if not (reason or "").strip():
            reason = "blocked"
        return self._transition(goal_id, "blocked", note=reason.strip(),
                                audit_actor=audit_actor,
                                allowed_from=("proposed", "active", "awaiting_approval"))

    def request_approval(self, goal_id: str, audit_actor: str = None) -> Optional[dict]:
        """Move a proposed/active/blocked goal to awaiting_approval."""
        return self._transition(goal_id, "awaiting_approval", audit_actor=audit_actor,
                                allowed_from=("proposed", "active", "blocked"))

    def complete_goal(self, goal_id: str, outcome: str = "", audit_actor: str = None) -> Optional[dict]:
        """Mark a live goal completed, recording its outcome."""
        return self._transition(goal_id, "completed", outcome=outcome,
                                audit_actor=audit_actor,
                                allowed_from=("proposed", "active", "blocked",
                                              "awaiting_approval"))

    def abandon_goal(self, goal_id: str, reason: str = "", audit_actor: str = None) -> Optional[dict]:
        """Mark a live goal abandoned (note is audited as a blocker reason)."""
        return self._transition(goal_id, "abandoned", note=reason or "abandoned",
                                audit_actor=audit_actor,
                                allowed_from=("proposed", "active", "blocked",
                                              "awaiting_approval"))

    # ── read / query ─────────────────────────────────────────────────
    def _ordered(self):
        # Ordered by priority desc, then oldest-first for ties (creation order).
        return sorted(
            family.seen_all(self._load()).values(),
            key=lambda g: (-g.get("priority", PRIORITY_DEFAULT), g.get("created_at", "")),
        )

    def list_goals(self, *, status: str = None, person_id: str = None,
                   limit: int = None) -> list:
        """Return goal dicts for this character. `status` filters by exact
        status; `person_id` filters to that person's goals ONLY (None person
        goals are character-general and included unless person_id is given
        AND the caller boundary says otherwise - see note below)."""
        if limit is not None:
            limit = max(1, min(int(limit), 100))
        result = []
        for g in self._ordered():
            if status and g["status"] != status:
                continue
            if person_id and g.get("person_id") != person_id:
                continue
            result.append(dict(g))
            if limit is not None and len(result) >= limit:
                break
        return result

    def list_active(self, *, person_id=ALL_PEOPLE, limit: int = ACTIVE_GOALS_LIMIT) -> list:
        """Goals still in play (proposed/active/blocked/awaiting_approval),
        excluding terminal (completed/abandoned) ones. When `person_id` is
        given, results are restricted to that person's goals; None selects only
        general goals. Omitting the filter lists all scopes for local inspection."""
        people = person_id if isinstance(person_id, tuple) else (person_id,)
        result = []
        for g in self._ordered():
            if g["status"] in ("completed", "abandoned"):
                continue
            if person_id is not ALL_PEOPLE and g.get("person_id") not in people:
                continue
            result.append(dict(g))
            if limit is not None and len(result) >= limit:
                break
        return result

    def count(self, status: str = None) -> int:
        goals = self._load()
        if status:
            return sum(1 for g in goals.values() if g.get("status") == status)
        return len(goals)

    # ── serialization ────────────────────────────────────────────────
    def to_dict(self) -> dict:
        return {"version": GOALS_VERSION, "goals": self._load()}


# ── per-character registry + contextvar resolution (same as identity/person) ──
_goal_stores: dict[str, "GoalStore"] = {}


def get_goal_store(character_id: str = "sarah") -> "GoalStore":
    """Look up (or lazily create) the goal store for a character."""
    return character_store(_goal_stores, GoalStore, character_id)


def _active_store() -> "GoalStore":
    """Resolve the store for whichever character's tool-call loop is running."""
    return get_goal_store(active_character_id.get())


def _clear_goal_store_cache():
    _goal_stores.clear()


# ── model-visible rendering ─────────────────────────────────────────────
def _note_end(character_id: str, goal: dict, actor: str) -> None:
    """A goal of a person's that ends is part of the history with them. One the operator
    dropped himself is no broken promise of hers."""
    from modules.soul.person_profiles import relationship

    if goal["status"] == "completed":
        together = ["goal_together"] if goal.get("steps") else []
        relationship.record(character_id, goal.get("person_id"), "promise_kept", *together)
    elif goal["status"] == "abandoned" and actor != "operator":
        relationship.record(character_id, goal.get("person_id"), "promise_broken")


def _person_label(character_id: str, person_id: str) -> str:
    """Human/presentation label for a person, omitting the raw stable id (same
    rule as episodic/semantic/person renders). Uses the display name when a
    profile exists; otherwise emits nothing rather than leaking the raw id."""
    try:
        from modules.soul.person_profiles import get_person_profile_store
    except Exception:  # noqa: BLE001 - profiler store is optional for rendering
        return ""
    profile = get_person_profile_store(character_id).get_profile(person_id)
    if profile is None or local_mark.hidden({local_mark.FIELD: profile.get("name_local_only")}):
        return ""
    return profile.get("display_name") or ""


def is_marked(goal: dict) -> bool:
    return bool(goal.get(local_mark.FIELD) or (goal.get("checkpoint") or {}).get(local_mark.FIELD))


def _kept_goal(goal: dict) -> str:
    """A cloud model may still work on it: the id, the state, none of its words."""
    paused = " · paused by the operator" if goal.get("paused") else ""
    return (f"- {goal.get('goal_id')} [{goal.get('status')}] kept local · "
            f"priority {goal.get('priority', PRIORITY_DEFAULT)}{paused}")


def _render_goal(character_id: str, goal: dict) -> str:
    """A single model-visible goal line.

    The stable goal_id is shown as the tool-reference handle (so the loop can
    mark/complet/abandon it in follow-up calls, exactly like episode '#N' in the
    episodic renderer). Raw *person* ids and raw *linked episode/fact* ids are
    never shown: the person is labeled by display name only (or not at all),
    and links are summarized by count.
    """
    if local_mark.hidden(goal):
        return _kept_goal(goal)
    local_mark.visible([goal], is_marked)
    gid = goal.get("goal_id")
    status = goal.get("status")
    title = goal.get("title")
    head = f"{gid} [{status}] {title}" if gid else f"[{status}] {title}"
    parts = [head, f"priority {goal.get('priority', PRIORITY_DEFAULT)}"]
    if goal.get("rationale"):
        parts.append(f"- {goal['rationale']}")
    pid = goal.get("person_id")
    if pid:
        label = _person_label(character_id, pid)
        if label:
            parts.append(f"about {label}")
    if goal.get("paused"):
        parts.append("paused by the operator")
    if goal.get("parts"):
        parts.append(family.progress(goal).replace("waits for you", "waits for him"))
    if goal.get("next_action"):
        parts.append(f"next: {goal['next_action']}")
    if goal.get("blockers"):
        parts.append(f"blocked by: {'; '.join(goal['blockers'])}")
    if goal.get("completion_outcome"):
        parts.append(f"outcome: {goal['completion_outcome']}")
    line = " · ".join(parts)
    links = []
    if goal.get("linked_episode_ids"):
        links.append(f"{len(goal['linked_episode_ids'])} episode(s)")
    if goal.get("linked_fact_ids"):
        links.append(f"{len(goal['linked_fact_ids'])} fact(s)")
    if links:
        line += f" [linked: {', '.join(links)}]"
    return "- " + line + local_mark.label(goal)


def render_goals(character_id: str, goals: list) -> str:
    """Concise, bounded, model-visible rendering of goals without raw person or
    linked-entity ids."""
    if not goals:
        return ""
    return "\n".join(_render_goal(character_id, g) for g in goals)


def active_goals_summary(character_id: str, *, person_id: str = None,
                         limit: int = ACTIVE_GOALS_LIMIT, for_round: bool = False) -> str:
    """A bounded summary of the store's live (non-terminal) goals for the given
    character/person scope, for the [ACTIVE GOALS] context section."""
    people = UNATTENDED if for_round and person_id is None else person_id
    goals = get_goal_store(character_id).list_active(person_id=people, limit=limit)
    if for_round:  # a goal of her home is done there; listed as work, a model round takes it up
        goals = [g for g in goals if g.get("template") != "home-novelty"]
    return render_goals(character_id, goals)
