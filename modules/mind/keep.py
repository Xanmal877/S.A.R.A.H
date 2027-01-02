"""What she remembers is chosen here, by her own rules and never by a model (#191).

`after` takes one attended exchange of the owner's and keeps what the rules find worth it; `consolidate`
joins a finished day's moments about the same thing."""
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime

from modules import operator_stop
from modules.memory import local_mark, project_scope, provenance, recall, remember
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store, source_kind_label
from modules.mind import associations, habits, relations
from modules.mind.rules import RULES
from modules.redaction import redact
from modules.soul import pain
from modules.soul.action_proposals.action_proposals import get_risk_category
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, active_character_id, active_person_id
from modules.soul.person_profiles import get_person_profile_store

logger = logging.getLogger("Keep")

MOMENT, RECALL = RULES["moment"], RULES["recall"]
OURS = (RULES["own"], RULES["his"])
# No model is offered these on the operator's path; his explicit orders stay deeds of hers.
MODEL_WRITES_NO_MORE = frozenset(RULES["model_writes_no_more"])
_LASTING = re.compile(RULES["lasting"], re.IGNORECASE)
_PASSING = re.compile(RULES["passing"], re.IGNORECASE)


@dataclass(frozen=True)
class Kept:
    what: str  # fact, moment, question or note
    id: object
    text: str


class Memory(str):
    """A thing she remembers, as a talk reads it: the words and in brackets where they come from."""
    def __new__(cls, text: str, source: str, at: str, number: int = None):
        made = super().__new__(cls, f"{text} ({source})")
        made.text, made.source, made.at, made.id = text, source, at, number
        return made


def field(entry, name: str) -> str:
    """Of a Heard entry, given as ears' object or as a dict."""
    found = entry.get(name) if isinstance(entry, dict) else getattr(entry, name, "")
    return found or ""


def _own_words(text: str) -> str:
    """His message as it may be kept: '' for a paste, a long or multi-line text, or a secret."""
    text = text.strip()
    if (text in remember.pasted or len(text) > remember.MAX_MESSAGE or "\n" in text or redact(text) != text
            or remember._SECRET.search(text)):
        return ""
    return text


def _facts(character: str, text: str) -> list:
    """What he states about himself, through remember.py's own rules."""
    kept, saying = [], remember.Request([], True)
    tokens = [(variable, variable.set(value)) for variable, value in (
        (active_character_id, character), (active_person_id, OWNER_PERSON_ID),
        (provenance.caller_words, (text,)), (remember.request, saying))]
    try:
        for start, end in remember._sentences(text):
            sentence = text[start:end].strip()
            if _LASTING.search(sentence) and not _PASSING.search(sentence) and not pain.said(sentence):
                before = len(saying.saved)
                remember.remember_said("", sentence.rstrip(".!"))
                kept += [Kept("fact", number, sentence) for number in saying.saved[before:]]
    finally:
        for variable, token in tokens:
            variable.reset(token)
    return kept


def _deed_name(tool: str, args: dict) -> str:
    value = next((str(value) for value in (args or {}).values() if value), "")
    return redact(" ".join([tool.replace("_", " "), value[:80]]).strip())


def _signals(talk: dict, kinds: set) -> dict:
    """{kind of moment: its weight} of this exchange."""
    found = {kind: MOMENT["kinds"][kind] for kind in kinds if kind in MOMENT["kinds"]}
    if take := MOMENT["takes"].get(talk["take"] or talk["feeling"]):
        found["feeling"] = take
    for tool, _, state, *_ in talk["deeds"]:
        if state in ("failed", "refused"):
            found[f"failed {tool}"] = MOMENT["deed_failed"]
        elif tool in MOMENT["promise_tools"]:
            found["a promise given"] = MOMENT["promise_given"]
        elif tool in MOMENT["promise_broken_tools"]:
            found["a promise broken"] = MOMENT["promise_given"]
        elif get_risk_category(tool) != "readonly":
            found[f"did {tool}"] = MOMENT["deed_mattered"]
    if talk["stance"] == "later" and "request" in kinds:
        found["a promise given"] = MOMENT["promise_given"]
    return found


def _score(rows: dict, moment: datetime, signals: dict) -> int:
    run = rows["run"]
    near = run and (moment - datetime.fromisoformat(run["at"])).total_seconds() <= MOMENT["long_talk_gap_min"] * 60
    rows["run"] = {"at": moment.isoformat(timespec="seconds"), "n": run["n"] + 1 if near else 1}
    score = sum(signals.values())
    if rows["run"]["n"] == MOMENT["long_talk_turns"]:
        score += MOMENT["long_talk"]
    firsts = [kind for kind in signals if kind != "feeling" and kind not in rows["firsts"]]
    rows["firsts"] += firsts
    return score + (MOMENT["first"] if firsts else 0)


def _content(talk: dict, words: str) -> str:
    parts = [MOMENT["said"].format(words=words) if words else MOMENT["nothing"]]
    parts += [MOMENT["states"].get(state, MOMENT["states"]["failed"]).format(deed=_deed_name(tool, args))
              for tool, args, state, *_ in talk["deeds"]]
    parts.append(MOMENT["stances"].get(talk["stance"], ""))
    return " ".join(filter(None, parts))


def moments(store, day: str = "") -> list:
    """Her rules' own episodes, of one day or all, oldest first."""
    rows = store.retrieve(person_id=OWNER_PERSON_ID, since=day or None, until=day or None,
                          limit=1 << 30, max_limit=1 << 30, rank="recency")
    return sorted((row for row in rows if row["source"] in OURS and row["person_id"] == OWNER_PERSON_ID),
                  key=lambda row: (row["recorded_at"], row["id"]))


def _make_room(store, day: str, words: str, score: int) -> bool:
    """False when the day holds enough that is at least as strong; the weakest give way."""
    held = moments(store, day)
    same = [row for row in held if words and row["metadata"]["words"].casefold() == words.casefold()]
    rivals = same or (held if len(held) >= MOMENT["per_day"] else [])
    if not rivals:
        return True
    weakest = min(rivals, key=lambda row: (row["metadata"]["score"], row["id"]))
    if weakest["metadata"]["score"] >= score:
        return False
    store.forget_episode(weakest["id"], "gave way to a stronger moment of that day")
    return True


def _moment(talk: dict, moment: datetime, words: str, kinds: set, score: int) -> list:
    store = get_episodic_store(talk["character"])
    if score < MOMENT["threshold"] or not _make_room(store, moment.date().isoformat(), words, score):
        return []
    content = _content(talk, words)
    about = {"score": score, "words": words, "kinds": sorted(kinds), "pain": "pain" in kinds,
             "bad": bool(kinds & set(MOMENT["bad"])), "tools": sorted({deed[0] for deed in talk["deeds"]})}
    number = store.record("conversation", content, source=RULES["his"] if words else RULES["own"],
                          person_id=OWNER_PERSON_ID, confidence=0.9, salience=min(1.0, score / 12),
                          metadata=about, recorded_at=moment.isoformat(timespec="microseconds"),
                          source_kind="user_stated" if words else "tool_evidence",
                          local_only=local_mark.on())
    return [] if number is None else [Kept("moment", number, content)]


def _counted(talk: dict, moment: datetime, words: str, kinds: set, local_only: bool) -> list:
    """The counts, and what follows from them: a moment, an open question, the notes about him."""
    with local_mark.scope(True, False), habits.edit(talk["character"]) as profile:
        rows = habits.of(profile)
        habits.tally(rows, moment, kinds, words, local_only)
        score = _score(rows, moment, _signals(talk, kinds))
        with local_mark.scope(True, local_only):
            kept = _moment(talk, moment, words, kinds, score)
        if question := habits.wonder(talk["character"], rows, moment):
            kept.append(Kept("question", *question))
        kept += [Kept("note", *pair) for pair in habits.note(profile, rows, moment.date(), local_only)]
    return kept


def _same_thing(one: dict, other: dict) -> bool:
    shared = set(habits.content_words(one["metadata"]["words"])) & set(
        habits.content_words(other["metadata"]["words"]))
    return len(shared) >= (1 if set(one["metadata"]["tools"]) & set(other["metadata"]["tools"]) else 2)


def consolidate(character: str, now: datetime = None) -> int:
    """By night, for every finished day: of her moments about one thing only the strongest stays,
    the earliest of equals. Returns how many gave way."""
    store, today = get_episodic_store(character), (now or datetime.now()).date().isoformat()
    kept, gone = [], 0
    held = [row for row in moments(store) if row["recorded_at"][:10] < today]
    for row in sorted(held, key=lambda row: (-row["metadata"]["score"], row["recorded_at"])):
        keeper = next((other for other in kept if other["recorded_at"][:10] == row["recorded_at"][:10]
                       and _same_thing(other, row)), None)
        if keeper is None:
            kept.append(row)
        else:
            gone += store.forget_episode(row["id"], f"joined into episode {keeper['id']}")
    return gone


def _say(row: dict) -> str:
    return " ".join(re.findall(r"\w+", str(row).casefold()))


def _both(one: dict, other: dict) -> Memory:
    first, second = _fact(one), _fact(other)
    made = Memory(RECALL["two"].format(one=first.text, source=first.source, day=_day(first.at),
                                       other=second.text, other_day=_day(second.at)),
                  second.source, one["created_at"])
    made.topic, made.sides = one["topic"], (first, second)
    made.values = (one["value"], other["value"])
    return made


def _facts_once(facts: list) -> list:
    """His visible conflict takes one row; his statement leads, otherwise the newer side does."""
    found = []
    for row in facts:
        guess = row.get("hypothesis_detail")
        if guess and row["person_id"] == OWNER_PERSON_ID:
            one, other = sorted((row, guess), reverse=True,
                                key=lambda side: (side["source_kind"] == "user_stated", side["created_at"]))
            found.append((one, _both(one, other)))
        else:
            found.append((row, _fact(row)))
    return found


def _once(facts: list, episodes: list) -> tuple:
    """The same thing in a fact, a memory and an open question of hers comes back once."""
    said = {_say(row["value"]) for row, _ in facts}
    episodes = [row for row in episodes
                if _say((row["metadata"] or {}).get("words") or row["content"]) not in said]
    held = set(" ".join([*(_say(row["value"]) for row, _ in facts if row["status"] == "active"),
                         *(_say(row["content"]) for row in episodes)]).split())
    facts = [(row, memory) for row, memory in facts
             if not (row["status"] == "hypothesis" and (words := (row["metadata"] or {}).get("words"))
                     and set(words) <= held)]
    return [memory for _, memory in facts], episodes


def which_to_ask(tool: str, args: dict, memories: list) -> str:
    """Her question, when a deed she is about to do hangs on something she holds two ways; else ''."""
    if get_risk_category(tool) == "readonly":
        return ""
    wanted = set(recall.terms(" ".join(map(str, (args or {}).values()))))
    for memory in memories:
        if not getattr(memory, "sides", None):
            continue
        one, other = (set(recall.terms(value)) for value in memory.values)
        topic = set(recall.terms(memory.topic))
        if topic and topic <= wanted or wanted & (one ^ other):
            first, second = (value.rstrip(".") for value in memory.values)
            return RECALL["which"].format(one=first, other=second)
    return ""


def _query(heard, text: str) -> str:
    entries = [heard] if isinstance(heard, str) else heard or []
    parts = [text]
    for entry in entries:
        if isinstance(entry, str):
            parts.append(entry)
        else:
            parts += [field(entry, "about"), *map(str, (field(entry, "args") or {}).values())]
    return " ".join(filter(None, parts))


def _day(stamp: str) -> str:
    return datetime.fromisoformat(stamp).strftime("%b %-d")


def of_project(row: dict) -> str:
    """Whose it is, for what belongs to one of his projects (#195)."""
    return f" (project {row['project']})" if row.get("project") else ""


def _evidence(kind: str) -> str:
    return RECALL["stated"] if kind == "user_stated" else source_kind_label(kind)


def _fact(row: dict) -> Memory:
    how = _evidence(row.get("source_kind"))
    if row["status"] == "hypothesis":
        return Memory(row["value"], f"{RECALL['wonder']}; {how}", row["created_at"])
    return Memory(f"{row['topic']}: {row['value']}{of_project(row)}", how, row["created_at"])


def _episode(row: dict) -> Memory:
    at, kind = row["recorded_at"], row.get("source_kind")
    own = row.get("source") in OURS
    has_deeds = own and (row.get("metadata") or {}).get("tools")
    how = _evidence(kind)
    if relations.observed(row):
        how = 'direct observation'
    elif kind == "tool_evidence":
        # Her own moments without quoted words can also be tool-free conversations.
        how = source_kind_label(None) if own and not has_deeds else RECALL["receipt"]
    elif kind == "user_stated" and has_deeds:
        how = f"{how}; {RECALL['receipt']}"
    return Memory(row["content"] + of_project(row), RECALL["memory"].format(day=_day(at), source=how),
                  at, row["id"])


def _related(character, text, found, focus, most, scope):
    excluded = {memory.id for memory in found if memory.id is not None}
    try:
        project = next(iter(scope)) if len(scope) == 1 else ''
        links = associations.find(character, text, exclude=excluded, focus=focus, project=project)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        logger.warning("Could not follow a memory: %s", type(exc).__name__)
        return found
    for result in links:
        if result.episode:
            if len(found) >= most:
                continue
            memory = _episode(result.episode)
            if any(memory.text == direct.text for direct in found):
                continue
            found.append(memory)
        else:
            at = max(edge.at for edge in result.evidence)
            memory = Memory(result.text, 'unsettled' if result.rule == 'conflict' else 'I inferred', at)
            found.insert(0, memory)
        result.mark()
        memory.finding = result
    return found


def remembers(character: str, heard, text: str = "", *, focus=()) -> list:
    """What comes to her mind for these words: at most four of Memory, facts among them first.
    `heard` is ears' entries or plain words; `text` is his message when the caller has it."""
    terms = recall.terms(_query(heard, text))
    entries = [] if isinstance(heard, str) else heard or []
    kinds = {field(entry, "kind") for entry in entries if not isinstance(entry, str)}
    if kinds and kinds <= {'greeting', 'thanks', 'goodbye', 'yes', 'no'}:
        return []
    asks = not kinds or bool(kinds & set(RECALL["asking"]))
    terms[:] = [term for term in terms if term not in RECALL["no_subject"]]  # "good night" is about no night
    if not terms and not (asks and terms.period):
        return []
    most = RECALL["most"]
    store = get_semantic_store(character)
    scope = project_scope.asked(text or terms.text, character)
    facts = store.retrieve(person_id=OWNER_PERSON_ID, terms=terms, hypotheses=True, limit=most,
                           hypothesis_details=True, scope=scope)
    episodes = get_episodic_store(character).retrieve(person_id=OWNER_PERSON_ID, terms=terms, limit=most, scope=scope)
    if not asks:  # what hurt him comes up when he asks for it, never by a shared word
        episodes = [row for row in episodes if not ((row.get("metadata") or {}).get("pain") or pain.said(row["content"]))]
    known, episodes = _once(_facts_once(facts), episodes)
    found = known[:most - min(len(episodes), most // 2)]
    found += [_episode(row) for row in episodes]
    cue = text or (heard if isinstance(heard, str) else '')
    if (cue and not terms.period and not any(field(entry, 'deed') for entry in entries)
            and not kinds.intersection({'request', 'pain', 'silly favour', 'opinion asked'}) and not pain.said(cue)
            and not any(getattr(memory, 'sides', None) for memory in found)):
        found = _related(character, cue, found[:most], focus, most, scope)
    return found[:most]


def _may_throw(row: dict, now: float, thrown: set) -> bool:
    about = row["metadata"]
    return bool(about["words"] and not about["pain"] and not about["bad"] and not pain.said(about["words"])
                and row["id"] not in thrown
                and now - datetime.fromisoformat(row["recorded_at"]).timestamp() >= RECALL["throw_age_h"] * 3600)


def throwback(character: str, heard, text: str = "", *, hurting: bool = False, now: float = None):
    """One thing of an earlier talk to throw back at him, or None: never when he hurts, never a
    thing marked as pain, never twice in three days, never the same thing twice."""
    now = now or time.time()
    entries = [] if isinstance(heard, str) else heard or []
    query = _query(heard, text)
    if hurting or pain.said(query) or {field(entry, "kind") for entry in entries} & set(MOMENT["bad"]):
        return None
    profile = get_person_profile_store(character).get_profile(OWNER_PERSON_ID) or {}
    past = profile.get("habits", {}).get("thrown", [])
    if past and now - past[-1]["at"] < RECALL["throw_every_days"] * 86400:
        return None
    rows = [row for row in moments(get_episodic_store(character))
            if _may_throw(row, now, {entry["id"] for entry in past})]
    if not rows:
        return None
    wanted = recall.terms(query)
    best = max(rows, key=lambda row: (recall.shared(recall.terms(row["metadata"]["words"]), wanted),
                                      row["metadata"]["score"], row["recorded_at"]))
    with local_mark.scope(True, False), habits.edit(character) as stored:
        habits.of(stored)["thrown"].append({"at": now, "id": best["id"]})
    return Memory(best["content"], RECALL["thrown"].format(day=_day(best["recorded_at"])), best["recorded_at"],
                  best["id"])


def _exchange(talk: dict) -> dict:
    """The talk with every key, whichever of the two namings and deed shapes it came in."""
    talk = {"character": active_character_id.get(), "person": active_person_id.get() or OWNER_PERSON_ID,
            "heard": (), "take": "", "feeling": "", "stance": "", "deeds": (), "local_only": False, **talk}
    talk["text"] = str(talk.get("text") or talk.get("said") or "")
    talk["time"] = talk.get("time") or talk.get("at") or time.time()
    talk["deeds"] = [deed[:3] if len(deed) > 2 else (deed[0], {}, deed[1]) for deed in talk["deeds"]]
    return talk


def after(talk: dict) -> list:
    """Once after each attended exchange. Keys: text or said (his words), heard (ears' entries), take,
    feeling, stance, deeds [(tool, args, state, result)] or [(tool, state)], time or at (epoch seconds),
    local_only; character and person default to the caller's. Anybody but the owner leaves nothing.
    Never raises."""
    talk = _exchange(talk)
    if talk["person"] != OWNER_PERSON_ID or operator_stop.refusal():
        return []
    moment = datetime.fromtimestamp(talk["time"])
    words = _own_words(talk["text"])
    kinds = {field(entry, "kind") for entry in talk["heard"]}
    if pain.said(words):
        kinds.add("pain")
    local_only = bool(talk["local_only"]) or local_mark.on()
    kept = []
    for step in (lambda: _facts(talk["character"], words) if words else [],
                 lambda: _counted(talk, moment, words, kinds, local_only)):
        try:
            kept += step()
        except Exception as exc:  # noqa: BLE001 - memory must never change a talk
            logger.warning("Could not keep something: %s", type(exc).__name__)
    return kept
