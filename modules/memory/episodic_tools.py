"""
Tool-level wrappers for episodic memory.

These are the *trusted-local* registry tools (registered in init_tools.py and
therefore available to the desktop daemon / CLI / voice). They deliberately are
NOT added to Discord's allowlist (discord/main.py DISCORD_ALLOWED_TOOLS): capture
must remain explicit and controlled this phase, and an externally-reachable,
untrusted-input surface is not the right place to start writing episodes by
default.

Semantics stay safe:
  * record_episode is an explicit append by the model - not an automatic dump,
    so the model chooses what is worth remembering.
  * retrieve_episodes is read-only.
Person scope (when the active caller has a person bound) is enforced inside the
store: a caller never retrieves another person's private episodes.
"""

import json

from modules.files.tools import local_caller
from modules.memory import episode_source, local_mark, project_scope, provenance
from modules.memory.episodic_memory import (
    RELEVANT_MEMORY_LIMIT,
    _active_store,
    project_name,
    render_episodes,
)
from modules.soul.identity_state.identity_state import active_person_id


def _known_project(name: str, character: str) -> str:
    """A word the caller used, or a project in a shared folder this reader may see; else ""."""
    word = project_name(name)
    if not word or len(word) > 60 or not word.isprintable():
        return ""
    if provenance.said_by_caller(word):
        return word
    from modules.projects.overview import Overview

    return word if Overview(local_caller.get(), character).named(word) else ""


def _caller_text() -> str:
    return " ".join(map(str, provenance.caller_words.get()))


def record_episode(kind: str, content: str, source: str = "local",
                   confidence: float = 0.5, salience: float = 0.5,
                   goal_id: str = None, person_id: str = None,
                   metadata: str = None, source_kind: str = "inferred", project: str = ""):
    """Explicitly record a durable episodic memory for the current character.
    Capture is deliberate - the model records only what is worth remembering.

    Args: kind (str, e.g. 'conversation'/'task'/'observation'), content (str,
    what happened), source (str, optional provenance), confidence (float 0-1),
    salience (float 0-1, how important), goal_id (str, optional), person_id
    (str, optional; defaults to the current caller), source_kind (str, optional:
    user_stated, inferred (default), tool_evidence or generated), project (str,
    optional: a project's name, or the word the user used for it)."""
    store = _active_store()
    meta = None
    if metadata:
        try:
            meta = json.loads(metadata)
        except (json.JSONDecodeError, TypeError):
            meta = {"raw": metadata}
    active_person = active_person_id.get()
    # A caller-bound request must never let model-provided arguments redirect
    # an episode into somebody else's record. With no caller context (for
    # example an autonomous system observation), the trusted local runtime may
    # explicitly attach a person id.
    if active_person is not None and person_id not in (None, active_person):
        return "Refused: the current caller identity cannot be overridden."
    person = active_person if active_person is not None else person_id
    known = _known_project(project, store.character_id) if project else ""
    named = project_scope.about(_caller_text(), store.character_id)
    row_id = store.record(
        kind, content, source=source, person_id=person,
        confidence=confidence, salience=salience, goal_id=goal_id, metadata=meta,
        source_kind=source_kind, project=named or known, origin=episode_source.current(),
    )
    if row_id is None:
        return "Failed to record episode (storage error)."
    if project and not (known or named):
        return (f"Recorded episode #{row_id}. No project was saved: that is neither a known "
                "project nor a word the user used.")
    return f"Recorded episode #{row_id}."


def retrieve_episodes(query: str = "", kinds: str = None, limit: int = RELEVANT_MEMORY_LIMIT,
                      rank: str = "salience", person_id: str = None, since: str = "",
                      until: str = "", goal_id: str = "", project: str = ""):
    """Retrieve relevant episodic memories for the current character. Read-only,
    bounded, and never crosses character/person boundaries.

    Args: query (str, optional keyword filter), kinds (str, optional comma
    separated, e.g. 'conversation,task'), limit (int, default 6), rank
    ('salience' or 'recency'), person_id (str, optional match; defaults to
    the current caller), since and until (str, optional local days YYYY-MM-DD,
    both included), goal_id (str, optional), project (str, optional)."""
    store = _active_store()
    kind_list = None
    if kinds:
        kind_list = [k.strip() for k in kinds.split(",") if k.strip()]
    active_person = active_person_id.get()
    # Same boundary as recording: when an application has bound a caller, the
    # model cannot use a tool argument to read a different person's episodes.
    if person_id not in (None, active_person):
        return "Refused: the current caller identity cannot be overridden."
    try:
        episodes = store.retrieve(
            query=query or None, person_id=active_person, kinds=kind_list,
            limit=limit, rank=rank, since=since, until=until, goal_id=goal_id,
            project=project,
            scope=project_scope.asked(f"{_caller_text()} {query or ''} {project}", store.character_id),
        )
    except ValueError as e:
        return f"Nothing retrieved: {e}. Dates are YYYY-MM-DD."
    if not episodes:
        return local_mark.with_note("No matching memories found.", getattr(episodes, "kept", 0),
                                    "memory", "memories")
    return render_episodes(store.character_id, episodes)


def get_memory_summary():
    """Return the character's current most-relevant episodic memory summary
    (used to surface context without raw person ids)."""
    store = _active_store()
    return store.summary(person_id=active_person_id.get(),
                         scope=project_scope.asked(_caller_text(), store.character_id))
