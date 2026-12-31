"""
Typed, person-scoped relationship profile tools.

These read/write a *specific person's* structured profile (stable person IDs)
for whichever character is currently reasoning, resolved via
active_character_id - see modules/soul/person_profiles/. Each fact written
carries source + confidence + timestamp provenance so it is auditable.

Design note on add_relationship_note (the existing /modules/memory/identity_tools.py
tool): it appends free-text notes to the character's OWN identity_state under
no person and is unaffected. The person-scoped tools here are the structured,
per-person replacement. We deliberately do NOT try to auto-migrate old
identity-level notes into some guessed "default person" - there is no sound
default person to route them to, so they are preserved as-is.

These writing tools are NOT added to Discord's allowlist: writing relationship
profiles about real people from an externally-reachable, untrusted-input
surface needs an authorization design first (see discord/main.py
DISCORD_ALLOWED_TOOLS). The write tools stay in the trusted local registry only
until that design exists.
"""

import re

from modules.memory import local_mark, provenance, recall, remember
from modules.memory.provenance import caller_words, said_by_caller
from modules.soul.identity_state import active_person_id
from modules.soul.person_profiles import _active_store, waiting

_HOLDS_BACK = frozenset("no not never dont don t cannot won without unless except only but if stop "
                        "nicht kein keine nie niemals ohne nur aber wenn".split())
# A permitting sentence holds these, the boundary's name and the value, and nothing else.
_PERMITS = frozenset("yes yeah ok okay sure i you we me us my your our the a an this that it is are am do "
                     "may can to of with and now sarah use share take keep have allow allowed fine consent "
                     "agree go ahead".split())
_ASKS = frozenset("is are am do does did can could may might should would shall will".split())


OTHERS = "Refused: the current caller identity cannot be overridden."


def _not_the_caller(person_id) -> bool:
    """A bound caller reads and writes only their own profile; unbound is the trusted runtime."""
    person = active_person_id.get()
    return person is not None and person_id != person


def upsert_person_profile(person_id: str, display_name: str = "", source: str = "unknown",
                          confidence: float = 0.5, source_kind: str = "inferred", why: str = ""):
    """Create or update the profile for a specific person (stable person_id).
    Recorded under the current character only. Args: person_id (str, stable),
    display_name (str, optional), source (str, optional attribution),
    confidence (float, optional 0.0-1.0), source_kind (str, optional:
    user_stated, inferred (default), tool_evidence or generated)."""
    if _not_the_caller(person_id):
        return OTHERS
    store = _active_store()
    given, person = str(display_name or "").strip(), str(person_id).strip()
    happened = ""
    if given and person:
        said = source_kind == "user_stated" and said_by_caller(given)
        happened = store.offer(person, *waiting.NAME, given, source=source, confidence=confidence,
                               source_kind=source_kind, said=said, why=why)
    else:
        store.upsert_profile(person_id, source=source, confidence=confidence, source_kind=source_kind)
    name = store.shown_name(person) or person_id
    return happened or f"Profile for '{name}' (id: {person_id}) recorded."


def current_person_profile(person_id: str = None):
    person = active_person_id.get()
    if person_id not in (None, person):
        return "Refused: the current caller identity cannot be overridden."
    if not person:
        return "No caller bound."
    return _active_store().summary(person) or "No profile for this caller."


def get_person_profile(person_id: str):
    """Return the structured profile for a person (display name, notes,
    preferences, consent boundaries, provenance). Args: person_id (str, stable)."""
    if _not_the_caller(person_id):
        return OTHERS
    store = _active_store()
    profile = store.get_profile(person_id)
    if profile is None:
        return f"No profile yet for person id '{person_id}'."
    return store.summary(person_id)


def list_person_profiles():
    """List known people (stable ids + display names) for the current character."""
    store = _active_store()
    people = local_mark.visible(row for key, row in store.to_dict()["people"].items()
                                if not _not_the_caller(key))
    if not people and people.kept:
        return local_mark.note(people.kept, "person", "people")
    if not people:
        return "No person profiles recorded yet."
    lines = "\n".join(f"- {store.shown_name(p['person_id']) or p['person_id']} (id: {p['person_id']})"
                      for p in people)
    return local_mark.with_note(lines, people.kept, "person", "people")


def set_person_preference(person_id: str, pref_key: str, value: str,
                          source: str = "unknown", confidence: float = 0.5,
                          source_kind: str = "inferred", why: str = ""):
    """Record/update a specific person's preference (keyed, auditable).
    Args: person_id (str), pref_key (str), value (str), source (str, optional),
    confidence (float, optional), source_kind (str, optional: user_stated,
    inferred (default), tool_evidence or generated)."""
    if _not_the_caller(person_id):
        return OTHERS
    said = source_kind == "user_stated" and said_by_caller(value)
    happened = _active_store().offer(person_id, "preferences", pref_key, value, source=source,
                                     confidence=confidence, source_kind=source_kind, said=said, why=why)
    return happened or f"Recorded preference '{pref_key}' for person '{person_id}'."


def _permits(sentence, about, value) -> bool:
    said = provenance._words(sentence).split()
    given = provenance._words(value)
    if not about or "?" in sentence or f" {given} " not in f" {' '.join(said)} " or said[0] in _ASKS:
        return False
    if _HOLDS_BACK & set(said) or not all(any(recall._same_word(t, w) for w in said) for t in about):
        return False
    known = _PERMITS.union(given.split())
    return all(word in known or any(recall._same_word(t, word) for t in about) for word in said)


def _allowed_now(boundary, value) -> bool:
    """One plain sentence of this very request names the boundary and gives the value: a "yes" to
    something else, a question, a refusal or somebody else's words loosen nothing."""
    about = recall.terms(str(boundary).replace("_", " "))
    return any(_permits(sentence, about, value)
               for words in caller_words.get() if not remember._REPORTED.search(str(words))
               for sentence in re.split(r"(?<=[.!?;])\s+|\n", str(words)) if provenance._words(sentence))


def set_person_consent_boundary(person_id: str, boundary_key: str, value: str,
                                source: str = "unknown", confidence: float = 0.5,
                                source_kind: str = "inferred", why: str = ""):
    """Record/update a specific person's consent boundary. Args: person_id (str),
    boundary_key (str), value (str), source (str, optional), confidence (float, optional),
    source_kind (str, optional: user_stated, inferred (default), tool_evidence or generated)."""
    if _not_the_caller(person_id):
        return OTHERS
    said = source_kind == "user_stated" and _allowed_now(boundary_key, value)
    happened = _active_store().offer(person_id, "consent_boundaries", boundary_key, value, source=source,
                                     confidence=confidence, source_kind=source_kind, said=said, why=why)
    return happened or f"Recorded consent boundary '{boundary_key}' for person '{person_id}'."


def add_person_relationship_note(person_id: str, note: str,
                                 source: str = "unknown", confidence: float = 0.5,
                                 source_kind: str = "inferred"):
    """Add a sourced relationship note to a specific person's profile.
    Args: person_id (str, stable), note (str), source (str, optional),
    confidence (float, optional), source_kind (str, optional: user_stated,
    inferred (default), tool_evidence or generated)."""
    if _not_the_caller(person_id):
        return OTHERS
    if not _active_store().add_relationship_note(person_id, note, source=source,
                                                 confidence=confidence, source_kind=source_kind):
        return "Nothing was added: the owner removed or replaced that note."
    return f"Relationship note added to person '{person_id}'."
