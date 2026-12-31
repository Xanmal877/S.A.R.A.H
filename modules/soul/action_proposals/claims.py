"""A reply may not say that an action was proposed when nothing was filed (#153).

The runtime knows what was filed. She gets one chance to do it or to say it as it is; a reply
that still claims it is corrected in the open."""
import re

_CLAIM = re.compile(r"\bI(?:['’]ve| have)?(?: just| already| now| also)* (?:proposed|filed|submitted)\b|"
                    r"\bproposal-[0-9a-f]{6,}\b", re.IGNORECASE)
AGAIN = ("Nothing was filed in this request and nothing is waiting, but your answer says it was. Call propose_action "
         "now if the action is wanted, or say plainly that nothing was filed.")
CORRECTION = "(Correction: nothing was filed, so nothing is waiting for your approval.)"


def untrue(reply: str, tools_run: list, store) -> bool:
    if "propose_action" in tools_run or not _CLAIM.search(reply):
        return False
    try:
        return not store.list_pending(limit=1)
    except (OSError, ValueError):
        return False  # what is waiting is not known, so neither is that it is untrue
