#!/usr/bin/env python3
"""Offline repair for repeated active 'Ship phase 1' legacy records.

Keeps distinct and completed goals, backs up identity, and archives duplicate
active rows and notes. Creates the matching explicit goal if absent; repeat
runs leave the same state. Do not run this with the daemon or other writers
active. Use --dry-run first; the script honors SARAH_STATE_DIR.
"""
import argparse
import json
import logging
import os
import shutil
import sys
from collections import Counter
from datetime import datetime

# Allow running straight from a checkout (`python3 scripts/migrate_...py`).
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from modules.memory.json_file_store import state_dir, write_json_atomic  # noqa: E402
from modules.soul.goals import get_goal_store  # noqa: E402
from modules.soul.identity_state.identity_state import IdentityState  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
logger = logging.getLogger("migrate_legacy_goals")

# The single goal that survives as the canonical explicit goal. Pinned to the
# success criterion Sarah herself articulated in her journal, so the loop can
# actually read its own done/not-done state.
CANONICAL_TITLE = "Ship phase 1"
CANONICAL_RATIONALE = "Canonical goal after the legacy goal-wall cleanup."
CANONICAL_NEXT_ACTION = "Verify a usable API credential is present, then run the smoke test."
CANONICAL_CRITERION = "key present AND smoke test passes"


def _backup(path: str, stamp: str) -> str:
    backup = f"{path}.pre-goal-migration-{stamp}"
    shutil.copy2(path, backup)
    return backup


def _legacy_goal_title(row) -> str:
    if isinstance(row, dict):
        return row.get("goal") or row.get("title") or ""
    return str(row)


def _write_archive(path, character_id, revision, goals, notes):
    try:
        with open(path, encoding="utf-8") as stream:
            archive = json.load(stream)
    except FileNotFoundError:
        archive = {"goals": [], "relationship_notes": []}
    revisions = archive.setdefault("source_revisions", [])
    if revision in revisions:
        return
    revisions.append(revision)
    archive.update(character_id=character_id, archived_at=datetime.now().isoformat(),
                   reason="legacy identity-state goal wall + note churn cleanup")
    archive["goals"].extend(goals)
    archive["relationship_notes"].extend(notes)
    write_json_atomic(path, archive)
    print(f"archived -> {path}")


def _print_legacy_summary(goals, notes):
    titles = Counter(_legacy_goal_title(g) for g in goals)
    note_texts = Counter(
        n.get("note") if isinstance(n, dict) else str(n) for n in notes
    )
    print(f"\nlegacy goals   : {len(goals)} rows, {len(titles)} distinct titles")
    for t, n in titles.most_common(8):
        print(f"    {n:4d}x {t!r}")
    print(f"notes          : {len(notes)} rows, {len(note_texts)} distinct")


def _duplicate_goal_indices(goals):
    return [i for i, row in enumerate(goals) if isinstance(row, dict)
            and row.get("status") == "active" and _legacy_goal_title(row) == CANONICAL_TITLE]


def _dedupe_notes(notes):
    seen_notes = set()
    kept_notes = []
    archived_notes = []
    for n in notes:
        text = n.get("note") if isinstance(n, dict) else str(n)
        if text in seen_notes:
            archived_notes.append(n)
            continue
        seen_notes.add(text)
        kept_notes.append(n)
    return kept_notes, archived_notes


def _find_explicit_goal(goal_store):
    for g in goal_store.list_active(limit=None):
        if g.get("title") == CANONICAL_TITLE and g.get("person_id") is None:
            return g
    return None


def _print_plan(goals, kept, archived, notes, kept_notes, archived_notes, existing):
    print("\nplan:")
    print(f"  legacy goals   : {len(goals)} -> {len(kept)} kept, "
          f"{len(archived)} archived")
    print(f"  notes          : {len(notes)} -> {len(kept_notes)} kept, "
          f"{len(archived_notes)} archived")
    if existing is not None:
        print(f"  explicit goal  : already present ({existing['goal_id']}) - skip")
    else:
        print(f"  explicit goal  : create {CANONICAL_TITLE!r} "
              f"(criterion: {CANONICAL_CRITERION})")


def _rewrite_identity(identity, original, identity_path, archive_path, stamp,
                      kept, archived, kept_notes, archived_notes) -> bool:
    with identity._edit() as current:
        if current != original:
            logger.error("Identity changed after the migration plan; retry on an offline checkout.")
            return False
        backup = _backup(identity_path, stamp)
        print(f"\nbacked up identity file -> {backup}")
        if archived or archived_notes:
            _write_archive(archive_path, identity.character_id, original["revision"], archived, archived_notes)
            current["goals"] = kept
            current["relationship_notes"] = kept_notes
    if archived or archived_notes:
        print(f"rewrote identity file: {len(kept)} goal row(s), {len(kept_notes)} note(s)")
    return True


def _create_explicit_goal(goal_store) -> bool:
    gid = goal_store.create_goal(
        CANONICAL_TITLE,
        rationale=CANONICAL_RATIONALE,
        source="migration",
        priority=4,
        next_action=CANONICAL_NEXT_ACTION,
        status="active",
    )
    if gid:
        print(f"created explicit goal {gid}: {CANONICAL_TITLE!r}")
        return True
    print("WARNING: could not create the explicit goal.", file=sys.stderr)
    return False


def _print_verify_hint(character_id):
    print("\nDone. Verify with:")
    print(f"  python3 -c \"import sys; sys.path.insert(0,'.'); "
          f"from modules.soul.goals.goals import active_goals_summary; "
          f"print(active_goals_summary('{character_id}'))\"")


def _announce_paths(character_id: str):
    identity_path = os.path.join(state_dir(character_id), "identity_state.json")
    goals_path = os.path.join(state_dir(character_id), "goals.json")
    archive_path = os.path.join(state_dir(character_id), "goals_legacy_archive.json")

    print(f"character      : {character_id}")
    print(f"identity file  : {identity_path}")
    print(f"explicit goals : {goals_path}")
    return identity_path, archive_path


def _split_duplicate_goals(goals, duplicate_indices):
    archive_indices = set(duplicate_indices[1:])
    kept = [row for i, row in enumerate(goals) if i not in archive_indices]
    archived = [row for i, row in enumerate(goals) if i in archive_indices]
    return kept, archived


def cleanup(character_id: str, dry_run: bool) -> int:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    identity_path, archive_path = _announce_paths(character_id)

    if not os.path.exists(identity_path):
        print("No identity_state.json - nothing to clean.")
        return 0

    identity = IdentityState(character_id=character_id)
    goal_store = get_goal_store(character_id)

    original = identity.to_dict()
    goals = list(original["goals"])
    notes = list(original["relationship_notes"])
    _print_legacy_summary(goals, notes)

    duplicate_indices = _duplicate_goal_indices(goals)
    if not duplicate_indices:
        print(f"No active {CANONICAL_TITLE!r} legacy goal; no changes made.")
        return 0
    kept, archived = _split_duplicate_goals(goals, duplicate_indices)
    kept_notes, archived_notes = _dedupe_notes(notes)

    try:
        existing = _find_explicit_goal(goal_store)
    except (OSError, ValueError) as e:
        logger.error("Cannot verify explicit goal store; leaving legacy state unchanged: %s", e)
        return 2

    _print_plan(goals, kept, archived, notes, kept_notes, archived_notes, existing)
    if not archived and not archived_notes and existing is not None:
        print("\nNothing to do (already clean).")
        return 0

    if dry_run:
        print("\n--dry-run: no files written.")
        return 0

    if not _rewrite_identity(identity, original, identity_path, archive_path, stamp,
                             kept, archived, kept_notes, archived_notes):
        return 2
    if existing is None and not _create_explicit_goal(goal_store):
        return 2

    _print_verify_hint(character_id)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--character", default="sarah")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    return cleanup(args.character, args.dry_run)


if __name__ == "__main__":
    raise SystemExit(main())
