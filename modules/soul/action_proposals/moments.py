"""Every decided or run action is one memory that can be searched (#157).

Fixed words by the runtime: the tool, the coarse subject lessons keep, the dates and the checked
result; no argument, output or note. One memory per proposal, rewritten as it goes on."""
import logging

from modules.inbox.store import OPERATOR
from modules.memory import episode_source, local_mark
from modules.memory.episodic_memory import get_episodic_store
from modules.soul.experience import lessons
from modules.soul.goals import get_goal_store

logger = logging.getLogger("ActionMoments")

_STAGE_OF = {"approved": "decision", "rejected": "decision", "executed": "attempt"}
_WORDS = {"executed": "run"}


def _stages(proposal: dict) -> tuple:
    """({stage: time}, the words of each step) from the proposal's own history."""
    stages, words = {}, []
    for row in proposal.get("history") or ():
        new = row.get("new") if row.get("field") == "status" else None
        if new in _STAGE_OF:
            stages[_STAGE_OF[new]] = row["at"]
            words.append(f"{_WORDS.get(new, new)} {_day(row['at'])}")
    if at := proposal.get("outcome_recorded_at"):
        stages["outcome"] = at
        check = proposal.get("verification") or "not checked"
        result = "failed" if proposal.get("status") == "failed" else f"succeeded (check: {check})"
        words.append(f"{result} {_day(at)}")
    return stages, words


def _day(at: str) -> str:
    return at[:16].replace("T", " ")


def _subject(proposal: dict) -> str:
    subject = lessons.subject_of(proposal.get("tool"), proposal.get("args"))
    return "" if "forgotten" in subject else subject


def _goal(character: str, proposal: dict) -> tuple:
    """(goal id or None, whether the goal is another person's)."""
    goal_id = proposal.get("goal_id")
    goal = get_goal_store(character).get_goal(goal_id) if goal_id else None
    if not goal:
        return None, False
    return goal_id, goal.get("person_id") not in (None, proposal.get("person_id"))


def _text(proposal: dict, goal_id, words: list) -> str:
    subject = _subject(proposal)
    on = f" on {subject}" if subject else ""
    link = f" Link: goal {goal_id}." if goal_id else ""
    done = " Outcome recorded." if proposal.get("outcome_recorded_at") else ""
    seen = " A check showed no effect." if proposal.get("verification") == "contradicted" else ""
    return (f"Proposed action '{lessons._name(proposal['tool'])}'{on} -> {proposal['status']} "
            f"({proposal.get('risk_category') or 'unknown'}). Steps: {', '.join(words)}."
            f"{link}{done}{seen}")


def _row(proposal: dict, goal_id, project: dict) -> dict:
    """What the memory holds now."""
    stages, words = _stages(proposal)
    name = project.get("project", proposal.get("project"))
    marked = project.get("project_private", proposal.get("project_private")) or (
        proposal.get(local_mark.FIELD) and _subject(proposal))
    return {"content": _text(proposal, goal_id, words), "recorded_at": max(stages.values()),
            "metadata": {"proposal_id": proposal["id"], "stages": stages},
            "project": None if name and "[forgotten]" in name else name,
            "origin": episode_source.action(proposal), "local_only": bool(marked)}


def write(character: str, proposal: dict, project: dict = None) -> bool:
    """Make or update the proposal's memory. True when the proposal got its memory's id now."""
    try:
        stages, _ = _stages(proposal)
        if not stages:
            return False
        goal_id, anothers = _goal(character, proposal)
        if anothers:
            return False
        row, store = _row(proposal, goal_id, project or {}), get_episodic_store(character)
        if "moment" in proposal:
            store.rewrite_moment(proposal["moment"], **row)
            return False
        person = proposal.get("person_id") or (None if goal_id else OPERATOR)
        number = store.record(
            "action", row.pop("content"), source="action_proposals", person_id=person, confidence=1.0,
            salience=0.5 if goal_id else 0.3, goal_id=goal_id, source_kind="tool_evidence", **row)
        if number is None:
            return False
        proposal["moment"] = number
        return True
    except Exception as e:  # noqa: BLE001 - a decision stands with or without its memory
        logger.warning("Could not remember the action: %s", type(e).__name__)
        return False
