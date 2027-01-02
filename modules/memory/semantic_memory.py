"""
Per-character semantic memory: durable facts consolidated from episodes.

Backed by stdlib `sqlite3` only (no ORM, no third-party DB). One database per
character at ~/.sarah/state/{character_id}/semantic_memory.sqlite, honoring
SARAH_STATE_DIR via modules.memory.json_file_store.state_dir.

Schema (small and explicit):
    fact_id           INTEGER PRIMARY KEY AUTOINCREMENT  -- stable per-revision id
    character_id      TEXT    -- which character owns this fact
    person_id         TEXT    -- nullable; the stable id of the caller/person this fact is about
    topic             TEXT    -- key / subject of the fact
    value             TEXT    -- the asserted value
    source_episode_id INTEGER -- nullable; the episode id this fact was consolidated from
    source_note       TEXT    -- nullable; free-text provenance when not from an episode
    confidence        REAL 0-1
    salience          REAL 0-1
    status            TEXT    -- 'active' | 'hypothesis' | 'superseded' | 'retracted' | 'forgotten'
    created_at        TEXT    -- when this revision was created (ISO-8601)
    superseded_at     TEXT    -- when this revision was superseded or retracted (nullable)
    metadata_json     TEXT    -- free-form JSON metadata
    source_kind       TEXT    -- one of SOURCE_KINDS; NULL (legacy rows) reads as 'unknown'

Revision model: this is an *append-only* fact store. A new fact with the same
scope+topic does NOT update a row in place - it inserts a fresh revision and
marks the previously-active revision(s) for that (character, person-scope, topic)
as 'superseded'. Her own inference never replaces a fact the user stated or a
tool showed: it is kept beside it as an unconfirmed 'hypothesis' (#85).
Rows are never deleted, so the provenance trail survives and
consumers always read the active revision(s) first. The one exception to kept
content is the operator's forget_fact, which erases text and leaves a tombstone.

Scope for supersession and retrieval:
    character_id is mandatory (the store is character-scoped anyway).
    person_id is optional. A fact with a NULL person_id is character-general; a
    fact with a person_id is person-scoped. Two revisions supersede when they
    share character_id, topic, and the same person scope (both NULL, or the
    same person_id). This keeps one person's fact from clobbering another's, and
    keeps a general fact distinct from a person-scoped one.

Retrieval never crosses character/person boundaries: every query filters by
character_id, and a person binder restricts results to that person's facts PLUS
character-general facts (NULL person_id). Model-visible summaries omit raw
person ids (labeled by display name only when a profile exists).

Capture/consolidation is *explicit* in this phase: nothing auto-consolidates
episodes and no LLM is called. `consolidate_episode` runs deliberately, records
provenance, and verifies its source episode belongs to the active character.
"""

import json
import logging
import os
import sqlite3
from datetime import datetime

from modules.memory import project_scope
from modules.memory import local_mark, recall
from modules.memory.sqlite_reader import read_rows
from modules.memory.json_file_store import (
    ALL_PEOPLE,
    character_store,
    compact_after_erase,
    forgotten_tombstone,
    open_private_sqlite,
    state_dir,
)
from modules.soul.identity_state.identity_state import (
    active_character_id,
    active_person_id,
)

logger = logging.getLogger("SemanticMemory")

# Default bound for context/model-visible fact recall.
RELEVANT_FACT_LIMIT = 6

_KIND_LABELS = {
    "user_stated": "user said",
    "inferred": "I inferred",
    "tool_evidence": "tool evidence",
    "generated": "generated",
    "unknown": "source unknown",
}
SOURCE_KINDS = tuple(kind for kind in _KIND_LABELS if kind != "unknown")


# Her own conclusions never replace what was stated or observed (#85).
_MODEL_KINDS = ("inferred", "generated")
_STATED_KINDS = ("user_stated", "tool_evidence")


def require_source_kind(source_kind: str) -> None:
    if source_kind not in SOURCE_KINDS:
        raise ValueError("source_kind must be one of: " + ", ".join(SOURCE_KINDS))


def source_kind_label(source_kind: str) -> str:
    return _KIND_LABELS.get(source_kind, _KIND_LABELS["unknown"])


def _has_column(conn, table: str, column: str) -> bool:
    return any(row["name"] == column for row in conn.execute(f"PRAGMA table_info({table})"))


def add_column(conn, table: str, column: str, kind: str) -> None:
    if _has_column(conn, table, column):
        return
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if not _has_column(conn, table, column):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")


def add_source_kind_column(conn, table: str) -> None:
    add_column(conn, table, "source_kind", "TEXT")


def add_local_only_column(conn, table: str) -> None:
    add_column(conn, table, local_mark.FIELD, "INTEGER")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    fact_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    character_id      TEXT    NOT NULL,
    person_id         TEXT,
    topic             TEXT    NOT NULL,
    value             TEXT    NOT NULL,
    source_episode_id INTEGER,
    source_note       TEXT,
    confidence        REAL    NOT NULL DEFAULT 0.5,
    salience          REAL    NOT NULL DEFAULT 0.5,
    status            TEXT    NOT NULL DEFAULT 'active',
    created_at        TEXT    NOT NULL,
    superseded_at     TEXT,
    metadata_json     TEXT,
    source_kind       TEXT
);
CREATE INDEX IF NOT EXISTS idx_facts_char ON facts (character_id);
CREATE INDEX IF NOT EXISTS idx_facts_char_topic ON facts (character_id, topic);
CREATE INDEX IF NOT EXISTS idx_facts_char_status_salience ON facts (character_id, status, salience);
CREATE INDEX IF NOT EXISTS idx_facts_char_person ON facts (character_id, person_id);
"""

_INSERT = """
INSERT INTO facts
    (character_id, person_id, topic, value, source_episode_id, source_note,
     confidence, salience, status, created_at, superseded_at, metadata_json,
     source_kind)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, NULL, ?, ?)
"""

def _now_iso() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _clamp(value, lo=0.0, hi=1.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.5
    return max(lo, min(hi, v))


def _project_of(table: str = "") -> str:
    """SQL for a fact's project, "" when it has none."""
    column = f"{table}.metadata_json" if table else "metadata_json"
    return f"COALESCE(CASE WHEN json_valid({column}) THEN json_extract({column}, '$.project') END, '')"


def _scoped(metadata, project: str):
    """The metadata with the project code chose; a "project" anybody else wrote there is dropped."""
    kept = {k: v for k, v in metadata.items() if k != "project"} if isinstance(metadata, dict) else metadata
    if not project:
        return kept
    if not isinstance(kept, dict):
        kept = {} if kept is None else {"raw": kept}
    return {**kept, "project": project}


def _erase_facts(conn, where, params, reason, at, by="operator") -> int:
    return conn.execute(
        "UPDATE facts SET status='forgotten', topic='', value='', "
        "source_note=NULL, metadata_json=?, superseded_at=? "
        f"WHERE {where} AND status!='forgotten'",
        (forgotten_tombstone(reason, at, by), at, *params),
    ).rowcount


def _text_clauses(query, terms, hypotheses) -> list:
    clauses = []
    if query:
        clauses.append(("(topic LIKE ? OR value LIKE ?)", [f"%{query}%", f"%{query}%"]))
    if terms is not None:
        clauses.append(recall.like_clause(terms, ("topic", "value", _project_of())))
    if not hypotheses:
        return clauses
    # A match on either the fact or its hypothesis brings both. The unary + keeps SQLite
    # on the topic index: by status or person it would read every fact once per row.
    return [("EXISTS (SELECT 1 FROM facts AS m WHERE m.character_id=facts.character_id "
             "AND +m.person_id IS facts.person_id AND m.topic=facts.topic "
             f"AND +m.status IN ('active', 'hypothesis') "
             f"AND {_project_of('m')}={_project_of('facts')} AND {clause})", params)
            for clause, params in clauses]


def _slot(fact: dict) -> tuple:
    """What one revision replaces: the same topic of the same person in the same project."""
    return fact["person_id"], fact["topic"], fact.get("project", "")


def _attach_hypotheses(facts: list, *, hypothesis_details: bool = False) -> list:
    standing = {_slot(f): f for f in facts if f["status"] == "active"}
    merged = []
    for fact in facts:
        base = standing.get(_slot(fact))
        if fact["status"] == "hypothesis" and base:
            base["hypothesis"] = fact["value"]
            base[local_mark.FIELD] = base.get(local_mark.FIELD) or fact.get(local_mark.FIELD)
            if hypothesis_details:
                base["hypothesis_detail"] = fact
        else:
            merged.append(fact)
    return merged


def _fact_text(fact: dict) -> str:
    return f"{fact['topic']} {fact['value']} {fact.get('hypothesis', '')} {fact.get('project', '')}"


class SemanticMemoryStore:
    """Append-only semantic fact store for a single character.

    The store is bound to one `character_id`, so writes and reads are inherently
    character-scoped; the schema additionally carries character_id and queries
    filter on it as defence in depth. Facts carry an optional person_id to scope
    facts about a specific person.
    """

    def __init__(self, character_id: str = "sarah", storage_path: str = None):
        self.character_id = character_id
        self.storage_path = storage_path or os.path.join(
            state_dir(character_id), "semantic_memory.sqlite"
        )
        self.storage_path = os.path.expanduser(self.storage_path)

    # ── low-level connection ──────────────────────────────────────────
    def _connect(self) -> sqlite3.Connection:
        conn = open_private_sqlite(self.storage_path)
        conn.row_factory = sqlite3.Row
        with conn:
            conn.executescript(_SCHEMA)
        add_source_kind_column(conn, "facts")
        add_local_only_column(conn, "facts")
        return conn

    # ── write / consolidation ────────────────────────────────────────
    def _supersede_scope(self, conn, person_id, topic, superseded_at: str,
                         statuses=("active", "hypothesis"), project: str = "") -> None:
        """Mark the current revisions of the given scope+topic as superseded.
        person_id is matched exactly, including the NULL general scope. The
        previous revisions keep their full rows for audit."""
        conn.execute(
            "UPDATE facts SET status='superseded', superseded_at=? "
            "WHERE character_id=? AND person_id IS ? AND topic=? "
            f"AND status IN ({', '.join('?' for _ in statuses)}) AND {_project_of()}=?",
            (superseded_at, self.character_id, person_id, topic, *statuses, project),
        )

    def add_fact(self, topic: str, value: str, **fields) -> int:
        return self.assert_fact(topic, value, **fields)[0]

    def _insert(self, conn, params, quoted, previous) -> int:
        """A revision of a marked fact stays marked unless the caller said it."""
        fact_id = conn.execute(_INSERT, params).lastrowid
        if not quoted and local_mark.stamp(previous):
            conn.execute("UPDATE facts SET local_only=1 WHERE fact_id=?", (fact_id,))
        return fact_id

    def _write_revision(self, conn, person_id, topic, value, source_kind,
                        created_at, params, keep_stated, quoted, project) -> tuple:
        conn.execute("BEGIN IMMEDIATE")
        current = {row["status"]: dict(row) for row in conn.execute(
            "SELECT fact_id, value, source_kind, status, local_only FROM facts WHERE character_id=? "
            f"AND person_id IS ? AND topic=? AND status IN ('active', 'hypothesis') AND {_project_of()}=?",
            (self.character_id, person_id, topic, project))}
        active, held = current.get("active"), current.get("hypothesis")

        def same(row):
            return row is not None and (row["value"], row["source_kind"]) == (value, source_kind)

        if (keep_stated and source_kind in _MODEL_KINDS
                and active and active["source_kind"] in _STATED_KINDS):
            if active["value"] == value:
                return active["fact_id"], True
            if same(held):
                return held["fact_id"], True
            self._supersede_scope(conn, person_id, topic, created_at, ("hypothesis",), project)
            fact_id = self._insert(conn, params, quoted, held or active)
            conn.execute("UPDATE facts SET status='hypothesis' WHERE fact_id=?", (fact_id,))
            return fact_id, False
        if same(active):
            if source_kind in _STATED_KINDS:
                self._supersede_scope(conn, person_id, topic, created_at, ("hypothesis",), project)
            if quoted:
                conn.execute("UPDATE facts SET local_only=NULL WHERE fact_id=?", (active["fact_id"],))
            return active["fact_id"], True
        self._supersede_scope(conn, person_id, topic, created_at, project=project)
        return self._insert(conn, params, quoted, active), False

    def assert_fact(self, topic: str, value: str, *, person_id: str = None,
                    source_episode_id=None, source_note: str = None,
                    confidence: float = 0.5, salience: float = 0.5,
                    metadata: dict = None, created_at: str = None,
                    source_kind: str = "inferred", keep_stated: bool = False,
                    quoted: bool = False, project: str = "") -> tuple:
        """Append a new fact revision, superseding any prior active revision in the
        same scope+topic. With `keep_stated` (every write the model makes), an
        inferred or generated value that contradicts a stated or observed fact is
        stored as its 'hypothesis' instead. Re-asserting the active value with the
        same source_kind writes nothing. Returns (fact_id, already_known), with
        fact_id None on failure. Does not modify history - prior revisions are
        marked 'superseded', never deleted.

        A fact with the same topic but a different person scope (e.g. NULL vs a
        person_id, or a different person_id) does not supersede each other.
        """
        require_source_kind(source_kind)
        person_id = person_id or None
        created_at = created_at or _now_iso()
        project = project_scope.name_of(project)
        metadata = _scoped(metadata, project)
        metadata_json = json.dumps(metadata) if metadata is not None else None
        params = (
            self.character_id,
            person_id,
            topic,
            value,
            int(source_episode_id) if source_episode_id is not None else None,
            source_note if source_note else None,
            _clamp(confidence),
            _clamp(salience),
            created_at,
            metadata_json,
            source_kind,
        )
        try:
            conn = self._connect()
            try:
                with conn:
                    return self._write_revision(conn, person_id, topic, value, source_kind,
                                                created_at, params, keep_stated, quoted, project)
            finally:
                conn.close()
        except sqlite3.Error as e:
            logger.warning("semantic write failed for %s: %s", self.storage_path, e)
            return None, False

    def wonder(self, topic: str, value: str, *, person_id: str, source_note: str, metadata: dict,
               created_at: str):
        """A guess of her own rules, unconfirmed until he says it. None when the topic is taken."""
        params = (self.character_id, person_id, topic, value, None, source_note, 0.5, 0.5, created_at,
                  json.dumps(metadata), "inferred")
        conn = self._connect()
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute("SELECT 1 FROM facts WHERE character_id=? AND person_id IS ? AND topic=? "
                                f"AND status IN ('active', 'hypothesis') AND {_project_of()}=''",
                                (self.character_id, person_id, topic)).fetchone():
                    return None
                fact_id = self._insert(conn, params, False, None)
                conn.execute("UPDATE facts SET status='hypothesis' WHERE fact_id=?", (fact_id,))
                return fact_id
        finally:
            conn.close()

    def retract_fact(self, fact_id: int, reason: str, by: str):
        """Mark an active fact as wrong, keeping the row and the reason. Returns
        the updated fact, or None when this character has no such active fact."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("a retraction needs a reason")
        at = _now_iso()
        conn = self._connect()
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT metadata_json FROM facts WHERE fact_id=? AND character_id=? "
                    "AND status='active'",
                    (fact_id, self.character_id),
                ).fetchone()
                if row is None:
                    return None
                raw = row["metadata_json"]
                try:
                    metadata = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    metadata = raw
                if not isinstance(metadata, dict):
                    metadata = {"raw": metadata}
                metadata["retraction"] = {"reason": reason, "by": by, "at": at}
                conn.execute(
                    "UPDATE facts SET status='retracted', superseded_at=?, metadata_json=? "
                    "WHERE fact_id=?",
                    (at, json.dumps(metadata), fact_id),
                )
        finally:
            conn.close()
        return self.get_fact(fact_id)

    def forget_fact(self, fact_id: int, reason: str, *, whole_topic: bool = False) -> int:
        """Operator only: erase a fact's text, keeping a tombstone. whole_topic
        also erases every revision in the same person scope and topic. Returns
        the number of rows forgotten."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("forgetting needs a reason")
        if not os.path.exists(self.storage_path):
            return 0
        at = _now_iso()
        count = 0
        conn = self._connect()
        try:
            conn.execute("PRAGMA secure_delete=ON")
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    f"SELECT person_id, topic, {_project_of()} AS project FROM facts "
                    "WHERE fact_id=? AND character_id=? "
                    "AND status!='forgotten'",
                    (fact_id, self.character_id),
                ).fetchone()
                if row is not None:
                    where, params = "fact_id=?", (fact_id,)
                    if whole_topic:
                        where = f"character_id=? AND person_id IS ? AND topic=? AND {_project_of()}=?"
                        params = (self.character_id, row["person_id"], row["topic"], row["project"])
                    count = _erase_facts(conn, where, params, reason, at)
            compact_after_erase(conn)
        finally:
            conn.close()
        return count

    def forget_old_revisions(self, cutoff: str, reason: str, *, apply: bool = True,
                             by: str = "operator", orphans: bool = True) -> int:
        """Operator and the daemon's retention only (no model tool): erase
        superseded and retracted revisions that ended before `cutoff` (local ISO
        time) and, with `orphans`, older hypotheses no active fact stands beside.
        Active facts stay. With apply=False only count them."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("forgetting needs a reason")
        if not os.path.exists(self.storage_path):
            return 0
        where = (
            "character_id=? AND ((status IN ('superseded', 'retracted') AND superseded_at < ?) "
            "OR (status='hypothesis' AND created_at < ? AND NOT EXISTS (SELECT 1 FROM facts AS a "
            "WHERE a.character_id=facts.character_id AND a.person_id IS facts.person_id "
            "AND a.topic=facts.topic AND a.status='active' "
            f"AND {_project_of('a')}={_project_of('facts')}) AND ?))")
        params = (self.character_id, cutoff, cutoff, orphans)
        conn = self._connect()
        try:
            if not apply:
                return conn.execute(f"SELECT COUNT(*) FROM facts WHERE {where}", params).fetchone()[0]
            conn.execute("PRAGMA secure_delete=ON")
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                count = _erase_facts(conn, where, params, reason, _now_iso(), by)
            if count:
                compact_after_erase(conn)
        finally:
            conn.close()
        return count

    def forget_episode_facts(self, episode_id: int, reason: str) -> list:
        """Operator only: erase every fact consolidated from this episode.
        Returns the erased values, so their copies can be erased too."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("forgetting needs a reason")
        if not os.path.exists(self.storage_path):
            return []
        conn = self._connect()
        try:
            conn.execute("PRAGMA secure_delete=ON")
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                where, params = "character_id=? AND source_episode_id=?", (self.character_id, int(episode_id))
                values = [r["value"] for r in conn.execute(
                    f"SELECT value FROM facts WHERE {where} AND status!='forgotten'", params)]
                _erase_facts(conn, where, params, reason, _now_iso())
            if values:
                compact_after_erase(conn)
        finally:
            conn.close()
        return values

    # ── contradictions (operator only; no model tool) ────────────────
    def contradictions(self) -> list:
        """(standing fact, its unconfirmed hypothesis) pairs, oldest standing fact first."""
        rows = read_rows(
            self.storage_path,
            "SELECT * FROM facts WHERE character_id=? AND status IN ('active', 'hypothesis') "
            "ORDER BY created_at, fact_id", [self.character_id], strict=True)
        facts = [self._row_to_fact(r) for r in rows]
        held = {_slot(f): f for f in facts if f["status"] == "hypothesis"}
        return [(f, held[_slot(f)]) for f in facts if f["status"] == "active" and _slot(f) in held]

    def settle_contradiction(self, fact_id: int, keep: str, reason: str, by: str = "operator"):
        """Make the "stated" or the "inferred" side of a standing fact's contradiction the
        active, user_stated revision; both earlier rows stay as superseded history. Returns
        the new fact id, or None when this fact has no open contradiction."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("settling needs a reason")
        if keep not in ("stated", "inferred"):
            raise ValueError("keep must be 'stated' or 'inferred'")
        pair = next((p for p in self.contradictions() if p[0]["fact_id"] == fact_id), None)
        if pair is None:
            return None
        chosen, at = pair[keep == "inferred"], _now_iso()
        settled = {"reason": reason, "by": by, "at": at, "kept": keep,
                   "between": [fact["fact_id"] for fact in pair]}
        metadata = chosen["metadata"] if isinstance(chosen["metadata"], dict) else {}
        params = (self.character_id, chosen["person_id"], chosen["topic"], chosen["value"],
                  chosen["source_episode_id"], chosen["source_note"], chosen["confidence"],
                  chosen["salience"], at, json.dumps({**metadata, "settled": settled}), "user_stated")
        conn = self._connect()
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                standing = [row[0] for row in conn.execute(
                    "SELECT fact_id FROM facts WHERE character_id=? AND person_id IS ? AND topic=? "
                    f"AND status IN ('active', 'hypothesis') AND {_project_of()}=? ORDER BY status",
                    (self.character_id, chosen["person_id"], chosen["topic"], chosen.get("project", "")))]
                if standing != settled["between"]:
                    return None
                self._supersede_scope(conn, chosen["person_id"], chosen["topic"], at,
                                      project=chosen.get("project", ""))
                return conn.execute(_INSERT, params).lastrowid
        finally:
            conn.close()

    # ── read ─────────────────────────────────────────────────────────
    def retrieve(self, *, person_id=ALL_PEOPLE, topic: str = None,
                 query: str = None, active_only: bool = True,
                 limit: int = RELEVANT_FACT_LIMIT, strict: bool = False,
                 include_forgotten: bool = False, max_limit: int = 50,
                 terms: list = None, hypotheses: bool = False, scope: set = None,
                 hypothesis_details: bool = False) -> list:
        """Return facts for this character matching the given filters.

        Args:
            person_id: omit for local inspection. None selects only general
                records. Bound callers are restricted
                to that person's facts PLUS character-general facts (NULL
                person_id) - a caller never sees another person's private facts.
            topic: optional exact topic filter.
            query: optional free-text matched against topic/value
                (case-insensitive).
            active_only: when True (default) return only 'active' revisions,
                which is how consumers see the current truth without history.
            limit: bounded result cap (1..max_limit).
            include_forgotten: with active_only=False, list tombstones too.
            terms: optional words of a message (recall.terms); ranks the whole
                table by them instead of by salience, and drops non-matches.
            hypotheses: with active_only, include unconfirmed inferences: as
                the "hypothesis" of their standing fact, or alone when it is gone.
            scope: projects asked about (default: those the terms' message names).
                Their facts and unscoped ones are returned, no other project's.
            hypothesis_details: with hypotheses, also return the paired row as
                "hypothesis_detail", only when both sides are visible in this read.
        """
        limit = max(1, min(int(limit), max_limit))
        where = ["character_id = ?"]
        params: list = [self.character_id]

        if active_only:
            where.append("status IN ('active', 'hypothesis')" if hypotheses else "status = 'active'")
        elif not include_forgotten:
            where.append("status != 'forgotten'")

        if topic:
            where.append("topic = ?")
            params.append(topic)

        if scope is None and terms is not None:
            scope = project_scope.asked(getattr(terms, "text", ""), self.character_id)
        if scope:
            where.append(f"{_project_of()} IN ('', {', '.join('?' for _ in scope)})")
            params.extend(sorted(scope))

        for clause, text_params in _text_clauses(query, terms, hypotheses):
            where.append(clause)
            params.extend(text_params)

        if person_id is not ALL_PEOPLE:
            # Person-bound callers see their facts plus general (NULL person)
            # facts, never a different person's private facts.
            where.append("(person_id = ? OR person_id IS NULL)")
            params.append(person_id)

        sql = (
            f"SELECT * FROM facts "
            f"WHERE {' AND '.join(where)} "
            f"ORDER BY salience DESC, created_at DESC, fact_id DESC"
        )
        if terms is None and not hypotheses and not local_mark.cloud():
            sql += " LIMIT ?"
            params.append(limit)
        rows = read_rows(self.storage_path, sql, params, strict=strict)
        facts = [self._row_to_fact(r) for r in rows]
        kept = 0
        if local_mark.cloud():
            facts = local_mark.visible(facts)
            kept = facts.kept
        if hypotheses:
            facts = _attach_hypotheses(facts, hypothesis_details=hypothesis_details)
        if terms is not None:
            facts = recall.rank(facts, terms, _fact_text, limit)
        return local_mark.Kept(local_mark.visible(facts[:limit]), kept)

    def get_fact(self, fact_id: int):
        """Fetch a single fact owned by this character, or None."""
        try:
            fact_id = int(fact_id)
        except (TypeError, ValueError):
            return None
        rows = read_rows(
            self.storage_path,
            "SELECT * FROM facts WHERE fact_id = ? AND character_id = ? "
            "AND status != 'forgotten'",
            [fact_id, self.character_id],
        )
        if not rows:
            return None
        return self._row_to_fact(rows[0])

    def count(self, character_id: str = None) -> int:
        """Total facts (all revisions) for a character."""
        cid = character_id or self.character_id
        rows = read_rows(
            self.storage_path,
            "SELECT COUNT(*) AS n FROM facts WHERE character_id = ?", [cid]
        )
        return int(rows[0]["n"]) if rows else 0

    def summary(self, *, person_id: str = None, topic: str = None,
                query: str = None, limit: int = RELEVANT_FACT_LIMIT, scope: set = None) -> str:
        """Human/LLM-readable summary of this character's most relevant active
        facts, with raw stable person ids omitted (labeled by display name only
        when a profile is available)."""
        facts = self.retrieve(
            person_id=person_id, topic=topic, query=query,
            active_only=True, limit=limit, hypotheses=True, scope=scope,
        )
        return render_facts(self.character_id, facts)

    @staticmethod
    def _row_to_fact(row: sqlite3.Row) -> dict:
        f = dict(row)
        if f.get("metadata_json"):
            try:
                f["metadata"] = json.loads(f["metadata_json"])
            except (json.JSONDecodeError, TypeError):
                f["metadata"] = None
        else:
            f["metadata"] = None
        f.pop("metadata_json", None)
        f["source_kind"] = f.get("source_kind") or "unknown"
        if isinstance(f["metadata"], dict) and isinstance(f["metadata"].get("project"), str):
            f["project"] = f["metadata"]["project"]
        return f


# ── per-character registry + contextvar resolution (same as identity/episodic) ──
_semantic_stores: dict[str, "SemanticMemoryStore"] = {}


def get_semantic_store(character_id: str = "sarah") -> "SemanticMemoryStore":
    """Look up (or lazily create) the semantic store for a character."""
    return character_store(_semantic_stores, SemanticMemoryStore, character_id)


def _active_store() -> "SemanticMemoryStore":
    """Resolve the store for whichever character's tool-call loop is running."""
    return get_semantic_store(active_character_id.get())


def _clear_semantic_store_cache():
    _semantic_stores.clear()


# ── model-visible summary ──────────────────────────────────────────────
def _person_label(character_id: str, person_id: str) -> str:
    """Human/presentation label for a person, omitting raw stable person id."""
    try:
        from modules.soul.person_profiles import get_person_profile_store
    except Exception:  # noqa: BLE001 - profiler store is optional for rendering
        return ""
    profile = get_person_profile_store(character_id).get_profile(person_id)
    if profile is None or local_mark.hidden({local_mark.FIELD: profile.get("name_local_only")}):
        return ""
    name = profile.get("display_name") or ""
    return name


def fact_entries(character_id: str, facts: list, *, with_ids: bool = False) -> list:
    """(content, label tail) for each active fact and unconfirmed hypothesis. Raw stable person ids are never
    shown: a person is labeled by display name only (or not at all when unknown).
    with_ids prefixes each line with its fact id so a tool caller can retract it."""
    entries = []
    for fact in facts:
        if fact.get("status") not in ("active", "hypothesis"):
            continue
        parts = [""]
        if fact.get("person_id"):
            label = _person_label(character_id, fact["person_id"])
            if label:
                parts.append(f"about {label[:80]}")
        parts.append(source_kind_label(fact.get("source_kind")))
        parts.append(f"confidence {fact['confidence']:.2f}")
        if fact["status"] == "hypothesis":
            parts.append("unconfirmed")
        tail = " - ".join(parts) + local_mark.label(fact)
        if fact.get("project"):
            tail += f" [project: {fact['project'][:60]}]"
        if fact.get("source_episode_id"):
            tail += f" [from episode #{fact['source_episode_id']}]"
        number = f"#{fact['fact_id']} " if with_ids else ""
        entries.append((f"- {number}[{fact['topic']}] {fact['value']}", tail))
        if "hypothesis" in fact:
            entries.append((f"  you also inferred: {fact['hypothesis']}", " (unconfirmed)"))
    return entries


def render_facts(character_id: str, facts: list, *, with_ids: bool = False) -> str:
    """Concise, model-visible rendering of the current facts."""
    entries = fact_entries(character_id, facts, with_ids=with_ids)
    text = "\n".join(body + tail for body, tail in entries)
    return local_mark.with_note(text, getattr(facts, "kept", 0), "fact", "facts")


def semantic_fact_summary(character_id: str = None, *, person_id: str = None,
                          limit: int = RELEVANT_FACT_LIMIT, topic: str = None,
                          query: str = None) -> str:
    """A concise semantic-memory summary the model can read each turn.

    Scope is derived the same way context assembly does: character from
    character_id (or active_character_id), person from person_id (or
    active_person_id). Results are bounded and rendered without raw person ids.
    """
    cid = character_id or active_character_id.get()
    person = person_id if person_id is not None else active_person_id.get()
    facts = get_semantic_store(cid).retrieve(
        person_id=person, topic=topic, query=query, active_only=True, limit=limit,
        hypotheses=True,
    )
    return render_facts(cid, facts)
