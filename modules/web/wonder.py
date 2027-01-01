"""What she reads up on for herself (#186): an interest of hers, never a fact about him."""
import re

from modules import ollama_key, usage
from modules.context import character_scope
from modules.memory import local_mark
from modules.memory.semantic_tools import add_semantic_fact
from modules.soul.identity_state.identity_state import get_identity_state
from modules.web import leaves, search, tools

TEMPLATE = "read-up"
SAID_CHARS = 600
_FIRST = re.compile(r"^1\. (?P<title>.*)\n   (?P<url>https?://\S+)\n   \"(?P<text>.*)\"$", re.MULTILINE)


def _may_send() -> bool:
    return (tools.alone_allowed() and ollama_key.read() is not None
            and usage.searches_today(search.ALONE) < tools.ALONE_A_DAY)


def _interests(character_id: str) -> list:
    """Hers that a cloud model may see and that may be searched for."""
    state = get_identity_state(character_id).to_dict()
    kept = state.get(local_mark.FIELD, {}).get("interests", [])
    hers = [text for text in state["interests"] if text not in kept]
    if not hers:
        return []
    with character_scope(character_id, None), local_mark.scope(False):
        try:
            known = leaves.names()  # once: it walks his shared folders
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return []
        return [text for text in hers if not leaves.refusal(text, known)]


def interest(character_id: str, mine: list, open_statuses, local_model: bool) -> str:
    """The one to read up on now, longest left alone first; "" when none, not possible or one is open.
    A local model gets none: with it only his own words may leave."""
    asked = [goal for goal in mine if goal.get("template") == TEMPLATE]
    if local_model or any(goal["status"] in open_statuses for goal in asked) or not _may_send():
        return ""
    last = {goal["cause"]["subject"]: goal["created_at"] for goal in sorted(asked, key=lambda g: g["created_at"])}
    return min(_interests(character_id), key=lambda text: last.get(text, ""), default="")


def about(subject: str, args: dict) -> bool:
    return bool(set(leaves.words(args.get("query", ""))) & set(leaves.words(subject)))


def keep(character_id: str, subject: str, succeeded) -> None:
    """What the first page said, with its address: her knowledge from the web, never a stated fact."""
    for (tool, args), result in zip(succeeded.calls, succeeded.results):
        found = tool == "look_up" and about(subject, args) and _FIRST.search(str(result))
        if found:
            said = f"{found['title']}: \"{found['text'][:SAID_CHARS]}\" ({found['url']})"
            with character_scope(character_id, None):
                add_semantic_fact(f"read up on {subject}", said, source_note="web", confidence=0.4)
            return
