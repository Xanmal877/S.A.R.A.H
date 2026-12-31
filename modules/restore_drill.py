"""Restore drill: load every store of a scratch restore with the real loaders.

Run as a module, it loads the state root named by SARAH_STATE_DIR."""
import logging
import os
from pathlib import Path
import subprocess
import sys

from modules import audit_log, backup
from modules.inbox import schedule, store as inbox_store
from modules.inner_world import store as inner_world_store
from modules.memory import conversation
from modules.memory.change_history import ChangeHistory
from modules.memory.episodic_memory import EpisodicMemoryStore
from modules.memory.json_file_store import _read_json, load_json, state_root
from modules.memory.persistent_memory import PersistentMemory
from modules.projects import store as project_store
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.soul import personality_growth
from modules.soul.experience import lessons
from modules.soul.action_proposals.action_proposals import ActionProposalStore
from modules.soul.goals.goals import GoalStore
from modules.soul.identity_state.identity_state import IdentityState
from modules.soul.person_profiles.person_profile import PersonProfileStore
from modules.soul.persistence import load_mental_state
from modules.soul.reflection_log.reflection_log import ReflectionLogStore

_ALL = sys.maxsize
DRILL_TIMEOUT_S = 120


def run(path, now=None) -> tuple[bool, str]:
    """Drill a verified backup in a child process; (passed, its report)."""
    with backup.scratch_restore(path, now=now) as scratch:
        try:
            child = subprocess.run(
                [sys.executable, "-m", __spec__.name], cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "SARAH_STATE_DIR": str(scratch), "HOME": str(scratch)},
                capture_output=True, text=True, errors="replace", timeout=DRILL_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return False, f"FAILED: the drill did not finish within {DRILL_TIMEOUT_S} s"
    report = child.stdout.rstrip()
    if child.returncode and child.stderr.strip():
        report = "\n".join(filter(None, [report, *child.stderr.strip().splitlines()[-5:]]))
    return child.returncode == 0, report


def _conversations(character):
    path = Path(state_root(), "state", character, "conversations.json")
    people = conversation._checked(_read_json(path, conversation._empty()))["people"]
    return sum(map(len, people.values()))


def _identity(character):
    state = IdentityState(character_id=character).to_dict()
    return sum(len(value) for value in state.values() if isinstance(value, (list, dict)))


def _facts(character):
    store = SemanticMemoryStore(character)
    active, kept = (len(store.retrieve(active_only=only, limit=_ALL, max_limit=_ALL, strict=True))
                    for only in (True, False))
    return f"{active} active, {kept - active} history"


def _inner_world(character):
    saved = inner_world_store.saved(character)
    return 0 if saved is None else len(saved.get("history", []))


STORES = (
    ("goals", lambda c: GoalStore(c).count()),
    ("action proposals", lambda c: ActionProposalStore(c).count()),
    ("reflection journal", lambda c: ReflectionLogStore(c).count()),
    ("identity state", _identity),
    ("mental state", lambda c: len(load_mental_state(c))),
    ("conversations", _conversations),
    ("inner world", _inner_world),
    ("inbox", inbox_store.count),
    ("briefing settings", lambda c: len(schedule.load(c)["sent"])),
    ("projects", project_store.count),
    ("personality growth", lambda c: len(personality_growth.read(c)["history"])),
    ("lessons", lambda c: len(lessons.read(c)["subjects"])),
    ("person profiles", lambda c: len(PersonProfileStore(c).list_profiles())),
    ("episodes", lambda c: len(EpisodicMemoryStore(c).retrieve(limit=_ALL, max_limit=_ALL, strict=True))),
    ("facts", _facts),
    ("saved memory", lambda c: len(load_json(PersistentMemory(character_id=c).storage_path, {}))),
    ("change history", lambda c: len(load_json(ChangeHistory(character_id=c).history_path, []))),
)


class _Warnings(logging.Handler):
    """Several loaders answer an unreadable file with a warning and an empty result."""
    def __init__(self):
        super().__init__(logging.WARNING)
        self.seen = []

    def emit(self, record):
        self.seen.append(record.getMessage())


def _load(label, count, character, warnings) -> bool:
    warnings.seen.clear()
    try:
        result = count(character)
        problem = "; ".join(warnings.seen)
    except Exception as e:  # any loader failure is the drill's finding
        problem = f"{type(e).__name__}: {e}"
    print(f"{character} {label}: " + (f"FAILED ({problem})" if problem else str(result)))
    return not problem


def _audit_log() -> None:
    """Reported, not failed: a damaged log copied faithfully must not cost the rest its backups."""
    problem, torn, count = audit_log.verify()
    half = f", {len(torn)} half-written" if torn else ""
    print("audit log: " + (f"NOT INTACT ({problem})" if problem else f"{count} lines{half}"))


def _set_aside() -> set:
    return set(state_root().rglob("*.unreadable-*"))


def main() -> int:
    warnings = _Warnings()
    logging.getLogger().addHandler(warnings)
    folder = state_root() / "state"
    characters = sorted(p.name for p in folder.iterdir() if p.is_dir()) or ["sarah"]
    before = _set_aside()
    _audit_log()  # first: loading a store may add a line
    loaded = [_load(label, count, character, warnings)
              for character in characters for label, count in STORES]
    renamed = sorted(_set_aside() - before)
    for path in renamed:
        print(f"FAILED: a load renamed a file to {path.relative_to(state_root())}")
    return 0 if all(loaded) and not renamed else 1


if __name__ == "__main__":
    raise SystemExit(main())
