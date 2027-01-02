"""
Tool-level wrappers for persistent action proposals.

Only propose_action and list_pending_actions are registered for local models.
Approval and rejection are operator operations, never model tools.

Approval is a deliberate, audited operator decision with an audit history; an
approved proposal is single-use (consumed on execution) and character-scoped, so
it can never authorize a different character or a second run of the same
operation.
"""

from datetime import datetime, timedelta

from modules import audit_log
from modules.soul.action_proposals import _active_store, alternatives, rehearsal, render_proposals
from modules.soul.action_proposals.action_proposals import (
    PROPOSAL_LIST_LIMIT,
    RISK_APPROVAL_REQUIRED,
    _rehearse,
    _sanitize_args,
    get_risk_category,
)
from modules.memory import provenance, remember
from modules.soul.goals import asked
from modules.soul.identity_state.identity_state import active_person_id
from modules.tools.tool_registry import registry, validate_arguments


NO_LASTS = timedelta(days=7)
_now = datetime.now


def _about(tool, args):
    """What an action is about: its service, container or package, else its exact arguments."""
    from modules.soul.experience.lessons import subject_of  # it reads proposals
    return tool, subject_of(tool, args).removesuffix(".service") or args


def taken(info) -> str:
    """The arguments a tool takes, for a call that did not fit."""
    return ", ".join(name + (" (needed)" if name in info["args_schema"].get("required", ()) else "")
                     for name in info["args_schema"]["properties"])


def meant_arguments(info, args) -> dict:
    """The arguments of a proposal that is run at once. One unknown text for a tool that needs exactly
    one text is that text."""
    parsed = _sanitize_args(args or "{}")
    if info is None or parsed == {"raw": args}:
        return parsed
    schema = info["args_schema"]
    unknown = [name for name in parsed if name not in schema["properties"]]
    needed = schema.get("required", [])
    if (len(unknown) == 1 and isinstance(parsed[unknown[0]], str) and len(needed) == 1
            and needed[0] not in parsed and schema["properties"][needed[0]].get("type") == "string"):
        parsed[needed[0]] = parsed.pop(unknown[0])
    return parsed


def _cannot_run(info, args) -> str:
    """What is wrong with the arguments, or "". Without it he approves a call that can only fail."""
    try:
        validate_arguments(info, args)
    except (TypeError, ValueError) as e:
        return (f"Refused: these arguments do not fit, so nothing was filed: {e}. It takes: {taken(info)}. "
                "Propose it again.")
    return ""


def _show(proposal_id):
    """He sees under the reply what really waits for him."""
    asking = remember.request.get()
    if asking is not None and proposal_id not in asking.saved:
        asking.saved.append(proposal_id)


def _said_no(store, tool, args):
    """The day he last rejected this same action, while that still counts for an unattended round."""
    same = [row for row in store._read().values() if _about(row["tool"], row["args"]) == _about(tool, args)]
    last = max(same, key=lambda row: row["created_at"], default=None)
    if last is None or last["status"] != "rejected":
        return None
    at = last["history"][-1]["at"]
    # Time that passed, not clock faces: a change to summer time is not an hour off the week.
    return at[:10] if _now().astimezone() - datetime.fromisoformat(at).astimezone() < NO_LASTS else None


def _person_access_error(store, proposal_id: str):
    """Return a refusal reason when the bound caller may not operate on a
    proposal by direct id (same access rule as the store). A bound caller may
    access proposals whose person_id is None (character-general) or matches
    them; never another person's. None when allowed."""
    active_person = active_person_id.get()
    if active_person is None:
        return None
    entry = store.get(proposal_id)
    if entry is not None and entry.get("person_id") not in (None, active_person):
        return "Refused: the current caller cannot access another person's action proposal."
    return None


def propose_action(tool: str, args: dict | str = "{}", rationale: str = "",
                   evidence: str = "", goal_id: str = None, person_id: str = None,
                   risk_category: str = None, ttl_seconds: int = 86400):
    """Propose a non-observe action for operator approval; returns a stable
    proposal id. The action will NOT run until approved and submitted for
    execution with the exact same tool+args.

    Args: tool (str, exact tool name), args (object, optional, the exact
    arguments to run), rationale (str, optional why), evidence (str, optional
    what was inspected), goal_id (str, optional goal this serves), person_id
    (str, optional; overridden/scoped to the bound caller), ttl_seconds
    (int, optional proposal lifetime before expiration)."""
    if tool == "propose_action":
        return "Refused: propose the tool you want to run, not propose_action."
    if added := asked.add(tool):
        return added
    from modules.soul.experience import uncertain  # it reads proposals

    store = _active_store()
    uncertain.settle(store)
    args, notes = _sanitize_args(args or "{}"), []
    info = registry.get_tool(tool)
    asking = audit_log.acting.get() == "autonomous" or remember.request.get() is not None
    if info is None and asking:
        return "Refused: there is no tool with this name, so nothing was filed. Use the exact name of one of your tools."
    if info and isinstance(args, dict):
        # The operator approves the provenance that will be stored, not the one she claimed (#79).
        args, notes = provenance.model_args(info["args_schema"]["properties"], args)
        if asking and (wrong := _cannot_run(info, args)):
            return wrong
    wanted = (tool, args, active_person_id.get() or person_id or None)
    for row in store.list_pending(limit=None):
        if (row["tool"], row["args"], row["person_id"]) == wanted:
            _show(row["id"])
            return (f"Already {row['status']} as id={row['id']} and waiting for the operator. "
                    "Do not propose it again.")
    if audit_log.acting.get() == "autonomous" and (why := uncertain.held(store, tool, args)):
        return why
    if audit_log.acting.get() == "autonomous" and (day := _said_no(store, tool, args)):
        return f"Refused: the operator said no to this on {day}. Leave it, unless he asks for it himself."
    risk = get_risk_category(tool)
    found = _rehearse(tool, args) if risk == RISK_APPROVAL_REQUIRED else None
    if why := rehearsal.pointless(tool, found):
        if audit_log.acting.get() == "autonomous":
            return f"Refused: not filed, {why}. It is filed if he asks for it himself."
        notes_after = f" Say that {why}; it is filed because it was asked for."
    else:
        notes_after = ""
    better = rehearsal.rather(store, tool, args) if found else None
    if better and not _said_no(store, better[0], args):
        found["rather"] = better[0]
        notes_after += rehearsal.rather_line(tool, args, better)
    pid = store.propose(
        tool, args, rationale=rationale, evidence=evidence,
        risk_category=risk_category, goal_id=goal_id, person_id=person_id,
        ttl_seconds=ttl_seconds, rehearsed=found,
    )
    if pid is None:
        return "Failed to create action proposal (empty tool or storage error)."
    _show(pid)
    note = "".join(f" Filed with a change: {n}" for n in notes)
    filed = store.get(pid)
    if tried := rehearsal.line(filed):
        note += f" Looked first, nothing was run: {tried}."
    if compared := alternatives.lines(filed.get(rehearsal.FIELD)):
        note += f" Compared in a model: {'; '.join(compared)}."
    note += notes_after
    return (f"Proposed action id={pid} tool='{tool}' (risk: {risk}). It has not run.{note} The operator "
            "decides later, so do not run or propose it now. Finish anything else, then give final_answer.")


def list_pending_actions(limit: int = PROPOSAL_LIST_LIMIT):
    """List this character's proposals still awaiting an operator decision,
    and any interrupted action whose outcome is unknown (read-only, bounded, no raw args in output). Args: limit (int, optional)."""
    from modules.soul.experience import uncertain  # it reads proposals

    store = _active_store()
    checked = uncertain.settle(store)
    rendered = render_proposals(store.list_interrupted() + store.list_pending(limit=limit))
    return "\n".join([*checked, rendered or "No action proposals awaiting approval."])


def approve_action(proposal_id: str, decision: str = ""):
    """Approve a proposed action so it may be executed once with exact matching
    args. Args: proposal_id (str), decision (str, optional operator note)."""
    store = _active_store()
    access = _person_access_error(store, proposal_id)
    if access is not None:
        return access
    updated = store.approve(proposal_id, actor="operator", decision=decision)
    if updated is None:
        entry = store.get(proposal_id)
        if entry is None:
            return f"No action proposal with id '{proposal_id}'."
        if entry["status"] != "proposed":
            return (f"Action proposal '{proposal_id}' is '{entry['status']}' "
                    "and cannot be approved.")
        return f"Action proposal '{proposal_id}' could not be approved."
    return f"Approved action proposal '{proposal_id}'."


def reject_action(proposal_id: str, decision: str = ""):
    """Reject a proposed/approved action (terminal; cannot be executed).
    Args: proposal_id (str), decision (str, optional operator note)."""
    store = _active_store()
    access = _person_access_error(store, proposal_id)
    if access is not None:
        return access
    updated = store.reject(proposal_id, actor="operator", decision=decision)
    if updated is None:
        entry = store.get(proposal_id)
        if entry is None:
            return f"No action proposal with id '{proposal_id}'."
        if entry["status"] in ("executed", "failed", "rejected"):
            return (f"Action proposal '{proposal_id}' is '{entry['status']}' "
                    "and cannot be rejected.")
        return f"Action proposal '{proposal_id}' could not be rejected."
    return f"Rejected action proposal '{proposal_id}'."
