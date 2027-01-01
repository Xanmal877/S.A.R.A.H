"""The one memory write that needs no approval (#125): the owner's own sentence.

The model only points at words. The runtime finds them in what the owner typed or said, stores
the whole sentence and refuses when in doubt, which leaves the approval route."""
import json
import os
import re
import unicodedata
from contextvars import ContextVar
from datetime import datetime

from modules import audit_log, operator_stop
from modules.memory import local_mark, provenance
from modules.memory.conversation import CUT_MARK, MAX_TURNS, recent_turns
from modules.memory.json_file_store import state_root, write_json_atomic
from modules.memory.semantic_memory import get_semantic_store
from modules.memory.semantic_tools import add_semantic_fact
from modules.redaction import REDACTED, redact
from modules.soul.identity_state.identity_state import active_character_id, active_person_id

TOOL = "remember_said"
OWNER = "local:operator"
MARK = "saved from your words without asking"
SETTINGS = "remember.json"
MAX_MESSAGE = 1000
MAX_SENTENCE = 300
MIN_SENTENCE = 8  # forgetting erases copies only from this length on (forget_quotes)
PER_REQUEST = 5
PER_DAY = 40
TOPIC_MAX_WORDS = 5
TOPIC_MAX_CHARS = 40

INSTRUCTION = (" Save a lasting fact they tell you about themselves with remember_said, don't propose it; "
               "never small talk, passing states or wishes for this talk.")

TOPIC_WORDS = frozenset((
    "name nickname sister brother mother father parent partner wife husband child son daughter family "
    "friend pet dog cat home address city country work job employer school birthday age language food "
    "drink allergy diet hobby favourite favorite preference car phone computer health routine").split())
_FILLER = frozenset((
    "a an the i im m s d ve re ll t my me mine we our you your is am are was were be been do does did "
    "have has had and or but so to of in on at for with that this it its as just also really very now "
    "ich bin ist mein meine und der die das").split())
_ABBREVIATIONS = frozenset(
    ("dr mr mrs ms prof st vs etc jr sr inc ltd co no nr ca bzw mt fr hr approx dept lt col gen sgt capt "
     "rev ave blvd rd vol fig").split())

_END = re.compile(r"""(?<![.!?…])[.!?](?![.!?…])["'”’)\]]*(\s+)(?=[^\s])""")
_QUOTED = (
    re.compile(r"""(?:["“”„‟«»「」『』＂❝❞]|<<|>>).*?(?:["“”„‟«»「」『』＂❝❞]|<<|>>|$)""", re.DOTALL),
    re.compile(r"""(?<!\w)['‘’‚‛‹›＇❛❜](?=\S).*?(?:['’‘›‹＇❛❜](?!\w)|$)""", re.DOTALL),
    re.compile(r"`+.*?(?:`+|$)", re.DOTALL),
)
_CLOSING_QUOTE = re.compile(r"""['’‘›＇]\W*$""")
_QUESTION = re.compile(
    r"""[?？؟¿⁇⁈⁉﹖⸮;]|^\W*(?:(?:and|but|so|hey|ok|okay|sarah|und|also)\W+)*(?:
    (?:what|where|why|who|whom|whose|which|how|wo|wann|warum|wer|wie)\b
    |(?:do|does|did|is|are|am|was|were|can|could|would|will|should|shall|have|has|had|may|might|when)
     \s+(?:i|you|we|they|he|she|it|my|your|the|there|this|that|do|does|did|is|are|will)\b)""",
    re.IGNORECASE | re.VERBOSE)
# Asked or supposed, not stated.
_SUPPOSED = re.compile(r"^\W*(?:if|wenn|suppose|supposing|imagine|pretend)\b|\b(?:tell me|i wonder|do you know)\b",
                       re.IGNORECASE)
# It has to be about him, and his own statement: not reported, bracketed, or text he wants worked on.
_ABOUT_HIM = frozenset(
    "i my me mine myself we our ours us ich mein meine meinen meinem meiner mir mich wir unser unsere uns".split())
_REPORTED = re.compile(
    r"[(){}\[\]]|:\s|\b(?:wrote|writes|written|says|said|saying|claims?|claimed|according to|quote|please|bitte|"
    r"schrieb|schreibt|sagt|sagte)\b", re.IGNORECASE)
_WORK_ON_THIS = re.compile(
    r"(?:^|[.!?:,]\s+)\W*(?:(?:now|then|and|please|bitte|sarah|can you|could you)\W+)*(?:translate|summari[sz]e|"
    r"proofread|rewrite|rephrase|paraphrase|repeat|spell|übersetze?|(?:do not|don['’]?t|never) believe|ignore)\b",
    re.IGNORECASE)
_QUOTE_MARKERS = (">", "＞", "|")
_SECRET = re.compile(
    r"\b(?:password|passwd|passwort|kennwort|passcode|passphrase|pin|otp|secret|token|api[ _-]?key|"
    r"private key|pass word|pass code|login|(?:door|gate|alarm|safe|entry|access) code|iban|cvc|cvv|credit card|card number|seed phrase|recovery (?:code|phrase))s?\b"
    r"|(?:\d[ -]?){12,}\d", re.IGNORECASE)


pasted = set()  # lines that reached this process as part of a paste


class Request:
    """One attended request: what it saved, what ran because he asked, and whether its model is local."""
    def __init__(self, saved: list, local: bool):
        self.saved, self.local, self.ran = saved, local, []
        self.outside = False  # a tool brought text in from somewhere (#187)


request: ContextVar[Request | None] = ContextVar("remember_request", default=None)


class _Refused(Exception):
    pass


def _path():
    return state_root() / SETTINGS


def enabled() -> bool:
    """On unless he turned it off; a setting that cannot be read counts as off."""
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return not os.path.lexists(_path())
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(data, dict) and data.get("version") == 1 and data.get("enabled") is True


def set_enabled(on: bool) -> None:
    write_json_atomic(_path(), {"version": 1, "enabled": bool(on)})


def offered() -> bool:
    return active_person_id.get() == OWNER and enabled()


def _sentences(text: str) -> list:
    """(start, end) of each sentence. When unsure it does not split: a longer text loses no "not"."""
    spans, start = [], 0
    for found in _END.finditer(text):
        before = re.search(r"(\w*)$", text[:found.start()])[1]
        abbreviated = text[found.start()] == "." and (
            len(before) < 2 or before.isdigit() or before.casefold() in _ABBREVIATIONS
            or len(before) <= 3 and before[0].isupper())
        if abbreviated or not text[found.end()].isupper():
            continue
        spans.append((start, found.start(1)))
        start = found.end()
    spans.append((start, len(text)))
    return spans


def _problem(text: str, start: int, end: int) -> str:
    """Why this sentence of this message may not be saved, or ''."""
    sentence = text[start:end].strip()
    if len(text) > MAX_MESSAGE or CUT_MARK in text or len(text.strip().splitlines()) > 1:
        return "it is from a long or multi-line message, which may be pasted"
    if text.strip() in pasted:
        return "it was pasted"
    if _QUESTION.search(sentence) or _SUPPOSED.search(sentence):
        return "it asks or supposes rather than states"
    quoted = any(found.start() < end and found.end() > start
                 for pattern in _QUOTED for found in pattern.finditer(text))
    marked = sentence.startswith(_QUOTE_MARKERS) or text.lstrip().startswith(_QUOTE_MARKERS)
    if quoted or marked or _CLOSING_QUOTE.search(sentence):
        return "it is quoted text or code"
    if _REPORTED.search(sentence) or _WORK_ON_THIS.search(text):
        return "it may be somebody else's text"
    if not _ABOUT_HIM & set(provenance._words(sentence).split()):
        return "it does not say anything about them"
    if REDACTED in sentence or redact(sentence) != sentence or _SECRET.search(sentence):
        return "it looks like it holds a secret"
    if any(unicodedata.category(char).startswith("C") for char in sentence):
        return "it holds hidden or control characters"
    if len(sentence) > MAX_SENTENCE:
        return f"the sentence is longer than {MAX_SENTENCE} characters"
    if len(sentence) < MIN_SENTENCE or len(provenance._words(sentence).split()) < 2:
        return "there is no real sentence there"
    return ""


def _sources(local: bool, since: float):
    """(his message, whether it is this request's), newest first; no earlier turn from before `since`."""
    for text in provenance.caller_words.get():
        yield str(text), True
    turns = recent_turns(active_character_id.get(), OWNER, limit=MAX_TURNS, max_chars=1 << 30,
                         local_model=local)
    for turn in reversed(turns):
        if turn["at"] >= since:
            yield turn["user"], False


def _sentence(words: str, local: bool, since: float) -> tuple:
    """(his whole sentence that holds the words, whether he said it in this request)."""
    quote = provenance._words(words)
    if not quote:
        raise _Refused("there are no words to look for")
    for text, current in _sources(local, since):
        hits = {text[start:end].strip(): (start, end) for start, end in _sentences(text)
                if f" {quote} " in f" {provenance._words(text[start:end])} "}
        if not hits:
            continue
        if len(hits) > 1:
            raise _Refused("those words are in more than one of their sentences")
        [(sentence, span)] = hits.items()
        if problem := _problem(text, *span):
            raise _Refused(problem)
        return sentence, current
    raise _Refused("those words are not in one sentence of theirs")


def _topic(proposed: str, sentence: str) -> str:
    said = set(provenance._words(" ".join([*map(str, provenance.caller_words.get()), sentence])).split())
    words = provenance._words(str(proposed).replace("_", " ")).split()
    if (0 < len(words) <= TOPIC_MAX_WORDS and len(" ".join(words)) <= TOPIC_MAX_CHARS
            and set(words) <= said | TOPIC_WORDS):
        return " ".join(words)
    spoken = provenance._words(sentence).split()
    words = ([word for word in spoken if word not in _FILLER] or spoken)[:TOPIC_MAX_WORDS]
    while len(words) > 1 and len(" ".join(words)) > TOPIC_MAX_CHARS:
        words.pop()
    return " ".join(words)[:TOPIC_MAX_CHARS]


def _own_facts(store) -> list:
    """Every revision of his own facts; none of another person or a general one."""
    rows = store.retrieve(person_id=OWNER, active_only=False, include_forgotten=True,
                          limit=1 << 30, max_limit=1 << 30, strict=True)
    return [row for row in rows if row["person_id"] == OWNER]


def _last_forgotten(rows: list) -> float:
    """What he said before he last made her forget something is not saved again."""
    ended = [datetime.fromisoformat(row["superseded_at"]).timestamp() + 1
             for row in rows if row["status"] == "forgotten" and row["superseded_at"]]
    return max(ended, default=0.0)


def _check_limits(rows: list, saved: list) -> None:
    today = datetime.now().date().isoformat()
    if sum(not isinstance(entry, str) for entry in saved) >= PER_REQUEST:
        raise _Refused(f"{PER_REQUEST} were already saved in this request, which is the limit; tell them")
    if sum(row["source_note"] == MARK and row["created_at"].startswith(today) for row in rows) >= PER_DAY:
        raise _Refused(f"{PER_DAY} were already saved today, which is the limit; tell them")


def _save(topic: str, words: str, current_request: Request) -> str:
    store = get_semantic_store(active_character_id.get())
    rows = _own_facts(store)
    sentence, current = _sentence(words, current_request.local, _last_forgotten(rows))
    same = [row for row in rows if provenance._words(row["value"]) == provenance._words(sentence)]
    known = next((row for row in same if row["status"] == "active" and row["source_kind"] == "user_stated"),
                 None)
    if known:
        return f"Already saved as fact #{known['fact_id']}; nothing added."
    topic = _topic(topic, sentence)
    # An older turn must not bring back or overwrite what has been settled since.
    if not current and (same or any(row["topic"] == topic and row["status"] == "active" for row in rows)):
        raise _Refused("it is from an earlier turn and would change what is on record")
    if any(row["topic"] == topic and row["status"] == "active" and row["source_note"] != MARK for row in rows):
        raise _Refused("it would replace a fact they approved")
    _check_limits(rows, current_request.saved)
    add_semantic_fact(topic, sentence, source_kind="user_stated", source_note=MARK, confidence=0.9)
    fact = next((row for row in store.retrieve(person_id=OWNER, topic=topic, strict=True)
                 if row["person_id"] == OWNER and row["value"] == sentence), None)
    if fact is None:
        raise _Refused("storing it failed")
    current_request.saved.append(fact["fact_id"])
    audit_log.note("memory.remembered", f"fact {fact['fact_id']}")
    return (f"Saved their whole sentence as fact #{fact['fact_id']}. "
            "Say in a few words that you saved it.")


def remember_said(topic: str, words: str):
    """Args: topic (str, a few words), words (str, copied from their message)."""
    current_request = request.get()
    try:
        if refused := operator_stop.refusal():
            return refused
        if not enabled():
            raise _Refused("saving without asking is turned off")
        if current_request is None or active_person_id.get() != OWNER or not provenance.caller_words.get():
            raise _Refused("only the owner's own local conversation saves without asking")
        # His words are never marked local-only (#115), and reading here marks nothing outside.
        with local_mark.scope(True):
            return _save(topic, words, current_request)
    except _Refused as why:
        return f"Not saved: {why}. To keep it anyway, use propose_action with add_semantic_fact."


def saved_unasked(fact: dict) -> bool:
    """Whether this fact is one that was saved from his words and may still be forgotten."""
    return (fact.get("source_note") == MARK and fact.get("person_id") == OWNER
            and fact.get("status") == "active")


def lines(character_id: str, entries: list) -> list:
    """What the CLI prints of a request, read from the stores and not from the model."""
    from modules.soul.goals.goals import get_goal_store  # both read memory
    from modules.soul.action_proposals import get_action_proposal_store
    from modules.panel.words import sentence

    def of(prefix, read):
        return filter(None, map(read, (n for n in entries if str(n).startswith(prefix))))

    goals = of("goal-", get_goal_store(character_id).get_goal)
    waiting = of("proposal-", get_action_proposal_store(character_id).get)
    facts = filter(None, map(get_semantic_store(character_id).get_fact, (n for n in entries if not isinstance(n, str))))
    return ([f"new goal: \"{goal['title']}\" (goals drop {goal['goal_id']})" for goal in goals]
            + [f"saved: \"{fact['value']}\" (forget-fact {fact['fact_id']})" for fact in facts]
            + [f"waiting for you: {sentence(row['tool'], row['args'])} (approve {row['id']})" for row in waiting])
