"""Forgetting a person: the profile, the talk, and her own moments and open questions about them."""
from modules.memory import forget_record, passages
from modules.memory.conversation import forget_conversation
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.memory.sqlite_reader import read_rows
from modules.mind import habits
from modules.mind.rules import RULES
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID
from modules.soul.person_profiles import get_person_profile_store

_NAME_LETTERS = 3
_MARKS = ".,!?;:\"'()"


def names_of(character, person_id: str) -> list:
    """Every word of the person's name that is long enough to tell them by."""
    profile = get_person_profile_store(character).get_profile(person_id) or {}
    return [word for word in str(profile.get("display_name") or "").split() if len(word) >= _NAME_LETTERS]


def _about(person_id: str, names: list, row_person, text) -> bool:
    if person_id == OWNER_PERSON_ID:
        return False
    said = {word.strip(_MARKS).removesuffix("'s").casefold() for word in str(text).split()}
    return row_person == person_id or bool(said & {name.casefold() for name in names})


def _her_own(character, person_id: str, names: list, before: str) -> int:
    """Her rules' moments and open questions about them; returns how many went."""
    episodes, facts = get_episodic_store(character), get_semantic_store(character)
    gone = 0
    for row in read_rows(episodes.storage_path,
                         "SELECT id, person_id, content, source, recorded_at FROM episodes WHERE character_id=?",
                         [character], strict=True):
        if (row["source"] in (RULES["own"], RULES["his"]) and (not before or row["recorded_at"] < before)
                and _about(person_id, names, row["person_id"], row["content"])):
            gone += episodes.forget_episode(row["id"], "about a forgotten person")
    for row in read_rows(facts.storage_path,
                         "SELECT fact_id, person_id, value, source_note, status, created_at FROM facts "
                         "WHERE character_id=?", [character], strict=True):
        if (row["source_note"] == RULES["own"] and row["status"] == "hypothesis"
                and (not before or row["created_at"] < before)
                and _about(person_id, names, row["person_id"], row["value"])):
            gone += facts.forget_fact(row["fact_id"], "about a forgotten person")
    return gone


def forget(character, person_id: str, names: list = None, before: str = "") -> dict:
    """{"found": had a profile, "turns", "kept": passages, "moments": her own records that went}.
    With `before` (a replay) only what was recorded earlier goes."""
    names = names_of(character, person_id) if names is None else names
    moments = _her_own(character, person_id, names, before)
    if names and person_id != OWNER_PERSON_ID:
        habits.forget_quoting(character, names)
    kept = passages.forget(get_episodic_store(character), person_id)
    turns = forget_conversation(character, person_id)
    found = get_person_profile_store(character).forget_person(person_id)
    if found or turns or kept or moments:
        forget_record.note(character, "person", names, person_id)
    return {"found": found, "turns": turns, "kept": kept, "moments": moments}
