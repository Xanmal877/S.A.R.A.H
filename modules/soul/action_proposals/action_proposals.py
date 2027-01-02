"""
Persistent, versioned, per-character action-proposal store.

The autonomous runtime is observe/suggest only. When the runtime *or* an
interactive caller wants to perform a non-observe operation that the policy
categorizes as approval-required (shell, packages, services, containers, git
mutation, remote shell/files, browser mutation, media control, clipboard
write, identity/memory/profile/fact/goal writes, ...), it must first surface an
explicit proposal for the operator to review and approve. Only an approved,
unexpired proposal for the exact same tool+args, owned by the current
character, may be executed - and doing so consumes it atomically so a proposal
(and therefore an operator consent decision) can never authorize the operation
twice.

Each proposal lives under
~/.sarah/state/{character_id}/action_proposals.json (honoring SARAH_STATE_DIR
via modules.memory.json_file_store.state_dir), is versioned so a later phase
can migrate without misreading old files, and keeps an append-only audit
`history` for every status/content change.

Proposal layout (a sibling of goals.json / identity_state.json):

  {
    "version": 1,
    "proposals": {
      "<proposal_id>": {
        "id": "proposal-...",            # stable id (tools reference by this)
        "person_id": str|None,           # optional caller/person binding (None=character-general)
        "goal_id": str|None,             # optional link to an explicit goal
        "tool": str,                     # exact tool name to run
        "args": { ... },                 # sanitized (pure-JSON) args to match
        "rationale": str,                # why this action is needed
        "evidence": str,                 # what was inspected to justify it
        "risk_category": one of readonly|ordinary|approval_required
        "status": proposed|approved|rejected|expired|executed|failed
        "created_at": str, "expires_at": str,
        "decision": str|None,            # operator decision text on approve/reject
        "actor": str|None,               # who approved/rejected (operator id)
        "outcome": str,                  # execution result / failure note
        "expectation": dict|None,        # from checked runs (experience/lessons.py); absent in old files
        "rehearsal": dict|None,          # approval-required only (rehearsal.py); absent in old files
        "history": [{ at, action, field?, old?, new?, note?, actor? }]  # append-only audit
      }
    }
  }

Unknown versions fail closed without overwriting the file.

The store is character-scoped: a proposal a character writes is isolated from
every other character's proposals, and the orchestrator's approval-gate only
ever looks in the current character's store, so an approved proposal can never
authorize work for a *different* character (person/character isolation is
inherent in the store keying).

Within a character's store, an optional `person_id` binds a proposal to a
specific caller (e.g. "discord:{author}", "local:operator"). A bound
active_person_id (from the trusted application boundary) can only operate on
proposals whose person_id matches (or, for access, whose person_id is None -
character-general proposals remain accessible to any bound caller). The
execution gate refuses a proposal whose person_id disagrees with the bound
caller. When no caller is bound, a proposal's person_id is advisory metadata.

Args are stored as pure JSON so the execution path can compare the requested
tool+args for an *exact* match, but model-visible rendering (list_pending etc.)
omits raw args to avoid leaking potentially-sensitive argument values into
model text.
"""

import json
import logging
import os
import re
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta

from modules import audit_log
from modules.memory.json_file_store import character_store, locked_json, state_dir, write_json_atomic
from modules.memory import local_mark
from modules.redaction import redact
from modules.soul.identity_state.identity_state import active_character_id
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, active_person_id
from modules.watchdog import _process_identity

logger = logging.getLogger("ActionProposalStore")

# Schema version for an action_proposals file. Bump + add a migration (don't
# silently rewrite) if the on-disk shape ever changes.
PROPOSALS_VERSION = 1

# Proposal lifecycle states.
PROPOSAL_STATUSES = ("proposed", "approved", "rejected", "expired", "executed", "failed")
# Statuses that are still awaiting an operator decision.
PENDING_STATUSES = ("proposed", "approved")
FORGOTTEN = "[forgotten]"

# Risk categories assigned by the tool classification table (see
# get_risk_category below).
RISK_READONLY = "readonly"
RISK_ORDINARY = "ordinary"
RISK_APPROVAL_REQUIRED = "approval_required"
RISK_CATEGORIES = (RISK_READONLY, RISK_ORDINARY, RISK_APPROVAL_REQUIRED)

# Default proposal lifetime before it expires and can no longer be executed.
DEFAULT_TTL_SECONDS = 86400  # 24h

# Bound for list_pending / listing results.
PROPOSAL_LIST_LIMIT = 50

# A short, stable, opaque id for a proposal (per-character store, so ids never
# need to be globally unique across characters).
PROPOSAL_ID_RE = re.compile(r"^proposal-[0-9a-f]{8}$")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _new_proposal_id() -> str:
    return f"proposal-{uuid.uuid4().hex[:8]}"


def _coerce_iso(value):
    """Return the given ISO timestamp string (or None) - used for expiry math
    without importing timezone semantics into every caller."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def _finished_before(entry, cutoff: str) -> bool:
    """Nothing can still happen to it, and its last change is older than cutoff."""
    status = entry.get("status")
    done = status in ("rejected", "expired", "failed") or (
        status == "executed" and bool(entry.get("outcome_recorded_at") or entry.get("outcome")))
    changes = [entry.get("created_at") or ""] + [h.get("at") or "" for h in entry.get("history") or []]
    return done and max(changes) < cutoff


def _interrupted(entry) -> bool:
    """Spent, but its process ended before recording what happened."""
    if entry.get("status") != "executed" or entry.get("outcome_recorded_at") or entry.get("outcome"):
        return False
    runner = entry.get("runner")
    try:
        return not runner or _process_identity(runner["pid"]) != runner
    except (OSError, ValueError, IndexError):
        return True


def _sanitize_args(args) -> dict:
    """Return a pure-JSON-safe copy of the request args.

    Tool arguments arrive as a JSON string from the model. This parses them
    into a nested dict/list/scalar structure that round-trips through JSON and
    can be compared for an *exact* match at execution time. Anything that is
    not JSON-serializable is coerced to a string rather than silently dropped,
    so the stored representation stays complete but safe.
    """
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (json.JSONDecodeError, TypeError):
            args = {"raw": args}

    def _clean(value):
        if isinstance(value, dict):
            return {str(k): _clean(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_clean(v) for v in value]
        if isinstance(value, bool) or value is None or isinstance(value, (int, float, str)):
            return value
        return str(value)

    cleaned = _clean(args)
    return cleaned if isinstance(cleaned, dict) else {"value": cleaned}


# ── tool risk classification ─────────────────────────────────────────────
# Read-only / observe tools: purely informational, never require approval even
# under a non-observe interactive request. A superset conceptually of the
# orchestrator's observe allowlist, but used for the *non-observe* approval
# gate (observe-only is stricter and governed separately).
READONLY_TOOLS = {
    "get_system_info", "check_machine", "search_packages", "service_status", "list_failed_services",
    "list_containers", "list_images", "container_logs",
    "list_media_players", "media_status", "get_clipboard", "list_windows",
    "git_status", "git_log", "git_diff", "get_recent_logs", "get_recent_changes",
    "browser_read_page", "browser_accessibility_tree", "browser_network_log",
    "retrieve_episodes", "get_memory_summary", "retrieve_facts",
    "get_semantic_fact_summary", "get_person_profile", "list_person_profiles",
    "list_active_goals", "retrieve_memory", "get_opinion", "get_identity_summary",
    # only inside folders the operator shared
    "find_files", "search_files", "read_shared_file",
    "list_inbox",
    "list_projects", "project_status",
    "describe_skill",
    # one fixed address; what may leave is checked in modules/web/leaves.py
    "look_up",
    "worker_status", "worker_report",
}

# Tools that MUST carry an operator-approved proposal before execution. This is
# the code-enforced classification: shell, packages, services, containers, git
# mutation, remote shell/files, browser mutation, media control, clipboard
# write, and identity/memory/profile/fact/goal writes.
APPROVAL_REQUIRED_TOOLS = {
    # shell
    "run_command", "shell",
    # packages
    "install_package", "remove_package", "update_system",
    # services
    "start_service", "stop_service", "restart_service",
    # containers
    "start_container", "stop_container", "restart_container",
    # git mutation
    "git_pull", "git_commit",
    # remote shell / remote files
    "run_remote_command", "push_file_to_peer", "pull_file_from_peer",
    # browser mutation
    "browser_navigate", "browser_click", "browser_type", "browser_screenshot",
    "browser_clear_network_log", "browser_start_trace", "browser_stop_trace",
    # media control
    "media_play_pause", "media_next", "media_previous",
    # clipboard write
    "set_clipboard",
    # a recursive listing of a path the model chose, saved as a snapshot
    "diff_directory",
    # identity / memory / profile / fact / goal writes
    "add_relationship_note",
    "add_goal", "complete_goal",
    "store_memory", "record_change",
    "record_episode", "consolidate_episode", "add_semantic_fact",
    "retract_semantic_fact",
    "upsert_person_profile", "set_person_preference",
    "set_person_consent_boundary", "add_person_relationship_note",
    "create_goal", "update_goal", "mark_goal_active", "mark_goal_blocked",
    "request_goal_approval", "complete_goal_explicit", "abandon_goal",
    # her hands in the folders shared for writing (#187)
    "write_new_file", "move_shared_file", "bin_shared_file", "undo_file_change",
    # runs a program he configured; his plain ask for an unchanging one is enough (#188)
    "start_worker",
}


# Non-destructive tools that may run without a proposal. A tool in none of the
# three tables needs approval, so a new registration is gated until classified.
ORDINARY_TOOLS = {
    "send_notification", "speak", "avatar_move_to", "avatar_say", "avatar_play",
    "check_new_downloads", "propose_action", "list_pending_actions",
    "tool_dispatch_check",
    # The talker's own inbox; both refuse without a caller.
    "add_inbox_item", "complete_inbox_item",
    # The owner's own sentence, found and checked by the runtime (#125).
    "remember_said",
    # stopping is always allowed
    "stop_worker",
}


def get_risk_category(tool_name: str) -> str:
    """Return the risk category for a tool name.

    approval_required means the orchestrator will refuse to run it (even on a
    non-observe interactive request) without a valid operator-approved proposal.
    readonly tools / ordinary non-destructive tools run normally without a
    proposal under a non-observe request. Unclassified tools are approval_required.
    The observe_only autonomous policy is stricter and handled separately in the
    orchestrator.
    """
    if tool_name in READONLY_TOOLS:
        return RISK_READONLY
    if tool_name in ORDINARY_TOOLS:
        return RISK_ORDINARY
    return RISK_APPROVAL_REQUIRED


def _new_proposal_entry(tool: str, args, rationale: str, evidence: str, goal_id: str,
                        resolved_person: str, ttl_seconds: int) -> dict:
    risk = get_risk_category(tool)
    try:
        ttl = max(60, int(ttl_seconds))
    except (TypeError, ValueError):
        ttl = DEFAULT_TTL_SECONDS
    pid = _new_proposal_id()
    now = _now_iso()
    created_dt = datetime.fromisoformat(now)
    expires_at = (created_dt + timedelta(seconds=ttl)).isoformat(timespec="microseconds")
    entry = {
        "id": pid,
        "person_id": resolved_person or None,
        "goal_id": goal_id or None,
        "tool": tool,
        "args": _sanitize_args(args),
        "rationale": redact(rationale or ""),
        "evidence": redact(evidence or ""),
        "risk_category": risk,
        "status": "proposed",
        "created_at": now,
        "expires_at": expires_at,
        "decision": None,
        "actor": None,
        "outcome": "",
        "expectation": None,
        "history": [{
            "at": now,
            "action": "propose",
            "new": {
                "tool": tool,
                "risk_category": risk,
                "goal_id": goal_id or None,
                "person_id": resolved_person or None,
            },
            "actor": "model",
        }],
    }
    return local_mark.mark(entry)


def _forecast(character_id: str, tool: str, args: dict):
    """What checked runs say about this one. It informs the reader and decides nothing."""
    try:
        from modules.soul.experience import lessons
        return lessons.forecast(character_id, tool, args)
    except Exception as e:  # noqa: BLE001 - a proposal is filed with or without experience
        logger.warning("Could not read lessons: %s", e)
        return None


def _rehearse(tool: str, args: dict):
    """Read what the action would meet. A proposal is filed with or without it."""
    try:
        from modules.soul.action_proposals import rehearsal
        return rehearsal.look(tool, args)
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not rehearse: %s", e)
        return None


def _weigh(character_id: str, tool: str, entry: dict) -> None:
    """Add each compared option's track record on this target."""
    try:
        if rows := (entry["rehearsal"] or {}).get("compared"):
            from modules.soul.action_proposals import alternatives
            alternatives.weigh(character_id, entry["args"], tool, rows)
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not read the track record: %s", e)


class ActionProposalStore:
    """Persistent, versioned action-proposal store for a single character.

    Layout:
      { "version": 1,
        "proposals": { "<proposal_id>": { ...proposal... } } }

    All clients refresh under the same lock before checking or changing a grant.
    """

    def __init__(self, character_id: str = "sarah", storage_path: str = None):
        self.character_id = character_id
        self.storage_path = storage_path or os.path.join(
            state_dir(character_id), "action_proposals.json"
        )
        self.storage_path = os.path.abspath(os.path.expanduser(self.storage_path))
        self._proposals = {}

    @contextmanager
    def _transaction(self):
        with locked_json(self.storage_path):
            self._proposals = self._read()
            expired = [pid for pid, entry in self._proposals.items() if self._expire_if_needed_locked(entry)]
            if expired:
                self._save()
                for pid in expired:
                    audit_log.note("proposal.expired", pid, actor="runtime")
            yield

    def _read(self) -> dict:
        try:
            with open(self.storage_path, encoding="utf-8") as stream:
                saved = json.load(stream)
        except FileNotFoundError:
            return {}
        if (not isinstance(saved, dict) or type(saved.get("version")) is not int
                or saved["version"] != PROPOSALS_VERSION or not isinstance(saved.get("proposals"), dict)):
            raise ValueError("Unsupported action proposal store; refusing to overwrite")
        return saved["proposals"]

    def peek(self) -> list:
        """Every proposal as saved, without locking, creating or saving anything."""
        return list(self._read().values())

    def peek_counts(self) -> tuple[int, int, int]:
        """(proposed, approved, interrupted) without locking, creating or saving anything."""
        entries = list(self._read().values())
        for entry in entries:
            self._expire_if_needed_locked(entry)
        statuses = [entry["status"] for entry in entries]
        return statuses.count("proposed"), statuses.count("approved"), sum(map(_interrupted, entries))

    def _save(self):
        write_json_atomic(self.storage_path, {"version": PROPOSALS_VERSION, "proposals": self._proposals})

    # ── lifecycle ────────────────────────────────────────────────────
    def propose(self, tool: str, args, *, rationale: str = "", evidence: str = "",
                risk_category: str = None, goal_id: str = None, person_id: str = None,
                ttl_seconds: int = DEFAULT_TTL_SECONDS, rehearsed: dict = None) -> "Optional[str]":
        """Create a new proposal in 'proposed' status and return its stable id
        (or None on invalid input). Storage failures propagate. `args` is sanitized to
        pure JSON. Only the classification table determines risk. `person_id`
        optionally binds the proposal to a specific
        caller; when the trusted application boundary has bound
        active_person_id, the proposal is forced to that caller and a model-supplied
        different person_id is refused."""
        tool = (tool or "").strip()
        if not tool:
            logger.warning("Proposal tool must be non-empty; refusing to create.")
            return None
        # Caller identity boundary: with active_person_id bound (e.g. Discord ->
        # "discord:{author}", CLI/voice -> "local:operator"), the model cannot
        # propose/assign an action for a different person. With no caller bound,
        # the supplied person_id (if any) is stored as advisory metadata.
        active_person = active_person_id.get()
        if active_person is not None and person_id not in (None, active_person):
            logger.warning(
                "Refusing proposal: caller %r cannot bind action to person %r.",
                active_person, person_id,
            )
            return None
        resolved_person = active_person if active_person is not None else person_id
        entry = _new_proposal_entry(tool, args, rationale, evidence, goal_id,
                                    resolved_person, ttl_seconds)
        pid = entry["id"]
        entry["expectation"] = _forecast(self.character_id, tool, entry["args"])
        if entry["risk_category"] == RISK_APPROVAL_REQUIRED:
            entry["rehearsal"] = rehearsed or _rehearse(tool, entry["args"])
            _weigh(self.character_id, tool, entry)
        with self._transaction():
            if pid in self._proposals:
                raise ValueError("Proposal ID already exists")
            self._proposals[pid] = entry
            self._save()
        audit_log.note("proposal.created", pid, audit_log.known_tool(tool))
        return pid

    def get(self, proposal_id: str) -> "Optional[dict]":
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            return dict(entry) if entry is not None else None

    def _person_access_error_locked(self, entry) -> "Optional[str]":
        """Return a refusal reason when the bound caller may not operate on a
        proposal by direct id. A bound caller may access proposals whose
        person_id is None (character-general) or matches them; they may never
        access another person's proposal. Returns None when access is allowed.
        """
        active_person = active_person_id.get()
        if active_person is not None:
            prop_person = entry.get("person_id") if entry is not None else None
            if prop_person not in (None, active_person):
                return "Refused: the current caller cannot access another person's action proposal."
        return None

    def approve(self, proposal_id: str, actor: str = "operator", decision: str = "") -> "Optional[dict]":
        """Approve a 'proposed' proposal so its matching operation may run.
        Appends an approval decision to the audit. Returns the updated proposal
        or None if not found / in a terminal or non-proposed state."""
        project = self._project_of(proposal_id, "proposed")
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            if entry is None:
                return None
            access = self._person_access_error_locked(entry)
            if access is not None:
                logger.warning("Person access refused on approve: %s", access)
                return None
            if entry["status"] != "proposed":
                return None
            old = entry["status"]
            now = _now_iso()
            entry["status"] = "approved"
            entry["decision"] = redact(decision) if decision else None
            entry["actor"] = actor or "operator"
            entry["history"].append({
                "at": now,
                "action": "status",
                "field": "status",
                "old": old,
                "new": "approved",
                "note": entry["decision"],
                "actor": actor or "operator",
            })
            self._save()
            self._remember_locked(entry, project)
            audit_log.note("proposal.approved", proposal_id, actor="operator")
            return dict(entry)

    def reject(self, proposal_id: str, actor: str = "operator", decision: str = "") -> "Optional[dict]":
        """Reject a 'proposed'/'approved' proposal (terminal state; cannot be
        executed). Appends an audit entry."""
        project = self._project_of(proposal_id, *PENDING_STATUSES)
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            if entry is None:
                return None
            access = self._person_access_error_locked(entry)
            if access is not None:
                logger.warning("Person access refused on reject: %s", access)
                return None
            if entry["status"] not in PENDING_STATUSES:
                return None
            old = entry["status"]
            now = _now_iso()
            entry["character_id"] = self.character_id
            entry["status"] = "rejected"
            entry["decision"] = redact(decision) if decision else None
            entry["actor"] = actor or "operator"
            entry["history"].append({
                "at": now,
                "action": "status",
                "field": "status",
                "old": old,
                "new": "rejected",
                "note": entry["decision"],
                "actor": actor or "operator",
            })
            self._save()
            self._remember_locked(entry, project)
            audit_log.note("proposal.rejected", proposal_id, actor="operator")
            return dict(entry)

    def _visible_to_active_person(self, entry) -> bool:
        """True when the bound caller (active_person_id) is allowed to see a
        proposal. A bound caller may see proposals whose person_id is None
        (character-general) or matches them; with no caller bound, all proposals
        are visible. Used to scope list/list_pending to the active caller."""
        active_person = active_person_id.get()
        if active_person is None:
            return True
        prop_person = entry.get("person_id")
        return prop_person in (None, active_person)

    def list_pending(self, limit: int = PROPOSAL_LIST_LIMIT) -> list:
        """List proposals still awaiting an operator decision (proposed or
        approved), oldest first. Read-only, bounded, and scoped to the bound
        caller when active_person_id is set."""
        with self._transaction():
            pending = []
            for entry in self._proposals.values():
                if entry["status"] not in ("proposed", "approved"):
                    continue
                if not self._visible_to_active_person(entry):
                    continue
                pending.append(dict(entry))
        pending.sort(key=lambda p: p.get("created_at", ""))
        return pending[:limit]

    def list(self, status: str = None, limit: int = PROPOSAL_LIST_LIMIT) -> list:
        """List proposals optionally filtered by exact status, newest first.
        Scoped to the bound caller when active_person_id is set."""
        with self._transaction():
            result = []
            for entry in self._proposals.values():
                if status and entry.get("status") != status:
                    continue
                if not self._visible_to_active_person(entry):
                    continue
                result.append(dict(entry))
        result.sort(key=lambda p: p.get("created_at", ""), reverse=True)
        return result[:limit]

    # ── consumption / outcome (single-use gate) ──────────────────────
    def validate_and_consume(self, proposal_id: str, tool: str, args) -> "Optional[dict]":
        """Validate that a proposal is (a) present in THIS character's store,
        (b) approved, (c) not expired, and (d) matches the requested tool+args
        exactly - and if so atomically consume it (mark executed) so it can
        never be used again.

        Returns the (consumed) proposal entry on success, or a dict
        {"error": msg} on refusal. The error is a clear, operator-facing
        refusal message so the orchestrator can report exactly why an action
        was refused.
        """
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            refusal = self._grant_refusal_locked(proposal_id, entry)
            if refusal is None:
                refusal = self._match_refusal_locked(proposal_id, entry, tool, args)
            if refusal is not None:
                return refusal
            return self._consume_locked(entry)

    def _grant_refusal_locked(self, proposal_id: str, entry) -> "Optional[dict]":
        """Refusal when there is no approved grant this caller may use."""
        if entry is None:
            # Store is character-scoped, so a proposal from another
            # character simply does not exist here - inherent isolation.
            return {"error": (
                f"Approval required: proposal '{proposal_id}' was not found or "
                f"does not belong to the current character. Request an operator "
                f"approval (propose_action) and submit the approved proposal id."
            )}
        access = self._person_access_error_locked(entry)
        if access is not None:
            return {"error": (
                f"Approval required: proposal '{proposal_id}' belongs to a "
                "different caller. The current caller cannot consume another "
                "person's action proposal."
            )}
        if entry["status"] == "expired":
            return {"error":
                    f"Approval required: proposal '{proposal_id}' has expired "
                    "before execution. Propose it again for operator approval."}
        if entry["status"] != "approved":
            from_state = entry["status"]
            return {"error": (
                f"Approval required: proposal '{proposal_id}' is '{from_state}' "
                "and has not been approved by the operator."
            )}
        return self._paused_goal_refusal(proposal_id, entry.get("goal_id"))

    def _paused_goal_refusal(self, proposal_id: str, goal_id: str) -> "Optional[dict]":
        """An approval for a paused goal waits, unspent, until the goal is resumed; one for a
        dropped goal is void."""
        if not goal_id:
            return None
        from modules.soul.goals import get_goal_store
        try:
            goal = get_goal_store(self.character_id).get_goal(goal_id) or {}
        except (OSError, ValueError):
            return {"error": f"Refused: could not check whether goal {goal_id} is paused."}
        if goal.get("status") == "abandoned":
            return {"error": f"Refused: proposal '{proposal_id}' is for goal {goal_id}, which was dropped. "
                             "Propose it again if it is still wanted."}
        if not goal.get("paused") or goal.get("status") == "completed":
            return None
        return {"error": (
            f"Refused: proposal '{proposal_id}' is for goal {goal_id}, which the operator paused. "
            f"Run `sarah_ctl.py goals resume {goal_id}` first; the approval is still unused."
        )}

    def _what_was_approved(self, proposal_id: str, entry) -> str:
        """The exact arguments, for the one who may see them: a guess is refused, never adjusted."""
        person = active_person_id.get()
        if person not in (None, OWNER_PERSON_ID, entry.get("person_id")) or not local_mark.visible([entry]):
            return (f"It is still unused: the operator can run it with sarah_ctl.py run {proposal_id}; "
                    "do not propose it again.")
        return (f"It is still unused. To run what was approved, call {entry['tool']} with exactly these args and "
                f"this proposal_id; do not propose it again: {json.dumps(entry['args'], ensure_ascii=False)}")

    def _match_refusal_locked(self, proposal_id: str, entry, tool: str, args) -> "Optional[dict]":
        """Refusal when the approved grant does not cover exactly this request,
        or the same action was interrupted earlier."""
        if entry["tool"] != tool:
            return {"error": (
                f"Approval required: proposal '{proposal_id}' approves tool "
                f"'{entry['tool']}', not '{tool}'. The approved proposal is "
                "exact to the requested tool. " + self._what_was_approved(proposal_id, entry)
            )}
        expected = json.dumps(entry["args"], sort_keys=True, allow_nan=False)
        if expected != json.dumps(_sanitize_args(args), sort_keys=True, allow_nan=False):
            return {"error": (
                f"Approval required: proposal '{proposal_id}' approves a "
                "specific set of arguments that does not match this request. "
                "The approved proposal is exact to the requested args. " + self._what_was_approved(proposal_id, entry)
            )}
        for other in self._proposals.values():
            if (_interrupted(other) and other["tool"] == tool
                    and json.dumps(other["args"], sort_keys=True, allow_nan=False) == expected):
                return {"error": (
                    f"Refused: the same action was interrupted as '{other['id']}' and may already have "
                    "taken effect. The operator must check it and resolve that proposal first."
                )}
        return None

    def _consume_locked(self, entry) -> dict:
        if not audit_log.note("proposal.started", entry["id"], audit_log.known_tool(entry["tool"])):
            return {"error": "Refused: the audit log could not be written, so nothing was run; "
                             "the approval is still unused."}
        # Atomically consume: mark executed before handing back.
        entry["runner"] = _process_identity(os.getpid())
        old = entry["status"]
        now = _now_iso()
        entry["status"] = "executed"
        entry["history"].append({
            "at": now,
            "action": "status",
            "field": "status",
            "old": old,
            "new": "executed",
            "note": "proposal consumed - authorizes exactly one execution",
        })
        self._save()
        self._remember_locked(entry)
        return dict(entry)

    def _remember_locked(self, entry, project: dict = None) -> None:
        """The proposal's one searchable memory, after the change is saved."""
        try:
            from modules.soul.action_proposals import moments

            if moments.write(self.character_id, entry, project, source_kind="tool_evidence"):
                self._save()
        except Exception as e:  # noqa: BLE001 - a decision stands with or without its memory
            logger.warning("Could not remember the action: %s", type(e).__name__)

    def list_interrupted(self) -> list:
        """Spent proposals whose real-world outcome nobody recorded."""
        with self._transaction():
            return [dict(entry, status="interrupted, outcome unknown") for entry in self._proposals.values()
                    if _interrupted(entry) and self._visible_to_active_person(entry)]

    def release(self, proposal_id: str, running: bool = False) -> None:
        """This process stopped waiting for a spent action without learning its outcome.
        `running`: what it started may still go on inside this process."""
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            if entry is not None and entry.pop("runner", None):
                if running:
                    entry["may_still_run"] = _process_identity(os.getpid())
                self._save()

    def looked(self, proposal_id: str, look_at: str) -> None:
        """Its check could not tell: what he can look at stays on it."""
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            if entry is not None and entry.get("look") != look_at:
                entry["look"] = look_at
                self._save()

    def resolve(self, proposal_id: str, success: bool, note: str = "", actor: str = "operator",
                verification: str = None, found: str = None) -> "Optional[dict]":
        """Record what the operator or a check found out about an interrupted action. Never runs it."""
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            if entry is None or not _interrupted(entry) or self._person_access_error_locked(entry):
                return None
            entry["history"].append({"at": _now_iso(), "action": "resolve", "note": redact(note) if note else None,
                                     "actor": actor})
            if found:
                entry["found"] = found
            self._save()
        verdict = "succeeded" if success else "failed"
        return self.record_outcome(proposal_id, f"Interrupted; {actor} confirmed it {verdict}. {note}".strip(),
                                   success, verification)

    def record_outcome(self, proposal_id: str, result: str, success: bool,
                       verification: str = None) -> "Optional[dict]":
        """Record the outcome of a consumed/executed proposal. On failure (the
        tool errored), the proposal transitions to 'failed'; on success it stays
        'executed' with the outcome string attached. Links outcome to the
        proposal's goal and an episodic event without embedding raw args.
        `verification` is what a check of the effect found, if it could tell."""
        project = self._project_of(proposal_id, "executed")  # a folder walk: not under the file lock
        with self._transaction():
            entry = self._proposals.get(proposal_id)
            if (not entry or entry.get("status") != "executed"
                    or entry.get("outcome_recorded_at") or entry.get("outcome")
                    or self._person_access_error_locked(entry)):
                return None
            now = _now_iso()
            entry["character_id"] = self.character_id
            entry["outcome_recorded_at"] = now
            entry["outcome"] = redact(str(result or ""))[:4000]
            entry.update(project)
            if success and verification in ("confirmed", "contradicted"):
                entry["verification"] = verification
            if not success:
                old = entry["status"]
                entry["status"] = "failed"
                entry["history"].append({
                    "at": now,
                    "action": "status",
                    "field": "status",
                    "old": old,
                    "new": "failed",
                    "note": "execution failed",
                })
            self._save()
            self._remember_locked(entry)
            audit_log.note("proposal.finished", proposal_id, f"{'succeeded' if success else 'failed'}, "
                           f"check: {entry.get('verification') or 'none'}")
            link = dict(entry)
        self._link_outcome(link)
        return link

    def _project_of(self, proposal_id: str, *statuses) -> dict:
        entry = self.get(proposal_id)
        if not entry or entry.get("status") not in statuses:
            return {}
        from modules.soul.action_proposals import outcome_project

        return outcome_project.of(self.character_id, entry)

    def _expire_if_needed_locked(self, entry):
        if entry["status"] not in ("proposed", "approved"):
            return
        expires = _coerce_iso(entry.get("expires_at"))
        if expires is None or datetime.now(expires.tzinfo) >= expires:
            old = entry["status"]
            entry["status"] = "expired"
            entry["history"].append({
                "at": _now_iso(),
                "action": "status",
                "field": "status",
                "old": old,
                "new": "expired",
                "note": "proposal expired before approval/execution",
            })
            return True

    def remove_finished(self, cutoff: str, *, apply: bool = True) -> int:
        """Operator and the daemon's retention only: drop finished proposals last changed before `cutoff`.
        Pending, approved, running and interrupted ones always stay. With
        apply=False only count them, without locking or saving."""
        if not apply:
            entries = list(self._read().values())
            for entry in entries:
                self._expire_if_needed_locked(entry)
            return sum(_finished_before(entry, cutoff) for entry in entries)
        with self._transaction():
            old = [pid for pid, entry in self._proposals.items() if _finished_before(entry, cutoff)]
            for pid in old:
                del self._proposals[pid]
            if old:
                self._save()
        return len(old)

    def erase_quotes(self, quoted) -> int:
        """Operator forgot a memory: blank every text that `quoted` picks, and
        reject a pending proposal that carried it so it can never run. Returns
        how many proposals changed."""
        def scrub(value):
            if isinstance(value, dict):
                return {key: scrub(item) for key, item in value.items()}
            if isinstance(value, list):
                return [scrub(item) for item in value]
            return FORGOTTEN if quoted(value) else value

        changed = 0
        with self._transaction():
            for entry in self._proposals.values():
                fields = ("args", "rationale", "evidence", "outcome", "decision", "history", "project")
                clean = {field: scrub(entry.get(field)) for field in fields}
                if all(clean[field] == entry.get(field) for field in fields):
                    continue
                if clean["args"] != entry.get("args"):
                    entry.pop("rehearsal", None)  # it describes the target the arguments named
                entry.update({field: clean[field] for field in fields if field in entry})
                remembered = "moment" in entry
                if entry["status"] in PENDING_STATUSES:
                    entry["history"].append({
                        "at": _now_iso(), "action": "status", "field": "status", "old": entry["status"],
                        "new": "rejected", "note": "it quoted a memory the operator forgot", "actor": "operator",
                    })
                    entry["status"] = "rejected"
                    audit_log.note("proposal.rejected", entry["id"], "memory forgotten", "operator")
                if remembered:  # its words come from the arguments and the project just blanked
                    self._remember_locked(entry)
                changed += 1
            if changed:
                self._save()
        return changed

    def _link_outcome(self, proposal: dict):
        goal_id = proposal.get("goal_id")
        if not goal_id or "moment" not in proposal:
            return
        try:
            from modules.soul.goals import get_goal_store
            goals = get_goal_store(self.character_id)
            goal = goals.get_goal(goal_id)
            person = proposal.get("person_id")
            if not goal or goal.get("person_id") not in (None, person):
                return
            goals.update_goal(
                goal_id, append_episode_id=proposal["moment"], episode_person_id=person,
                audit_actor="action_proposals",
            )
        except Exception as e:
            logger.warning("Could not link proposal outcome to goal/episode: %s", e)

    # ── serialization ────────────────────────────────────────────────
    def to_dict(self) -> dict:
        with self._transaction():
            return {"version": PROPOSALS_VERSION, "proposals": self._proposals}

    def count(self, status: str = None) -> int:
        with self._transaction():
            if status:
                return sum(1 for p in self._proposals.values() if p.get("status") == status)
            return len(self._proposals)


# ── per-character registry + contextvar resolution (same as identity/goals) ──
_proposal_stores: dict[str, "ActionProposalStore"] = {}


def get_action_proposal_store(character_id: str = "sarah") -> "ActionProposalStore":
    """Look up (or lazily create) the action-proposal store for a character."""
    return character_store(_proposal_stores, ActionProposalStore, character_id)


def _active_store() -> "ActionProposalStore":
    """Resolve the store for whichever character's tool-call loop is running."""
    return get_action_proposal_store(active_character_id.get())


def _clear_action_proposal_store_cache():
    _proposal_stores.clear()


# ── model-visible rendering ─────────────────────────────────────────────
def _render_proposal(proposal: dict, expected: bool = False) -> str:
    """A single model-visible proposal line. Raw args are intentionally NOT
    shown (they can carry sensitive command/file/payload values); the proposal
    references them by stable id only, and exact args are validated at
    execution time."""
    pid = proposal.get("id")
    head = f"{pid} [{proposal.get('risk_category')}] {proposal.get('tool')}" if pid \
        else f"[{proposal.get('risk_category')}] {proposal.get('tool')}"
    parts = [head, proposal.get("status", "")]
    parts += _experience_notes(proposal, expected)
    parts += _rehearsed_notes(proposal)
    if proposal.get("goal_id"):
        parts.append(f"goal {proposal['goal_id']}")
    if proposal.get("rationale"):
        parts.append(f"- {proposal['rationale']}")
    if proposal.get("decision"):
        parts.append(f"decision: {proposal['decision']}")
    return "- " + " ".join(" · ".join(map(str, parts)).split())


def _experience_notes(proposal: dict, expected: bool) -> list:
    """Fixed words; the expectation is for the operator's list, a repeated failure for everyone."""
    from modules.soul.experience import lessons

    found = proposal.get("expectation")
    notes = [lessons.describe(found)] if expected and "expectation" in proposal else []
    if isinstance(found, dict) and found.get("failing"):
        notes.append(lessons.FAILING_NOTE)
    if proposal.get("look") and str(proposal.get("status")).startswith("interrupted"):
        notes.append(f"cannot tell whether it happened, look at {proposal['look']}")
    return notes


def _rehearsed_notes(proposal: dict) -> list:
    if proposal.get("status") not in PENDING_STATUSES or not proposal.get("rehearsal"):
        return []
    from modules.soul.action_proposals import rehearsal

    return [rehearsal.line(proposal)]


def render_proposals(proposals: list, expected: bool = False) -> str:
    """Concise, bounded, model-visible rendering of proposals (no raw args)."""
    shown = local_mark.visible(proposals)
    text = "\n".join(_render_proposal(p, expected) + local_mark.label(p) for p in shown)
    return local_mark.with_note(text, shown.kept, "pending proposal", "pending proposals")
