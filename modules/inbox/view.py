"""How items are ordered and shown. Dates are only shown: nothing here reminds or sends."""
import logging

from modules.inbox import store
from modules.memory import local_mark

logger = logging.getLogger("Inbox")

TODAY_LINES = 5
TODAY_CHARS = 500


def _when(item, today: str) -> int:
    """0 overdue, 1 due today, 2 everything else."""
    due = item["due"]
    return 2 if not due or due > today else 1 if due == today else 0


def ordered(rows, today: str, project=None, everything=False) -> list:
    wanted = store.one_line(project or "").casefold()
    shown = [item for item in rows
             if (everything or item["state"] == "open")
             and (not wanted or item["project"].casefold() == wanted)]
    return sorted(shown, key=lambda item: (
        item["state"] != "open", _when(item, today), store.PRIORITIES.index(item["priority"]),
        item["created"], item["id"]))


def line(item, today: str) -> str:
    if local_mark.hidden(item):
        return f"#{item['id']}: kept local"
    local_mark.visible([item])
    marks = []
    if item["state"] != "open":
        marks.append(item["state"])
    elif item["due"]:
        marks.append(("overdue ", "due today ", "due ")[_when(item, today)] + item["due"]
                     + (f" at {item['at']}" if item.get("at") else ""))
    if item["priority"] != "normal":
        marks.append(f"{item['priority']} priority")
    if item["project"]:
        marks.append(f"project {item['project']}")
    text = f"#{item['id']} {item['kind']}" + (f" [{', '.join(marks)}]" if marks else "") + f": {item['text']}"
    if item["next_step"]:
        text += f" (next: {item['next_step']})"
    return store.one_line(text + local_mark.label(item))


def today_lines(character, person, now, limit=TODAY_LINES) -> list:
    """The person's most pressing open items for the context: at most 5 single
    lines, 500 characters joined. Reads only; an unreadable inbox gives nothing."""
    count = min(limit, TODAY_LINES)
    if not person or count < 1:
        return []
    try:
        rows = store.read(character)["people"].get(person, {}).get("items", [])
    except (OSError, ValueError) as e:
        logger.warning("Inbox left out of the context: %s", type(e).__name__)
        return []
    today = now.strftime("%Y-%m-%d")
    width = TODAY_CHARS // TODAY_LINES - 1
    shown = local_mark.visible(ordered(rows, today))
    lines = [f"- {line(item, today)}" for item in shown[:count]]
    lines = [text if len(text) <= width else text[:width - 1] + "…" for text in lines]
    return lines + ([local_mark.note(shown.kept, "inbox item", "inbox items")] if shown.kept else [])
