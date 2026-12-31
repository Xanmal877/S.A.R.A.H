"""The caller's own words that a talk episode points to (#157), kept as long as such an episode.

One table next to the episodes. Only the runtime writes it, only the operator reads it
(`episodes source ID`), and nothing of it reaches a prompt or a search."""
from contextlib import closing
import os
import sqlite3

from modules.memory.json_file_store import compact_after_erase

SCHEMA = """
CREATE TABLE IF NOT EXISTS passages (
    character_id  TEXT    NOT NULL,
    person_id     TEXT    NOT NULL,
    sha256        TEXT    NOT NULL,
    text          TEXT    NOT NULL,
    private       INTEGER,  -- the local-only mark (local_mark)
    PRIMARY KEY (character_id, person_id, sha256)
);
"""
# Run inside every transaction that takes a source away from an episode.
DROP_UNPOINTED = """
DELETE FROM passages WHERE NOT EXISTS (
    SELECT 1 FROM episodes e WHERE e.character_id = passages.character_id AND e.origin_kind = 'talk'
    AND e.origin_ref = passages.person_id AND e.origin_sha256 = passages.sha256)
"""
_KEEP = """
INSERT OR IGNORE INTO passages SELECT ?1, ?2, ?3, ?4, ?5 WHERE EXISTS (
    SELECT 1 FROM episodes WHERE character_id = ?1 AND origin_kind = 'talk'
    AND origin_ref = ?2 AND origin_sha256 = ?3)
"""


def keep(store, person: str, sha: str, text: str, local_only: bool) -> None:
    """Once per turn, and only while an episode points to it."""
    with closing(store._connect()) as conn, conn:
        conn.execute(_KEEP, (store.character_id, person, sha, text, 1 if local_only else None))


def read(store, person: str, sha: str):
    """The kept words, or None."""
    if not os.path.exists(store.storage_path):
        return None
    with closing(store._connect()) as conn:
        row = conn.execute("SELECT text FROM passages WHERE character_id=? AND person_id=? AND sha256=?",
                           (store.character_id, person, sha)).fetchone()
    return None if row is None else row[0]


def forget(store, person: str = None) -> int:
    """Erase one person's kept words, or everyone's; returns how many went."""
    if not os.path.exists(store.storage_path):
        return 0
    try:
        with closing(store._connect()) as conn:
            conn.execute("PRAGMA secure_delete=ON")
            with conn:
                count = conn.execute("DELETE FROM passages WHERE character_id=?1 AND (?2 IS NULL OR person_id=?2)",
                                     (store.character_id, person)).rowcount
            if count:
                compact_after_erase(conn)
    except sqlite3.Error:
        raise ValueError("the kept passages could not be erased") from None
    return count
