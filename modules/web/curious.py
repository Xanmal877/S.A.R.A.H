"""She reads up alone (#186), with no model: her own question names the interest, a table words the
query, the runtime keeps what the page said."""
from modules import operator_stop
from modules.soul.goals import own_goals, rounds
from modules.soul.goals.goals import get_goal_store
from modules.web import search, tools, wonder
from modules.web.asked import RULES


def _open_question(goals: list):
    return next((goal for goal in goals if goal.get("template") == wonder.TEMPLATE and not goal.get("paused")
                 and goal["status"] in own_goals.NON_TERMINAL_STATUSES), None)


def _query(goals: list, interest: str) -> str:
    """The next wording for this interest: another one each time she comes back to it."""
    times = sum((goal.get("cause") or {}).get("subject") == interest for goal in goals
                if goal.get("template") == wonder.TEMPLATE)
    return RULES["alone"][(times - 1) % len(RULES["alone"])].format(interest=interest)


def round(character: str = "sarah", mental_state=None) -> str | None:
    """One look for her open read-up question. Returns what was sent, or None when nothing was."""
    if operator_stop.is_stopped() or not tools.alone_allowed():
        return None
    goals = get_goal_store(character).list_goals()
    goal = _open_question(goals)
    if goal is None:
        return None
    interest = goal["cause"]["subject"]
    query = _query(goals, interest)
    if not wonder.may_leave(character, interest, query):
        return None
    try:
        rows = search.search(query, search.ALONE, tools.ALONE_A_DAY)
    except search.SearchError:
        return None
    read = rounds.Results([("look_up", {"query": query})])
    read.results = [tools.quoted(rows)]
    # One look is all it gets: an empty answer gives the question up instead of asking again.
    own_goals.settle(character, goal, read, own_goals.MAX_ROUNDS, mental_state)
    return query
