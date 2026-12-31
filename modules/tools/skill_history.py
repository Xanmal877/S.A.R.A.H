"""How her approved runs of each tool went (#136): counted from proposals and lessons, stored nowhere."""
from modules import operator_stop
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.experience import lessons
from modules.soul.experience.postconditions import CONFIRMED, CONTRADICTED

ENOUGH = 5
FAILURES_SHOWN = 3
_BAD = (lessons.FAILED, CONTRADICTED)


def _finished(proposal):
    """The verdict of a run whose outcome is known and that the operator did not stop."""
    if proposal.get("status") not in ("executed", lessons.FAILED):
        return None
    if not (proposal.get("outcome_recorded_at") or proposal.get("outcome")):
        return None
    if str(proposal.get("outcome", "")).startswith(operator_stop.PREFIX):
        return None
    return lessons.verdict_of(proposal)


def runs(character_id) -> dict:
    """{tool: [(time, verdict, proposal or None)], oldest first}."""
    found, seen = {}, set()
    try:
        proposals = ActionProposalStore(character_id).peek()
    except (OSError, ValueError):
        proposals = []
    for proposal in proposals:
        if verdict := _finished(proposal):
            seen.add(proposal.get("id"))
            at = proposal.get("outcome_recorded_at") or proposal.get("created_at") or ""
            found.setdefault(proposal.get("tool"), []).append((at, verdict, proposal))
    # Lessons outlive the proposals that retention removes.
    for row in lessons.peek(character_id)["subjects"]:
        for result in row["results"]:
            if result["proposal"] not in seen and result["verdict"] != lessons.UNCHECKED:
                found.setdefault(row["tool"], []).append((result["at"], result["verdict"], None))
    for rows in found.values():
        rows.sort(key=lambda run: run[0])
    return found


def summary(rows) -> str:
    if not rows:
        return "too few to tell (no approved runs recorded; only approved actions are counted)"
    span = f"{len(rows)} approved run{'s' if len(rows) > 1 else ''}, {rows[0][0][:10]} to {rows[-1][0][:10]}"
    if len(rows) < ENOUGH:
        return f"too few to tell ({span})"
    verdicts = [verdict for _, verdict, _ in rows]
    bad = sum(verdicts.count(verdict) for verdict in _BAD)
    return (f"{span}: {len(rows) - bad} without a reported failure "
            f"({verdicts.count(CONFIRMED)} confirmed by a check), {bad} failed")


def failures(rows) -> list:
    """The latest runs that did not work, newest first."""
    return [run for run in reversed(rows) if run[1] in _BAD][:FAILURES_SHOWN]
