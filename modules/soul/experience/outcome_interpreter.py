"""
Deterministic action-outcome-to-experience interpreter.

The tool orchestrator and operator CLI invoke this interpreter after
store.record_outcome() records the executor result of a consumed action
proposal. It turns that deterministic success/failure boolean (a run that
reported no error but whose effect check contradicted it is a failure) into:

  - a bounded outcome interpretation (experience) written to the per-character
    reflection journal (modules/soul/reflection_log);
  - safe, fixed-clamped goal transitions: a failed proposal marks its linked
    goal blocked; a successful proposal reactivates a linked goal that is
    blocked. It NEVER auto-completes or auto-abandons a goal (those are
    explicit, audited operator/agent decisions);
  - a fixed-clamped mood nudge on the character's mental state, driven ONLY by
    the executor success boolean (success -> a small morale up; failure -> a
    small morale down). NO LLM text, no tool args, no content of the outcome is
    ever used to shape mood - only the boolean.

Agent-less design: the interpreter is a pure function of the recorded proposal
(plus an optional mental_state handler). If no mental_state is passed (e.g. a
tool-call loop running without a full BaseCharacter/Soul, or under test), the
mood nudge is skipped but all goal/journal/episode bookkeeping still happens.
Failure of the interpreter itself must NEVER alter the underlying tool result or
the already-recorded proposal outcome, so every call is wrapped in a best-effort
guard by its sole caller (ToolOrchestrator._execute_gated).

"Fixed clamped constants" means the mood offsets are module-level literals -
they do not depend on the outcome text, the tool, the goal, or anything other
than success == True/False - and the resulting value is clamped to the module's
0..1 range by MentalState/NeedsModule.tick semantics.
"""

import logging

from modules.soul import personality_growth
from modules.soul.experience import lessons, salience
from modules.soul.experience.postconditions import CONFIRMED, CONTRADICTED
from modules.soul.mental_state.mental_state import COMPETENCE_STEPS, competence_event, noting
from modules.soul.reflection_log.reflection_log import (
    ENTRY_DECISION,
    ENTRY_OUTCOME,
    SOURCE_OPERATOR,
    SOURCE_OUTCOME_INTERPRETER,
    get_reflection_log_store,
)

logger = logging.getLogger("OutcomeInterpreter")

# Fixed mood offsets applied based only on the executor success boolean. Chosen
# small so a single action can't swing mood wildly; clamped by the mental state
# module's 0..1 range on the way in.
SUCCESS_MOOD_OFFSET = 0.02
FAILURE_MOOD_OFFSET = -0.03
# A checked result that was unlikely counts this much more.
SURPRISE_MOOD_FACTOR = 1.5

# Upper bound for the bounded outcome reason stored in goal blockers / journal.
OUTCOME_REASON_LIMIT = 400

# The only mood field the interpreter is allowed to touch. Kept to one so the
# surface area for "content-driven mood" stays tiny and auditable.
_MOOD_FIELD = "morale"


def _clamp(value, lo=0.0, hi=1.0):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return lo
    return max(lo, min(hi, v))


def _bounded_reason(success: bool, tool: str, status: str, verification: str = None) -> str:
    """A deterministic, bounded outcome reason built ONLY from the success
    flag, the check's verdict and tool/status. Never embeds raw args or outcome
    content.
    """
    verb = "failed" if not success else "succeeded"
    text = f"Proposed action '{tool}' {verb} (proposal status: {status})."
    if status == "executed":
        if verification == CONTRADICTED:
            text = (f"Proposed action '{tool}' reported no error (proposal status: {status}), "
                    "but a check showed no effect.")
        elif verification == CONFIRMED:
            text += " A check confirmed its effect."
        else:
            text += " Its effect was not checked."
    if not success:
        text += " Linked goal marked blocked."
    elif status == "executed":
        text += " Linked blocked goal reactivated."
    return text[:OUTCOME_REASON_LIMIT]


def _apply_mood_nudge(success: bool, mental_state, surprised: bool = False) -> None:
    """Apply the fixed, clamped mood nudge. No-op when mental_state is None or
    lacks a NeedsModule with the morale field. Only ever reads/writes the fixed
    constant offsets, never the outcome content."""
    if mental_state is None:
        return
    try:
        needs = mental_state.needs
    except Exception:  # noqa: BLE001 - missing handler must not raise
        return
    if not hasattr(needs, _MOOD_FIELD):
        return
    try:
        current = float(getattr(needs, _MOOD_FIELD))
    except (TypeError, ValueError):
        current = 0.5
    offset = SUCCESS_MOOD_OFFSET if success else FAILURE_MOOD_OFFSET
    if surprised:
        offset *= SURPRISE_MOOD_FACTOR
    with noting(mental_state, "an action that worked" if success else "an action that failed"):
        setattr(needs, _MOOD_FIELD, _clamp(current + offset))


def _move_competence(proposal: dict, mental_state, character_id: str) -> None:
    """A checked or failed run moves her wish to do well; without her mood at hand it waits."""
    event = lessons.verdict_of(proposal)
    if event not in COMPETENCE_STEPS:
        return
    if mental_state is not None:
        competence_event(mental_state, event)
        return
    try:
        lessons.owe(character_id, event)
    except Exception as e:  # noqa: BLE001 - learning is best-effort
        logger.warning("Could not keep a competence step: %s", e)


def _learn(proposal: dict, character_id: str):
    """Count the run; its difference from the expectation, or None."""
    try:
        return lessons.record(proposal, character_id)
    except Exception as e:  # noqa: BLE001 - learning is best-effort
        logger.warning("Could not record a lesson: %s", e)
        return None


def _apply_goal_transition(goal_store, goal: dict, goal_id: str, success: bool,
                           reason: str, result: dict) -> None:
    try:
        if not success:
            if goal["status"] in ("active", "proposed", "awaiting_approval"):
                updated = goal_store.mark_blocked(goal_id, reason,
                                                  audit_actor=SOURCE_OUTCOME_INTERPRETER)
                if updated is not None:
                    result["transitioned"] = "blocked"
                    result["transitioned_from"] = goal["status"]
        else:
            if goal["status"] == "blocked":
                updated = goal_store.activate_goal(goal_id,
                                                   audit_actor=SOURCE_OUTCOME_INTERPRETER)
                if updated is not None:
                    result["transitioned"] = "active"
                    result["transitioned_from"] = "blocked"
    except Exception as e:  # noqa: BLE001 - never let goal handling break the call
        logger.warning("Goal transition for outcome on %s failed: %s", goal_id, e)


def _handle_goal(success: bool, proposal: dict, character_id: str) -> dict:
    """Apply the ONLY safe, deterministic goal transitions this phase permits:

      - failure  + linked goal live  -> mark the goal blocked (bounded reason)
      - success  + linked goal blocked -> reactivate the goal

    Never completes or abandons a goal. Returns a summary of what (if anything)
    changed, so callers/tests can assert the transition.
    """
    result = {"goal_id": None, "transitioned": None, "transitioned_from": None}
    goal_id = proposal.get("goal_id")
    if not goal_id:
        return result

    try:
        from modules.soul.goals import get_goal_store
        goal_store = get_goal_store(character_id)
    except Exception as e:  # noqa: BLE001 - goal bookkeeping is best-effort
        logger.warning("Could not resolve goal store for outcome on %s: %s", goal_id, e)
        return result

    reason = _bounded_reason(success, proposal.get("tool", ""), proposal.get("status", ""),
                             proposal.get("verification"))
    try:
        goal = goal_store.get_goal(goal_id)
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not read goal %s during outcome: %s", goal_id, e)
        return result
    if goal is None or goal.get("person_id") not in (None, proposal.get("person_id")):
        return result
    result["goal_id"] = goal_id
    # Terminal goals are left strictly alone - the interpreter never completes
    # or abandons, and never resurrects a terminal goal.
    if goal["status"] in ("completed", "abandoned"):
        return result

    _apply_goal_transition(goal_store, goal, goal_id, success, reason, result)
    return result


def _shape_personality(proposal: dict, character_id: str) -> None:
    """Only a checked success or a real failure shapes her, once per proposal; the reason
    carries the tool name and nothing else."""
    verification = proposal.get("verification")
    if proposal.get("status") == "failed":
        sign, what = -1, "failed"
    elif verification == CONTRADICTED:
        sign, what = -1, "had no effect when checked"
    elif verification == CONFIRMED:
        sign, what = 1, "was confirmed by a check"
    else:
        return
    if proposal.get("id"):
        personality_growth.experience(
            character_id, {"identity": sign},
            f"An approved {str(proposal.get('tool', ''))[:60]} run {what}.",
            f"proposal:{proposal['id']}")


def _journal_rejection(proposal: dict, character_id: str) -> bool:
    """An operator rejection becomes a decision entry, so later rounds know the
    proposal never ran and why. No mood or goal change."""
    text = f"Proposed action '{proposal.get('tool', '')}' was rejected by the operator and never ran."
    if proposal.get("decision"):
        text += f" Operator's note: {proposal['decision']}"
    try:
        return get_reflection_log_store(character_id).append(
            kind=ENTRY_DECISION, content=text[:OUTCOME_REASON_LIMIT], goal_id=proposal.get("goal_id"),
            proposal_id=proposal.get("id"), source=SOURCE_OPERATOR, local=False) != -1
    except Exception as e:  # noqa: BLE001 - journaling is best-effort
        logger.warning("Could not journal a rejection: %s", e)
        return False


def interpret_outcome(proposal: dict, mental_state=None, *, character_id: str = None) -> dict:
    """Interpret one recorded action outcome and persist its experience.

    `proposal` is the (post-record_outcome) proposal dict returned by the
    store. `mental_state` is optional; when None (agent-less operation) the mood
    nudge is skipped but goal/journal bookkeeping still runs. Returns a summary
    dict describing what was interpreted/written.

    Safe to call even on malformed input (never raises to the caller).

    Bookkeeping performed here (deterministic, no raw args, no LLM text):
      - journal: append an `outcome` entry with the bounded reason, linked
        goal/proposal ids and the success/failure marker;
      - goals:   the safe transitions described in _handle_goal;
      - mood:    the fixed clamped nudge (unless agent-less), a little larger
                 after a surprise;
      - lessons: the verdict counted per tool and subject (lessons.py).
    """
    summary = {
        "journaled": False,
        "goal": {"goal_id": None, "transitioned": None, "transitioned_from": None},
    }
    if not isinstance(proposal, dict):
        return summary
    cid = proposal.get("character_id")
    if not cid or (character_id is not None and cid != character_id):
        return summary
    if proposal.get("status") == "rejected":
        summary["journaled"] = _journal_rejection(proposal, cid)
        return summary
    if not proposal.get("outcome_recorded_at") or proposal.get("status") not in ("executed", "failed"):
        return summary

    verification = proposal.get("verification")
    success = proposal.get("status") == "executed" and verification != CONTRADICTED
    tool = proposal.get("tool", "")
    outcome = "success" if success else "failure"
    reason = _bounded_reason(success, tool, proposal.get("status", ""), verification)
    summary["goal"] = _handle_goal(success, proposal, cid)
    surprised = lessons.is_surprise(_learn(proposal, cid))
    if surprised:
        reason += f" This was a surprise: it had been expected to {'fail' if success else 'work'}."
    summary["salience"] = salience.of(success, verification == CONFIRMED, proposal.get("expectation"),
                                      surprised, summary["goal"]["transitioned"] is not None)
    if summary["salience"] >= salience.WORTH_A_LINE:
        summary["journaled"] = _journal_outcome(proposal, cid, summary, reason, outcome)

    _apply_mood_nudge(success, mental_state, surprised)
    _move_competence(proposal, mental_state, cid)
    _shape_personality(proposal, cid)

    return summary


def _journal_outcome(proposal: dict, cid: str, summary: dict, reason: str, outcome: str) -> bool:
    try:
        store = get_reflection_log_store(cid)
        entries = store.append(
            kind=ENTRY_OUTCOME,
            content=reason,
            goal_id=summary["goal"]["goal_id"],
            proposal_id=proposal.get("id"),
            outcome=outcome,
            source=SOURCE_OUTCOME_INTERPRETER,
            local=False,
            verification=proposal.get("verification"),
        )
        return entries != -1
    except Exception as e:  # noqa: BLE001 - journaling is best-effort
        logger.warning("Could not journal outcome: %s", e)
        return False
