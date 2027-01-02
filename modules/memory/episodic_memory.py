"""
Per-character episodic memory: an append-only, durable event record.

Backed by stdlib `sqlite3` only (no ORM, no third-party DB). One database per
character at ~/.sarah/state/{character_id}/episodes.sqlite, honoring
SARAH_STATE_DIR via modules.memory.json_file_store.state_dir.

Schema (small and explicit):
    id            INTEGER PRIMARY KEY AUTOINCREMENT
    recorded_at   TEXT     -- ISO-8601, lexicographically sortable
    character_id  TEXT     -- which character owns this episode
    person_id     TEXT     -- nullable; the stable id of the caller/person involved
    kind          TEXT     -- e.g. "conversation", "task", "observation"
    content       TEXT     -- free-text description of what happened
    source        TEXT     -- provenance: "cli", "voice", "discord", "manual", ...
    confidence    REAL 0-1 -- how sure we are this is accurate
    salience      REAL 0-1 -- how important/durable the memory is (ranking)
    goal_id       TEXT     -- nullable; link to an active goal this relates to
    metadata_json TEXT     -- free-form JSON metadata
    source_kind   TEXT     -- one of SOURCE_KINDS; NULL (legacy rows) reads as 'unknown'

Every query is fully parameterized (user-provided values are bound as ?  placeholders,
never interpolated into SQL). Retrieval never crosses character or person boundaries:
each query always filters by character_id, and a person scope restricts to that
episode's person (plus character-general episodes with NULL person_id), so a caller
never sees another person's private memories.

Capture is *explicit* in this phase: nothing auto-writes episodes; callers record
events deliberately. In particular the Discord bot does not auto-store every message.
"""

import json
import logging
import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta

from modules.memory import local_mark, passages, project_scope, recall
from modules.memory.semantic_memory import (
    add_column,
    add_local_only_column,
    add_source_kind_column,
    require_source_kind,
    source_kind_label,
)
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

logger = logging.getLogger("EpisodicMemory")

# Default bound for context/model-visible memory recall.
RELEVANT_MEMORY_LIMIT = 6

_SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at   TEXT    NOT NULL,
    character_id  TEXT    NOT NULL,
    person_id     TEXT,
    kind          TEXT    NOT NULL,
    content       TEXT    NOT NULL,
    source        TEXT    NOT NULL,
    confidence    REAL    NOT NULL DEFAULT 0.5,
    salience      REAL    NOT NULL DEFAULT 0.5,
    goal_id       TEXT,
    metadata_json TEXT,
    source_kind   TEXT
);
CREATE INDEX IF NOT EXISTS idx_episodes_char ON episodes (character_id);
CREATE INDEX IF NOT EXISTS idx_episodes_char_salience ON episodes (character_id, salience);
CREATE INDEX IF NOT EXISTS idx_episodes_char_time ON episodes (character_id, recorded_at);
""" + passages.SCHEMA

_INSERT = """
INSERT INTO episodes
    (recorded_at, character_id, person_id, kind, content, source,
     confidence, salience, goal_id, metadata_json, source_kind)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""


_NOT_FORGOTTEN = (
    """NOT (content = '' AND COALESCE(metadata_json, '') LIKE '{"forgotten": %')"""
)


# The goal-less memory of an action is its proposal once more: counts leave it to the proposals.
NOT_ACTION_ONLY = "NOT (source = 'action_proposals' AND goal_id IS NULL)"


# A cloud reader's rows, chosen by the database (local_mark.visible still looks at each).
_HAS_MARK = f"SELECT 1 FROM pragma_table_info('episodes') WHERE name = '{local_mark.FIELD}'"
_UNMARKED = f"({local_mark.FIELD} IS NULL OR {local_mark.FIELD} = 0)"
_RANKED_COLUMNS = "id, kind, content, salience, recorded_at"


def _episode_text(episode) -> str:
    return f"{episode['kind']} {episode['content']} {episode.get('project') or ''}"


_HAS_PROJECT = "SELECT 1 FROM pragma_table_info('episodes') WHERE name = 'project'"


_LINK_COLUMNS = ("project", "origin_kind", "origin_ref", "origin_sha256")
_PROJECT_INDEX = ("CREATE INDEX IF NOT EXISTS idx_episodes_char_project "
                  "ON episodes (character_id, project, recorded_at)")


def add_link_columns(conn) -> None:
    """The project, and where the episode came from (#134). Old rows keep NULL."""
    for column in _LINK_COLUMNS:
        add_column(conn, "episodes", column, "TEXT")
    with conn:
        conn.execute(_PROJECT_INDEX)


project_name = project_scope.name_of


_UNLINK = "origin_ref=NULL, origin_sha256=NULL"
# Another memory of the same passage (or the same file) must not lead back to it either,
# and the project was read out of those words.
_SAME_PASSAGE = (f"UPDATE episodes SET origin_kind='forgotten', project=NULL, {_UNLINK} "
                 "WHERE character_id=? AND origin_kind=? AND (origin_sha256=? OR (origin_kind='file' "
                 "AND json_extract(origin_ref, '$.path')=json_extract(?, '$.path')))")


def _erase(conn, where: str, params: tuple, tombstone: str) -> int:
    """Tombstone the matching episodes, inside the caller's transaction."""
    doomed = conn.execute(f"SELECT character_id, origin_kind, origin_sha256, origin_ref FROM episodes "
                          f"WHERE {where} AND origin_sha256 IS NOT NULL", params).fetchall()
    count = conn.execute(f"UPDATE episodes SET content='', metadata_json=?, project=NULL, "
                         f"origin_kind=NULL, {_UNLINK} WHERE {where}", (tombstone, *params)).rowcount
    conn.executemany(_SAME_PASSAGE, [tuple(row) for row in doomed])
    conn.execute(passages.DROP_UNPOINTED)
    return count


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _clamp(value, lo=0.0, hi=1.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.5
    return max(lo, min(hi, v))


def _to_kinds(kinds) -> list:
    """Normalize the kinds filter to a list of strings (empty when absent)."""
    if kinds is None:
        return []
    if isinstance(kinds, str):
        return [kinds]
    return [str(k) for k in kinds]


# What happened to an action; its one memory keeps the time of each (moments.py).
STAGES = ("decision", "attempt", "outcome")


def _stage_time(stage: str) -> str:
    return f"CASE WHEN json_valid(metadata_json) THEN json_extract(metadata_json, '$.stages.{stage}') END"


def _kind_filter(kinds: list) -> tuple:
    """(condition, parameters): that kind, or an action memory that reached that stage."""
    either = [f"kind IN ({', '.join('?' for _ in kinds)})"]
    either += [f"{_stage_time(kind)} IS NOT NULL" for kind in kinds if kind in STAGES]
    return f"({' OR '.join(either)})", kinds


def _span_filters(since, until, goal_id, about, project, kinds=()) -> list:
    """(condition, parameter) pairs; `since` and `until` are local days, both included. Asked for
    one stage, they are the days of that stage."""
    at = "recorded_at"
    if len(kinds) == 1 and kinds[0] in STAGES:
        at = f"COALESCE({_stage_time(kinds[0])}, recorded_at)"
    filters = []
    if since:
        filters.append((f"{at} >= ?", date.fromisoformat(str(since)).isoformat()))
    if until:
        after = date.fromisoformat(str(until)) + timedelta(days=1)
        filters.append((f"{at} < ?", after.isoformat()))
    if goal_id:
        filters.append(("goal_id = ?", goal_id))
    if about:
        filters.append(("person_id = ?", about))
    if project:
        filters.append(("project = ?", project_name(project)))
    return filters


class EpisodicMemoryStore:
    """Append-only episodic memory for a single character.

    The store is bound to one `character_id` (its database file lives under that
    character's state dir), so writes and reads are inherently character-scoped;
    the schema additionally carries the character_id so the column is explicit and
    queries filter on it as defence in depth.
    """

    def __init__(self, character_id: str = "sarah", storage_path: str = None):
        self.character_id = character_id
        self.storage_path = storage_path or os.path.join(
            state_dir(character_id), "episodes.sqlite"
        )
        self.storage_path = os.path.expanduser(self.storage_path)

    # ── low-level connection ──────────────────────────────────────────
    def _connect(self) -> sqlite3.Connection:
        conn = open_private_sqlite(self.storage_path)
        conn.row_factory = sqlite3.Row
        # _SCHEMA is multiple statements (CREATE TABLE + indexes), which
        # conn.execute() rejects; executescript runs them together.
        with conn:
            conn.executescript(_SCHEMA)
        add_source_kind_column(conn, "episodes")
        add_local_only_column(conn, "episodes")
        add_link_columns(conn)
        return conn

    # ── write ─────────────────────────────────────────────────────────
    def record(self, kind: str, content: str, source: str = "local",
               *, person_id: str = None, confidence: float = 0.5,
               salience: float = 0.5, goal_id: str = None,
               metadata: dict = None, recorded_at: str = None,
               source_kind: str = "inferred", project: str = None,
               origin: tuple = None, local_only: bool = False) -> int:
        """Append one episode and return its new row id (or None on failure).
        `origin` is (kind, reference, sha256 of the passage), set by the runtime only."""
        require_source_kind(source_kind)
        recorded_at = recorded_at or _now_iso()
        metadata_json = json.dumps(metadata) if metadata is not None else None
        params = (
            recorded_at,
            self.character_id,
            person_id if person_id else None,
            kind,
            content,
            source,
            _clamp(confidence),
            _clamp(salience),
            goal_id if goal_id else None,
            metadata_json,
            source_kind,
        )
        try:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(_INSERT, params)
                    row_id = cur.lastrowid
                    # Only the runtime records tool evidence, in its own fixed words.
                    if local_only or (source_kind != "tool_evidence" and local_mark.stamp()):
                        conn.execute("UPDATE episodes SET local_only=1 WHERE id=?", (row_id,))
                    if project or origin:
                        conn.execute("UPDATE episodes SET project=?, origin_kind=?, origin_ref=?, "
                                     "origin_sha256=? WHERE id=?",
                                     (project_name(project) or None, *(origin or (None,) * 3), row_id))
            finally:
                conn.close()
            return row_id
        except sqlite3.Error as e:
            logger.warning("episodic write failed for %s: %s", self.storage_path, e)
            return None

    def add_moment(self, person_id: str, goal_id: str, salience: float, source_kind: str, **row) -> int:
        """An action's one memory. Numbered below zero, so it takes no number from the other
        memories; the number is returned."""
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            number = conn.execute("SELECT MIN(COALESCE(MIN(id), 0), 0) - 1 FROM episodes").fetchone()[0]
            conn.execute("INSERT INTO episodes (id, recorded_at, character_id, person_id, kind, content, "
                         "source, confidence, salience, goal_id, source_kind) VALUES (?, ?, ?, ?, "
                         "'action', '', 'action_proposals', 1.0, ?, ?, ?)",
                         (number, row["recorded_at"], self.character_id, person_id, salience, goal_id,
                          source_kind))
        self.rewrite_moment(number, **row)
        return number

    def rewrite_moment(self, episode_id: int, *, content: str, recorded_at: str, metadata: dict,
                       project: str, origin: tuple, local_only: bool) -> None:
        """An action went on. A forgotten memory stays forgotten; the mark is only ever added."""
        with closing(self._connect()) as conn, conn:
            conn.execute(
                f"UPDATE episodes SET content=?, recorded_at=?, metadata_json=?, project=?, "
                f"origin_kind=?, origin_ref=?, origin_sha256=?, "
                f"local_only=CASE WHEN ? THEN 1 ELSE local_only END "
                f"WHERE id=? AND character_id=? AND {_NOT_FORGOTTEN}",
                (content, recorded_at, json.dumps(metadata), project_name(project) or None, *origin,
                 local_only, episode_id, self.character_id))

    def forget_episode(self, episode_id: int, reason: str) -> int:
        """Operator only: erase an episode's content and metadata, keeping a
        tombstone. Returns the number of rows forgotten."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("forgetting needs a reason")
        if not os.path.exists(self.storage_path):
            return 0
        conn = self._connect()
        try:
            conn.execute("PRAGMA secure_delete=ON")
            with conn:
                count = _erase(conn, f"id=? AND character_id=? AND {_NOT_FORGOTTEN}",
                               (episode_id, self.character_id), forgotten_tombstone(reason, _now_iso()))
            compact_after_erase(conn)
        finally:
            conn.close()
        return count

    def forget_before(self, cutoff: str, reason: str, *, apply: bool = True) -> int:
        """Operator only: erase every episode recorded before `cutoff` (local ISO
        time), keeping tombstones. With apply=False only count them."""
        reason = (reason or "").strip()
        if not reason:
            raise ValueError("forgetting needs a reason")
        if not os.path.exists(self.storage_path):
            return 0
        where = f"character_id=? AND recorded_at < ? AND {_NOT_FORGOTTEN}"
        params = (self.character_id, cutoff)
        conn = self._connect()
        try:
            if not apply:
                return conn.execute(f"SELECT COUNT(*) FROM episodes WHERE {where}", params).fetchone()[0]
            conn.execute("PRAGMA secure_delete=ON")
            with conn:
                count = _erase(conn, where, params, forgotten_tombstone(reason, _now_iso()))
            if count:
                compact_after_erase(conn)
        finally:
            conn.close()
        return count

    def linked(self) -> list:
        """The episodes that still point at a passage."""
        if not os.path.exists(self.storage_path):
            return []
        conn = self._connect()
        try:
            rows = conn.execute("SELECT * FROM episodes WHERE character_id=? AND origin_sha256 IS NOT NULL",
                                (self.character_id,)).fetchall()
        finally:
            conn.close()
        return [self._row_to_episode(row) for row in rows]

    def drop_sources(self, episode_ids: list) -> None:
        """These episodes' passages were forgotten: keep the episode, lose the way back."""
        if not episode_ids:
            return
        conn = self._connect()
        try:
            conn.execute("PRAGMA secure_delete=ON")
            with conn:
                conn.executemany(f"UPDATE episodes SET origin_kind='forgotten', project=NULL, {_UNLINK} WHERE id=?",
                                 [(number,) for number in episode_ids])
                conn.execute(passages.DROP_UNPOINTED)
            compact_after_erase(conn)
        finally:
            conn.close()

    # ── read ─────────────────────────────────────────────────────────
    def retrieve(self, query: str = None, *, person_id=ALL_PEOPLE,
                 kinds=None, limit: int = 20, rank: str = "salience", strict: bool = False,
                 max_limit: int = 200, terms: list = None, since: str = None,
                 until: str = None, goal_id: str = None, about: str = None,
                 project: str = None, scope: set = None) -> list:
        """Return episodes for this character matching the given filters.

        Args:
            query: optional free-text matched against content/kind (case-insensitive).
            person_id: omit for local inspection. None selects only general
                records. Bound callers are restricted to
                that person's episodes PLUS character-general episodes (NULL
                person_id). A caller never sees another person's private episodes.
            kinds: optional single kind or iterable of kinds.
            limit: bounded result cap (1..max_limit).
            terms: optional words of a message (recall.terms); ranks the whole
                table by them instead of by `rank`, and drops non-matches.
            rank: "salience" (default) ranks by salience then recency; "recency"
                ranks by recorded_at only.
            since, until: local days (YYYY-MM-DD), both included. ValueError if not.
            goal_id, about: only that goal's, or only that person's, episodes.
            project: only that project's episodes (ignoring case).
            scope: projects asked about (default: those the terms' message names).
                Their episodes and unscoped ones are returned, no other project's.

        When the terms name a period, the result is that period's episodes,
        matches first (recall.PeriodAnswer), and nothing from outside it.
        """
        limit = max(1, min(int(limit), max_limit))
        if scope is None and terms is not None:
            scope = project_scope.asked(getattr(terms, "text", ""), self.character_id)
        asked = getattr(terms, "period", None)
        if asked and not (since or until):
            return self._period_answer(terms, asked, limit, person_id=person_id, kinds=kinds,
                                       goal_id=goal_id, about=about, project=project,
                                       strict=strict, scope=scope)
        where = ["character_id = ?", _NOT_FORGOTTEN]
        params: list = [self.character_id]

        kinds = _to_kinds(kinds)
        if kinds:
            condition, values = _kind_filter(kinds)
            where.append(condition)
            params.extend(values)

        if query:
            where.append("(content LIKE ? OR kind LIKE ?)")
            params.extend([f"%{query}%", f"%{query}%"])

        linked = bool(terms is not None or scope) and bool(
            read_rows(self.storage_path, _HAS_PROJECT, [], strict=strict))
        if terms is not None:
            columns = ("content", "kind", "project") if linked else ("content", "kind")
            clause, like_params = recall.like_clause(terms, columns)
            where.append(clause)
            params.extend(like_params)

        if scope and linked:
            where.append(f"(project IS NULL OR project IN ({', '.join('?' for _ in scope)}))")
            params.extend(sorted(scope))

        if project and os.path.exists(self.storage_path):
            self._connect().close()  # an older database gets the column before it is searched
        for condition, value in _span_filters(since, until, goal_id, about, project, kinds):
            where.append(condition)
            params.append(value)

        if person_id is not ALL_PEOPLE:
            # Person-bound callers see their episodes plus general (NULL person)
            # episodes, never a different person's private ones.
            where.append("(person_id = ? OR person_id IS NULL)")
            params.append(person_id)

        marks = local_mark.cloud() and bool(read_rows(self.storage_path, _HAS_MARK, [], strict=strict))
        if terms is not None:
            episodes, kept = self._ranked(where, params, terms, limit, marks, strict, linked)
        else:
            where, kept = self._without_held_back(where, params, marks, strict)
            order = ("recorded_at DESC, id DESC" if rank == "recency"
                     else "salience DESC, recorded_at DESC, id DESC")
            rows = read_rows(self.storage_path, f"SELECT * FROM episodes WHERE {' AND '.join(where)} "
                             f"ORDER BY {order} LIMIT ?", [*params, limit], strict=strict)
            episodes = [self._row_to_episode(r) for r in rows]
        return local_mark.Kept(local_mark.visible(episodes), kept)

    def _without_held_back(self, where: list, params: list, marks: bool, strict: bool) -> tuple:
        """A cloud reader's conditions, and how many matching rows they hold back from it."""
        if not marks:
            return where, 0
        held = read_rows(self.storage_path, f"SELECT COUNT(*) AS n FROM episodes WHERE "
                         f"{' AND '.join(where)} AND NOT {_UNMARKED}", params, strict=strict)
        return [*where, _UNMARKED], int(held[0]["n"]) if held else 0

    def _ranked(self, where: list, params: list, terms: list, limit: int, marks: bool,
                strict: bool, linked: bool) -> tuple:
        """Ranks what ranking needs of every candidate, then reads only the winners whole."""
        columns = f"{_RANKED_COLUMNS}, {local_mark.FIELD}" if marks else _RANKED_COLUMNS
        columns += ", project" if linked else ""
        rows = read_rows(self.storage_path, f"SELECT {columns} FROM episodes "
                         f"WHERE {' AND '.join(where)}", params, strict=strict)
        light, kept = [dict(r) for r in rows], 0
        if marks:
            light = local_mark.visible(light)
            where, kept = [*where, _UNMARKED], light.kept
        best = [row["id"] for row in recall.rank(light, terms, _episode_text, limit)]
        if not best:
            return [], kept
        chosen = ", ".join("?" for _ in best)
        rows = read_rows(self.storage_path, f"SELECT * FROM episodes WHERE id IN ({chosen}) "
                         f"AND {' AND '.join(where)}", [*best, *params], strict=strict)
        whole = {row["id"]: row for row in rows}
        return [self._row_to_episode(whole[number]) for number in best if number in whole], kept

    def _period_answer(self, terms: list, asked: tuple, limit: int, **filters):
        rows = self.retrieve(since=asked[0], until=asked[1], limit=1 << 31, max_limit=1 << 31,
                             **filters)
        matched = recall.rank(rows, terms, _episode_text)
        chosen = {e["id"] for e in matched}
        matched += [e for e in rows if e["id"] not in chosen]
        answer = recall.PeriodAnswer(matched[:limit])
        answer.kept = getattr(rows, "kept", 0)
        return answer

    def get_by_id(self, episode_id: int):
        """Fetch a single episode owned by this character, or None.

        Used by semantic consolidation to verify provenance: an episode may
        only be read (and turned into a fact) when it belongs to this store's
        character. Returns the episode dict or None when missing / not owned.
        """
        try:
            episode_id = int(episode_id)
        except (TypeError, ValueError):
            return None
        rows = read_rows(
            self.storage_path,
            f"SELECT * FROM episodes "
            f"WHERE id = ? AND character_id = ? AND {_NOT_FORGOTTEN}",
            [episode_id, self.character_id],
        )
        if not rows:
            return None
        return self._row_to_episode(rows[0])

    def count(self, character_id: str = None) -> int:
        """Total episodes for a character (defaults to this store's character)."""
        cid = character_id or self.character_id
        rows = read_rows(
            self.storage_path,
            "SELECT COUNT(*) AS n FROM episodes WHERE character_id = ?", [cid]
        )
        return int(rows[0]["n"]) if rows else 0

    def summary(self, *, person_id: str = None, query: str = None,
                kinds=None, limit: int = RELEVANT_MEMORY_LIMIT,
                rank: str = "salience", scope: set = None) -> str:
        """Human/LLM-readable summary of this character's most relevant
        episodes, with raw stable person ids omitted (labeled by display name
        only when a profile is available)."""
        episodes = self.retrieve(
            query=query, person_id=person_id, kinds=kinds,
            limit=limit, rank=rank, scope=scope,
        )
        return render_episodes(self.character_id, episodes)

    @staticmethod
    def _row_to_episode(row: sqlite3.Row) -> dict:
        ep = dict(row)
        if ep.get("metadata_json"):
            try:
                ep["metadata"] = json.loads(ep["metadata_json"])
            except (json.JSONDecodeError, TypeError):
                ep["metadata"] = None
        else:
            ep["metadata"] = None
        ep.pop("metadata_json", None)
        ep["source_kind"] = ep.get("source_kind") or "unknown"
        for column in _LINK_COLUMNS:
            ep.setdefault(column, None)
        return ep


# ── per-character registry + contextvar resolution (same as identity/person) ──
_episodic_stores: dict[str, "EpisodicMemoryStore"] = {}


def get_episodic_store(character_id: str = "sarah") -> "EpisodicMemoryStore":
    """Look up (or lazily create) the episodic store for a character."""
    return character_store(_episodic_stores, EpisodicMemoryStore, character_id)


def _active_store() -> "EpisodicMemoryStore":
    """Resolve the store for whichever character's tool-call loop is running."""
    return get_episodic_store(active_character_id.get())


def _clear_episodic_store_cache():
    _episodic_stores.clear()


# ── model-visible summary ──────────────────────────────────────────────
def _person_label(character_id: str, person_id: str) -> str:
    """Human/presentation label for a person, omitting raw stable person id.

    Uses the person's display name when a profile exists; otherwise we emit no
    person label at all rather than leaking the opaque stable id into model text.
    """
    try:
        from modules.soul.person_profiles import get_person_profile_store
    except Exception:  # noqa: BLE001 - profiler store is optional for rendering
        return ""
    profile = get_person_profile_store(character_id).get_profile(person_id)
    if profile is None or local_mark.hidden({local_mark.FIELD: profile.get("name_local_only")}):
        return ""
    name = profile.get("display_name") or ""
    return name


def episode_entries(character_id: str, episodes: list) -> list:
    """(content, label tail) for each episode. Raw stable person ids are never
    shown: a person is labeled by display name only (or not at all when unknown)."""
    if isinstance(episodes, recall.PeriodAnswer) and not episodes:
        return [("no memories from that period", "")]
    entries = []
    for ep in episodes:
        parts = [""]
        if ep.get("person_id"):
            label = _person_label(character_id, ep["person_id"])
            if label:
                parts.append(f"about {label[:80]}")
        parts.append(source_kind_label(ep.get("source_kind")))
        parts.append(f"confidence {ep['confidence']:.2f}")
        tail = " - ".join(parts) + local_mark.label(ep)
        if ep.get("project"):
            tail += f" [project: {ep['project'][:60]}]"
        if ep.get("goal_id"):
            tail += f" [goal: {ep['goal_id']}]"
        entries.append((f"- [{ep['kind']}] {ep['content']}", tail))
    return entries


def render_episodes(character_id: str, episodes: list) -> str:
    """Concise, model-visible rendering of episodes."""
    text = "\n".join(body + tail for body, tail in episode_entries(character_id, episodes))
    return local_mark.with_note(text, getattr(episodes, "kept", 0), "memory", "memories")


def episodic_memory_summary(character_id: str = None, *, person_id: str = None,
                            limit: int = RELEVANT_MEMORY_LIMIT, query: str = None,
                            kinds=None, rank: str = "salience") -> str:
    """A concise memory summary the model can read each turn.

    Scope is derived the same way context assembly does: character from
    character_id (or active_character_id), person from person_id (or
    active_person_id). Results are bounded and rendered without raw person ids.
    """
    cid = character_id or active_character_id.get()
    person = person_id if person_id is not None else active_person_id.get()
    episodes = get_episodic_store(cid).retrieve(
        query=query, person_id=person, kinds=kinds, limit=limit, rank=rank
    )
    return render_episodes(cid, episodes)
