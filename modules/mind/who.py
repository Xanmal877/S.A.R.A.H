"""Who is speaking (#191), in one place and from the rules that already hold: the person the application
bound, whether that is the owner, whether others can read the reply, and the tools this person may use."""
import json
from dataclasses import dataclass, replace
from pathlib import Path

from modules.memory import recall
from modules.memory.episodic_memory import get_episodic_store
from modules.memory.semantic_memory import get_semantic_store
from modules.mind import decide, keep
from modules.soul import pain
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_OF_HERSELF = frozenset(decide.RULES[name] for name in ("common", "no_look_up", "no_hands"))
MOST = 4


@dataclass(frozen=True)
class Speaker:
    person_id: str
    owner: bool
    public: bool
    tools: frozenset

    @property
    def him(self) -> bool:
        """The owner where nobody else reads: only then are his records and her life with him in the talk."""
        return self.owner and not self.public


def on_discord(character_id: str, author_id, private: bool, his_id) -> str | None:
    """Whom a Discord message is from. Him only in a private message to her, from the one account he put in
    BotOwnerId; the number comes from Discord itself, never from what is written."""
    if author_id is None:
        return None
    his = str(his_id or "").strip()
    if private and character_id == "sarah" and his.isdecimal() and str(author_id) == his:
        return OWNER_PERSON_ID
    return f"discord:{author_id}"


def speaker(person_id: str, permitted, public: bool = False) -> Speaker:
    owner = person_id == OWNER_PERSON_ID
    tools = frozenset(permitted) if owner and not public else frozenset(permitted) & frozenset(RULES["tools"])
    return Speaker(person_id, owner, public, tools)


def heard_by(who: Speaker, heard: list) -> list:
    """A deed this person may not ask for is a request she has no hands for."""
    return [entry if who.him or not entry.deed or entry.deed in who.tools else replace(entry, deed="", args={})
            for entry in heard]


def may_tell(who: Speaker, answer) -> None:
    """Of the facts her mind gathered, only the listed ones stay for another."""
    if not who.him:
        answer.tells = [tell for tell in answer.tells if tell.source in RULES["sources"] or tell.text in _OF_HERSELF]


def theirs(character_id: str, who: Speaker, text: str) -> list:
    """What she holds under this very person's name; nothing where others can read, and no general record."""
    if who.public or not who.person_id or not (terms := recall.terms(text)):
        return []
    facts = get_semantic_store(character_id).retrieve(person_id=who.person_id, terms=terms, limit=MOST)
    episodes = get_episodic_store(character_id).retrieve(person_id=who.person_id, terms=terms, limit=MOST)
    rows = [f"{row['topic']}: {row['value']}{keep.of_project(row)}"
            for row in facts if row["person_id"] == who.person_id]
    rows += [row["content"] + keep.of_project(row) for row in episodes
             if row["person_id"] == who.person_id and not pain.said(row["content"])]
    return [decide.Tell(row, "what you remember of them") for row in rows[:MOST]]
