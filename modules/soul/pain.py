"""Whether his own words say he is hurting: then her whole act goes, not just one line of it (#171)."""
import re

from modules.memory import conversation

EASES_S = 30 * 60
TURNS = 2
_SOMEONE = (r"(?:my|our) (?:\w+ )?(?:mother|mom|mum|father|dad|parents?|brother|sister|son|daughter|wife|husband|"
            r"grand\w+|uncle|aunt|cousin|friend|girlfriend|boyfriend|partner|dog|cat|baby|nana|niece|nephew)")
_PAIN = re.compile("|".join((
    rf"\b{_SOMEONE}\b[^.?!\n]{{0,30}}\b(?:died|dead|dying|passed away|has cancer|left me)\b",
    r"\b(?:kill|hurt|hate) myself\b", r"\bi (?:want|wish i could|just want) to die\b", r"\bsuicid\w*",
    r"\bi(?:'m| am| feel| just feel| feel so)(?: \w+){0,2} (?:worthless|useless|hopeless|a failure|a burden)\b",
    r"\b(?:everything|nothing|none of what) i(?:'ve| have)? (?:make|made|do|did|write|wrote|build|built)\b"
    r"[^.?!\n]{0,20}\b(?:worthless|useless|garbage|trash|crap|shit|good|worth)\b",
    r"\bnone of it is (?:any )?(?:good|worth)\b", r"\bwhat(?:'s| is) the point of (?:any|all) of (?:it|this)\b",
    r"\bi (?:can't|cannot|can not|don't want to) (?:do|take) (?:this|it) any ?more\b",
    r"\b(?:i'm|i am|i want to|i should(?: just)?|i might(?: just)?|i'll(?: just)?)(?: going to| gonna)?(?: just)? "
    r"(?:quit|give up|giving up|quitting)(?: on)?"
    r"(?: everything| all of it| (?:the|this|my) (?:whole |entire )?(?:project|game|book|thing|series|dream))\b",
    r"\b(?:she|he|they) (?:broke up with|left|divorced) me\b", r"\bi (?:got|was|just got) (?:fired|laid off)\b",
)), re.IGNORECASE)


def said(text) -> bool:
    return bool(_PAIN.search(str(text).replace("\u2019", "'")))


def still(character_id, person_id, *, local_model) -> bool:
    """He said so a moment ago: the next words are not a cue to go on teasing."""
    since = conversation.now() - EASES_S
    return any(turn["at"] >= since and said(turn["user"]) for turn in conversation.recent_turns(
        character_id, person_id, limit=TURNS, local_model=local_model))
