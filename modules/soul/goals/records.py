"""Which of her tools fails most, counted by the program from her own records (#165). No model."""
from modules.memory import local_mark
from modules.soul.experience import lessons
from modules.soul.experience.postconditions import CONFIRMED


def failures(character_id: str) -> dict:
    """{tool: (failed runs, counted runs)}: the run counts of #152 and her checked actions."""
    from modules.tools import tool_counts  # reaches the tool layer
    found = {tool: (errors, runs) for tool, (runs, errors, _) in tool_counts.totals().items()}
    for row in lessons.peek(character_id)["subjects"]:
        if row.get(local_mark.FIELD):
            continue
        for result in row["results"]:
            if result["verdict"] != lessons.UNCHECKED:
                failed, runs = found.get(row["tool"], (0, 0))
                found[row["tool"]] = (failed + (result["verdict"] != CONFIRMED), runs + 1)
    return found


def fails_most(character_id: str, before: list) -> tuple:
    """(answer, mark, what was counted); `before` is the mark of the last answer."""
    worst = min(((-failed, tool, runs) for tool, (failed, runs) in failures(character_id).items()
                 if failed), default=None)
    if worst is None:
        return "none", [], "no tool of mine has failed in my records"
    failed, tool, runs = -worst[0], worst[1], worst[2]
    answer = "the same as before" if before == [tool] else "another one"
    return answer, [tool], f"{tool} failed most: {failed} of {runs} counted runs"
