from modules.memory import local_mark
from modules.memory.provenance import said_by_caller
from modules.soul.identity_state import opinions as rules
from modules.soul.identity_state.identity_state import (
    active_character_id,
    active_person_id,
    get_identity_state,
    of_someone_else,
)
from modules.soul.person_profiles import get_person_profile_store


def _identity():
    """Resolves the IdentityState for whichever character's tool-call loop is
    currently running (see active_character_id in identity_state.py), instead
    of always operating on Sarah's regardless of who's actually speaking."""
    return get_identity_state(active_character_id.get())


def form_opinion(topic: str, opinion: str, reasoning: str = "", kind: str = "", rests_on: str = ""):
    """Records the character's opinion on a topic, persisted independent of the LLM - use
    this instead of just saying an opinion, so it's still theirs next time it comes up.
    A different opinion waits for the owner unless reasoning and a newer source come with it.
    Args: topic (str), opinion (str), reasoning (str, optional), kind (fact, view, taste or
    unsure), rests_on ("fact:<id>" or "episode:<id>"; a fact needs one)."""
    return " ".join(_identity().form_opinion(topic, opinion, reasoning, kind, rests_on))


def get_opinion(topic: str):
    """Retrieves the character's previously formed opinion on a topic, if any. Args: topic (str)."""
    o = _identity().get_opinion(topic)
    if o and local_mark.visible([o]).kept:
        return local_mark.note(1, "opinion", "opinions")
    return o["opinion"] if o else f"No opinion formed yet on '{topic}'."


def _grounds(value, why, rests_on) -> tuple:
    """(why, basis, note). The basis is a record the runtime found, or this talk, never free text."""
    why = " ".join(str(why).split())[:rules.MAX_WHY]
    _, basis, _, notes = rules.classify(active_character_id.get(), active_person_id.get(), "", rests_on)
    if not basis and said_by_caller(value):
        basis = "conversation"
    return why, basis, "".join(f" {note}" for note in notes)


def add_interest(interest: str, why: str = "", rests_on: str = ""):
    """Adds something to the character's persistent interests. Args: interest (str),
    why (str, optional, short), rests_on (optional, "fact:<id>" or "episode:<id>")."""
    why, basis, note = _grounds(interest, why, rests_on)
    if not _identity().add_interest(interest, dated=True, why=why, basis=basis):
        return f"Nothing was added: the owner removed '{interest}'."
    return f"Added '{interest}' to interests." + note


def add_dislike(dislike: str, why: str = "", rests_on: str = ""):
    """Adds something to the character's persistent dislikes. Args: dislike (str),
    why (str, optional, short), rests_on (optional, as for add_interest)."""
    why, basis, note = _grounds(dislike, why, rests_on)
    if not _identity().add_dislike(dislike, dated=True, why=why, basis=basis):
        return f"Nothing was added: the owner removed '{dislike}'."
    return f"Added '{dislike}' to dislikes." + note


def add_relationship_note(note: str):
    """Records a note about the relationship with the operator - an inside joke, a
    preference they mentioned, an ongoing thread worth remembering. Args: note (str)."""
    person = active_person_id.get()
    if of_someone_else(person):
        if not person:
            return "Refused: nobody is talking."
        kept = get_person_profile_store(active_character_id.get()).add_relationship_note(
            person, note, source="conversation")
        return ("Noted for the person you are talking with." if kept
                else "Nothing was added: the owner removed or replaced that note.")
    if not _identity().add_relationship_note(note):
        return "Nothing was added: the owner removed or replaced that note."
    return "Relationship note recorded."


def add_goal(goal: str):
    """Adds a persistent goal the character is working toward. Args: goal (str)."""
    _identity().add_goal(goal)
    return f"Added goal: {goal}"


def complete_goal(goal: str):
    """Marks an active goal as done. Args: goal (str, must match an existing active goal)."""
    ok = _identity().complete_goal(goal)
    return f"Marked goal complete: {goal}" if ok else f"No active goal matching '{goal}' found."


def get_identity_summary():
    """Returns durable character preferences, opinions, and relationship notes.
    Active goals are rendered through the goal store or its legacy fallback."""
    return _identity().summary()
