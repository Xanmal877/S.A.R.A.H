"""The time he gave for one request, read by the runtime from his own words (#160).

A closed list of ways to say it. The budget lives in a contextvar on a monotonic clock."""
from contextvars import ContextVar
from datetime import datetime, timedelta
import re
import time
from typing import NamedTuple

clock = time.monotonic
wall = datetime.now

QUICK_S = 120
PAST_MIDNIGHT_S = 6 * 3600
NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
UNITS = {"sec": 1, "min": 60, "hou": 3600}
_AMOUNT = rf"(\d{{1,3}}|an?|{'|'.join(NUMBERS)}) (seconds?|secs?|minutes?|mins?|hours?)\b"
NO_RUSH = re.compile(r"\bno (?:rush|hurry)\b|\btake your time\b")
HAVE = re.compile(rf"\bi(?:'ve| have| only have| just have)(?: only| just)?(?: got)?(?: only| just)? {_AMOUNT}(?! ago)")
WITHIN = re.compile(rf"\bin {_AMOUNT}(?=\s*(?:$|[.,;!?]|please\b))")
# "in 2 minutes" is when something happens, not his time, in a sentence with one of these.
LATER = re.compile(r"\b(?:remind|timer|alarm|schedule|wake|ping|shut ?down|reboot|expires?)\w*")
QUICK = re.compile(
    r"^\W*(?:quick(?:ly)?\b(?![ -]?(?:sort|start|tile|time|release))|be quick\b)"
    r"|\b(?:real quick|be quick|make it quick|a quick (?:one|look|check|question))\b"
    r"|\bquick(?:ly)?\s*(?:$|[.!?])")
BEFORE = re.compile(r"\bbefore (\d{1,2}):(\d\d)\b")
LOOKS_BACK = re.compile(r"\b(?:did|was|were|happened|changed)\b")
QUOTED = re.compile(r'"[^"]*"|`[^`]*`|\u201c[^\u201d]*\u201d'
                    r"|(?<!\w)'[^'\n]*'(?!\w)|^[ \t]*>[^\n]*", re.MULTILINE)


# Another way to the same end that the runtime knows of.
QUICKER = {
    "search_files": ("find_files", "finds by name only"),
    "run_command": ("check_machine", "answers clock, network, battery or updates"),
}


class Budget(NamedTuple):
    ends: float
    said: str  # his own words for it


current = ContextVar("time_budget", default=None)


def _amount(match) -> int:
    word = match[1]
    count = int(word) if word.isdigit() else 1 if word in ("a", "an") else NUMBERS.index(word) + 1
    return count * UNITS[match[2][:3]]


def _until(match):
    """Seconds up to that time of day; None when it has passed and is not just after midnight."""
    hour, minute = int(match[1]), int(match[2])
    if hour > 23 or minute > 59:
        return None
    now = wall()
    left = (now.replace(hour=hour, minute=minute, second=0, microsecond=0) - now).total_seconds()
    if left <= 0:
        left += timedelta(days=1).total_seconds()
        return left if left <= PAST_MIDNIGHT_S else None
    return left


def _found(sentence):
    """(seconds, the words) for each way of saying it in one sentence."""
    for match in HAVE.finditer(sentence):
        yield _amount(match), match[0]
    if not LATER.search(sentence):
        for match in WITHIN.finditer(sentence):
            yield _amount(match), match[0]
    for match in QUICK.finditer(sentence):
        yield QUICK_S, match[0].strip(" .!?")
    if not LOOKS_BACK.search(sentence):
        for match in BEFORE.finditer(sentence):
            yield _until(match), match[0]


def read(words):
    """(seconds, his words for it) of the tightest limit in this request, or None."""
    text = QUOTED.sub(" ", str(words)).casefold().replace("\u2019", "'")
    if NO_RUSH.search(text):
        return None
    found = [row for sentence in re.split(r"(?<=[.!?])\s+|\n", text) for row in _found(sentence) if row[0]]
    return min(found, default=None)


def start(words):
    found = read(words)
    return Budget(clock() + found[0], found[1]) if found else None


def left():
    """Seconds left of this request's budget; None when he gave none."""
    budget = current.get()
    return None if budget is None else budget.ends - clock()
