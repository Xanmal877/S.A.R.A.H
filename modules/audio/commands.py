"""Fixed voice commands, matched on the transcript before any model sees it."""
import re
from dataclasses import dataclass

STOP, STOP_ALL, NEVER_MIND, REPEAT, NOTE, WAKE = "stop", "stop_all", "never_mind", "repeat", "note", "wake"

WHOLE = {
    STOP: ("stop", "stop it", "stop talking", "be quiet", "quiet"),
    STOP_ALL: ("stop everything", "stop every thing"),
    NEVER_MIND: ("never mind", "nevermind", "never mine"),
    REPEAT: ("repeat that", "repeat", "say that again", "say it again"),
}
PREFIXES = {"take a note": "note", "take note": "note", "new note": "note",
            "new task": "task", "new idea": "idea"}
LEAD_INS = ("hey jarvis", "jarvis", "hey sarah", "sarah", "okay", "ok", "please")
WAKE_PHRASES = ("hey jarvis",)
YES = ("yes", "yeah", "yep", "correct", "that's right", "that is right", "yes please")
NO = ("no", "nope", "no thanks")
CHANGE = "change that"
# A one-word utterance outside these is checked with the speaker first.
KNOWN_WORDS = frozenset((
    "yes", "yeah", "yep", "no", "nope", "okay", "ok", "hello", "hi", "hey", "thanks", "goodbye",
    "help", "status", "time", "date", "weather", "goals", "inbox", "today", "tomorrow",
    "stop", "quiet", "repeat", "nevermind", "sarah", "continue", "why", "what", "really",
))
# Approval is never possible by voice, so no utterance like this reaches a model.
APPROVAL = re.compile(r"\b(approve|approves|authori[sz]e)\b|\bproposal\b.*\bapproved\b")


def asks_approval(text: str) -> bool:
    return bool(APPROVAL.search(" ".join(words(text))))


def unknown_word(text: str) -> bool:
    said = words(text)
    return len(said) == 1 and said[0] not in KNOWN_WORDS


def rewording(text: str):
    """The new words of "change that [to ...]", '' if none were given, else None."""
    found = re.match(r"^\W*change\W+that\b(?:\W+to\b)?[\s,.:;!?-]*", text, re.IGNORECASE)
    return text[found.end():].strip() if found else None


@dataclass(frozen=True)
class Command:
    name: str
    rest: str = ""
    kind: str = ""


def words(text: str) -> list:
    return re.findall(r"[a-z0-9']+", text.casefold().replace("\u2019", "'"))


def plain(text: str) -> str:
    """The words without punctuation, wake word or politeness."""
    said = " ".join(words(text))
    while True:
        for lead in LEAD_INS:
            if said.startswith(lead + " "):
                said = said[len(lead) + 1:]
                break
        else:
            return said.removesuffix(" please")


def _prefixed(text: str):
    lead = r"^\W*(?:(?:%s)\b\W*)*" % "|".join(LEAD_INS)
    for phrase, kind in PREFIXES.items():
        pattern = lead + r"\W+".join(phrase.split()) + r"\b[\s,.:;!?-]*"
        if found := re.match(pattern, text, re.IGNORECASE):
            return Command(NOTE, text[found.end():].strip(), kind)
    return None


def match(text: str):
    """The command this whole utterance is, or None."""
    said = plain(text)
    for name, phrases in WHOLE.items():
        if said in phrases:
            return Command(name)
    return _prefixed(text)


def interruption(heard: str, saying: str):
    """What the microphone may act on while she is busy: stop, never mind or the
    wake word. Words she is saying herself are ignored."""
    hers = set(words(saying))
    left = " ".join(word for word in words(heard) if word not in hers)
    if not left:
        return None
    command = match(left)
    if command and command.name in (STOP, STOP_ALL, NEVER_MIND):
        return command
    return Command(WAKE) if left in WAKE_PHRASES else None
