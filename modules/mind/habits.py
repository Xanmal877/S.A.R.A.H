"""What her rules count about him: what he comes back to, and how he is with her.

Kept in his profile, never shown to a model: content words and counts, not his sentences."""
import re
from datetime import date, datetime, timedelta

from modules.memory import local_mark, recall
from modules.memory.episode_source import digest
from modules.memory.semantic_memory import get_semantic_store
from modules.mind.rules import RULES
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID
from modules.soul.person_profiles import get_person_profile_store

OWN = RULES["own"]
TOPIC, HABITS = RULES["topic"], RULES["habits"]
_DULL = frozenset(TOPIC["dull"].split())


def edit(character: str):
    return get_person_profile_store(character)._edit(OWNER_PERSON_ID)


def of(profile: dict) -> dict:
    rows = profile.setdefault("habits", {})
    for name, empty in (("topics", []), ("days", {}), ("firsts", []), ("run", {}), ("asked", []),
                        ("notes", {}), ("thrown", [])):
        rows.setdefault(name, empty)
    return rows


def content_words(text: str) -> list:
    words = (word for word in recall.terms(text.replace("'", "").replace("\u2019", ""))
             if len(word) >= TOPIC["min_letters"] and not word.isdigit() and word not in _DULL)
    return list(words)[:TOPIC["most_per_talk"]]


def part_of_day(moment: datetime) -> str:
    parts = HABITS["coming"]["parts"]
    return next((name for hour, name in reversed(parts) if moment.hour >= hour), parts[-1][1])


def _since(day: date, days: int) -> str:
    return (day - timedelta(days=days - 1)).isoformat()


def tally(rows: dict, moment: datetime, kinds: set, text: str, local_only: bool) -> None:
    day = moment.date().isoformat()
    counts = rows["days"].setdefault(day, {"talks": 0, "hours": {}})
    counts["talks"] += 1
    part = part_of_day(moment)
    counts["hours"][part] = counts["hours"].get(part, 0) + 1
    for name, wanted in HABITS["counts"].items():
        if kinds & set(wanted):
            counts[name] = counts.get(name, 0) + 1
    if re.search(r"\bplease\b", text, re.IGNORECASE):
        counts["please"] = counts.get("please", 0) + 1
    if local_only:
        counts[local_mark.FIELD] = True
    oldest = _since(moment.date(), HABITS["keep_days"])
    rows["days"] = {key: value for key, value in rows["days"].items() if key >= oldest}
    words = [] if kinds & set(TOPIC["skip_kinds"]) else content_words(text)
    if words:
        rows["topics"].append({"at": moment.isoformat(timespec="seconds"), "sha": digest(text), "words": words,
                               **({local_mark.FIELD: True} if local_only else {})})
    oldest = _since(moment.date(), TOPIC["days"])
    rows["topics"] = [row for row in rows["topics"] if row["at"][:10] >= oldest]


def recurring(rows: dict) -> tuple:
    """(words he keeps coming back to, the talks that show it), or ([], [])."""
    talks = {}
    for row in rows["topics"]:
        for word in row["words"]:
            talks.setdefault(word, {})[row["at"], row["sha"]] = row
    due = {word: found for word, found in talks.items()
           if len(found) >= TOPIC["talks"] and len({row["at"][:10] for row in found.values()}) >= TOPIC["on_days"]
           and word not in rows["asked"]}
    if not due:
        return [], []
    first = min(due, key=lambda word: (-len(due[word]), word))
    along = sorted((word for word in due if word != first and len(due[word].keys() & due[first].keys()) >= 2),
                   key=lambda word: (-len(due[word]), word))
    shown = list(due[first].values())
    said = list(dict.fromkeys(word for row in shown for word in row["words"]))
    return sorted([first, *along[:TOPIC["words"] - 1]], key=said.index), shown


def _open_questions(store) -> list:
    rows = store.retrieve(person_id=OWNER_PERSON_ID, active_only=False, limit=1 << 30, max_limit=1 << 30)
    return [row for row in rows if row["source_note"] == OWN and row["status"] == "hypothesis"]


def wonder(character: str, rows: dict, moment: datetime):
    """At most one new open question of hers a day: (id, sentence) or None."""
    store, day = get_semantic_store(character), moment.date().isoformat()
    words, talks = recurring(rows)
    if not words:
        return None
    held = _open_questions(store)
    if len(held) >= TOPIC["open"] or any(row["created_at"].startswith(day) for row in held):
        return None
    value = TOPIC["value"].format(words=", ".join(words))
    evidence = {"words": words, "talks": [{"at": row["at"], "sha256": row["sha"]} for row in talks]}
    with local_mark.scope(True, any(row.get(local_mark.FIELD) for row in talks)):
        number = store.wonder(TOPIC["topic"].format(word=" ".join(words)), value, person_id=OWNER_PERSON_ID,
                              source_note=OWN, metadata=evidence, created_at=moment.isoformat())
    if number is None:
        return None
    rows["asked"] += words
    return number, value


def _step(count: float, steps: list) -> int:
    return sum(count >= least for least in steps)


def _coming(window: dict) -> str:
    rule = HABITS["coming"]
    talks = sum(row["talks"] for row in window.values())
    if talks < rule["talks"]:
        return ""
    hours = {name: sum(row["hours"].get(name, 0) for row in window.values()) for _, name in rule["parts"]}
    part = max(hours, key=hours.get)
    line = rule["part"].format(part=part) if hours[part] >= talks * rule["share"] else rule["none"]
    days = [date.fromisoformat(day) for day in sorted(window)]
    gap = max(((later - earlier).days - 1 for earlier, later in zip(days, days[1:])), default=0)
    if step := _step(gap, rule["away"]):
        line += " " + rule["gone"].format(days=rule["away"][step - 1])
    return line


def wanted_notes(rows: dict, today: date) -> dict:
    """{measure: the note its count asks for now, or ''}."""
    oldest = _since(today, HABITS["window_days"])
    window = {day: row for day, row in rows["days"].items() if day >= oldest}
    wanted = {}
    for name, rule in HABITS["notes"].items():
        step = _step(sum(row.get(name, 0) for row in window.values()), rule["steps"])
        wanted[name] = rule["text"][step - 1] if step else ""
    wanted["coming"] = _coming(window)
    return wanted


def note(profile: dict, rows: dict, today: date, local_only: bool) -> list:
    """Rewrite the notes whose step changed; one he removed or corrected stays his. [(id, text)]."""
    changed, held = [], profile["relationship_notes"]
    for name, text in wanted_notes(rows, today).items():
        mine = rows["notes"].get(name, {})
        if text == mine.get("text", ""):
            continue
        old = next((row for row in held if row.get("id") == mine.get("id")), None)
        if mine and (old is None or old.get("source") != OWN):
            continue
        if old is not None:
            held.remove(old)
        if not text:
            del rows["notes"][name]
            continue
        number = f"rule-{name}"
        record = {"note": text, "source": OWN, "source_kind": "inferred", "confidence": 0.9,
                  "recorded_at": datetime.combine(today, datetime.min.time()).isoformat(), "id": number}
        if local_only or (old or {}).get(local_mark.FIELD):
            record[local_mark.FIELD] = True
        held.append(record)
        rows["notes"][name] = {"id": number, "text": text}
        changed.append((number, text))
    return changed


def forget_quoting(character: str, texts: list) -> None:
    """What was forgotten leaves no word in the counts and no question of hers built on it."""
    gone = {word for text in texts if isinstance(text, str) for word in content_words(text)}
    if not gone:
        return
    store = get_semantic_store(character)
    for row in _open_questions(store):
        if gone & set((row["metadata"] or {}).get("words", ())):
            store.forget_fact(row["fact_id"], "what it was built on was forgotten")
    if not (get_person_profile_store(character).get_profile(OWNER_PERSON_ID) or {}).get("habits"):
        return
    with edit(character) as profile:
        rows = of(profile)
        for row in rows["topics"]:
            row["words"] = [word for word in row["words"] if word not in gone]
        rows["topics"] = [row for row in rows["topics"] if row["words"]]
        rows["asked"] = [word for word in rows["asked"] if word not in gone]
