"""Old states, newer states and the one backup before an upgrade (#111).

state/written_by.json says which code last prepared this state. It lives under state/ so
that a backup holds it and a restore brings the older one back."""
from contextlib import closing
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3

from modules import backup
from modules.inbox import store as inbox_store
from modules.inner_world import store as inner_world_store
from modules.memory.json_file_store import state_root, write_json_atomic
from modules.projects import store as project_store
from modules.soul.action_proposals.action_proposals import PROPOSALS_VERSION
from modules.soul.goals.goals import GOALS_VERSION
from modules.soul.person_profiles.person_profile import PERSON_PROFILES_VERSION
from modules.soul.reflection_log.reflection_log import REFLECTION_LOG_VERSION

WRITTEN_BY = "state/written_by.json"
SUFFIX = "-before-upgrade"
KEEP = 5
_MADE = re.compile(r"\d{8}T\d{6}Z" + SUFFIX)
REPO = Path(__file__).resolve().parents[1]

# (file, version field or None, the newest version this code knows, type of the whole file)
CHARACTER_FILES = (
    ("action_proposals.json", "version", PROPOSALS_VERSION, dict),
    ("briefing.json", "version", 1, dict),
    ("routines.json", "version", 1, dict),
    ("commitment.json", "version", 1, dict),
    ("conversations.json", "version", 1, dict),
    ("episodes.sqlite", "user_version", 0, None),
    ("forgotten.json", "version", 1, dict),
    ("goals.json", "version", GOALS_VERSION, dict),
    ("history.json", None, None, list),
    ("identity_state.json", "schema_version", 1, dict),
    ("inbox.json", "version", inbox_store.VERSION, dict),
    ("inner_world.json", "version", inner_world_store.VERSION, dict),
    ("lessons.json", "version", 1, dict),
    ("memory.json", None, None, dict),
    ("mental_state.json", "version", 1, dict),
    ("person_profiles.json", "version", PERSON_PROFILES_VERSION, dict),
    ("projects.json", "version", project_store.VERSION, dict),
    ("reflection_log.json", "version", REFLECTION_LOG_VERSION, dict),
    ("semantic_memory.sqlite", "user_version", 0, None),
)
ROOT_FILES = (
    ("auto_backup.json", None, None, dict),
    ("held_notifications.json", "version", 1, dict),
    ("hive_config.json", None, None, dict),
    ("operator_stop.json", None, None, dict),
    ("place.json", "version", 1, dict),
    ("quiet_hours.json", "version", 1, dict),
    ("remember.json", "version", 1, dict),
    ("screen_exclusions.json", None, None, dict),
    ("screen_grant.json", None, None, dict),
    ("shared_folders.json", None, None, dict),
    ("tool_counts.json", "version", 1, dict),
    ("usage.json", None, None, dict),
    ("usage_limits.json", None, None, dict),
    ("kept_models.json", "version", 1, dict),
)
# Columns that opening an older database adds.
ADDED_COLUMNS = {"episodes.sqlite": ("episodes", ("source_kind", "project", "origin_kind",
                                                 "origin_ref", "origin_sha256")),
                 "semantic_memory.sqlite": ("facts", ("source_kind",))}
SCHEMA = {name: known for name, _, known, _ in (*CHARACTER_FILES, *ROOT_FILES) if known is not None}


class Refused(SystemExit):
    """The daemon must not start; the message says why and what to do."""


def code_version() -> str:
    """The checked-out commit, or without git the date of the newest source file."""
    try:
        return _commit(REPO / ".git")[:12]
    except (OSError, ValueError):
        newest = max(path.stat().st_mtime for path in (REPO / "modules").rglob("*.py"))
        return datetime.fromtimestamp(newest, timezone.utc).strftime("%Y-%m-%d")


def _commit(git: Path) -> str:
    if git.is_file():  # a worktree
        git = (git.parent / git.read_text().removeprefix("gitdir:").strip()).resolve()
    head = (git / "HEAD").read_text().strip()
    if not head.startswith("ref: "):
        return head
    ref = head.removeprefix("ref: ")
    common = git / (git / "commondir").read_text().strip() if (git / "commondir").is_file() else git
    for loose in (git / ref, common / ref):
        if loose.is_file():
            return loose.read_text().strip()
    for line in (common / "packed-refs").read_text().splitlines():
        if line.endswith(" " + ref):
            return line.split()[0]
    raise ValueError(f"no commit for {ref}")


def _present(root) -> list:
    """(shown name, path, row) of every known store file that exists."""
    folder = root / "state"
    characters = sorted(p for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []
    wanted = [(path / row[0], row) for path in characters for row in CHARACTER_FILES]
    wanted += [(root / row[0], row) for row in ROOT_FILES]
    return [(path.relative_to(root).as_posix(), path, row) for path, row in wanted if path.is_file()]


def _look_json(path, field, kind) -> tuple:
    """(version or None, what would be added, problem or None)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as e:
        return None, [], f"unreadable ({type(e).__name__})"
    if type(data) is not kind:
        return None, [], f"holds a {type(data).__name__}, not a {kind.__name__}"
    return (data.get(field) if field else None), [], None


def _look_sqlite(path) -> tuple:
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            if (result := conn.execute("PRAGMA quick_check").fetchone()[0]) != "ok":
                return None, [], f"damaged: {result}"
            table, wanted = ADDED_COLUMNS[path.name]
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            added = [f"column {column} in {table}" for column in wanted
                     if columns and column not in columns]
            return conn.execute("PRAGMA user_version").fetchone()[0], added, None
    except sqlite3.Error as e:
        return None, [], f"unreadable ({e})"


def _unjudged(root, known) -> list:
    """Character files whose versions their own loaders judge; listed, so nothing is left out."""
    names = sorted(path.relative_to(root).as_posix() for path in (root / "state").glob("*/*")
                   if path.is_file() and path.suffix in (".json", ".sqlite")
                   and not path.name.startswith("."))
    return [{"name": name, "version": None, "added": [], "problem": None, "newer": False}
            for name in names if name not in known]


def survey() -> list:
    """What is there, changing nothing."""
    root, found = state_root(), []
    for name, path, (_, field, known, kind) in _present(root):
        version, added, problem = _look_sqlite(path) if kind is None else _look_json(path, field, kind)
        newer = version is not None and known is not None and (type(version) is int and version > known)
        if not problem and version is not None and known is not None and version != known:
            problem = (f"written by a newer S.A.R.A.H (version {version}, this code knows {known})"
                       if newer else f"unsupported version {version!r}")
        found.append({"name": name, "version": version, "added": added, "problem": problem,
                      "newer": newer})
    return found + _unjudged(root, {row["name"] for row in found})


def written_by() -> dict | None:
    """The record, {} when there is none, None when it cannot be read."""
    try:
        data = json.loads((state_root() / WRITTEN_BY).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("schema"), dict) else None


def _newer(found) -> list:
    """Why this state is from a newer version; empty when it is not."""
    reasons = [f"{row['name']}: {row['problem']}" for row in found if row["newer"]]
    for name, version in (written_by() or {}).get("schema", {}).items():
        if type(version) is int and version > SCHEMA.get(name, -1):
            reasons.append(f"{WRITTEN_BY}: {name} is at schema {version}")
    return reasons


def refuse_newer() -> None:
    """Raise Refused, having changed nothing, when newer code wrote this state."""
    if reasons := _newer(survey()):
        raise Refused(
            "Not starting: a newer S.A.R.A.H wrote this state, and this code would lose part of it.\n  "
            + "\n  ".join(reasons)
            + "\nNothing was changed. Run the newer code again, or restore a backup made before it "
              "(docs/backup-strategy.md, Going back).")


def upgrade_due() -> bool:
    record = written_by()
    return record is None or (record.get("code"), record.get("schema")) != (code_version(), SCHEMA)


def _has_state(root) -> bool:
    saved = any(path.is_file() and path.suffix != ".lock" for path in (root / "state").rglob("*"))
    return saved or any((root / row[0]).is_file() for row in ROOT_FILES)


def _back_up_before_upgrade(root) -> Path:
    stamp = backup._stamp(datetime.now(timezone.utc))
    made = root / "backups" / f"{stamp}{SUFFIX}"
    partial = made.with_name(made.name + ".partial")
    try:
        backup.create_backup(partial)
        if problems := backup.verify_backup(partial):
            raise ValueError("; ".join(problems[:5]))
        os.rename(partial, made)
    except Exception as e:  # whatever breaks, nothing may be written without the backup
        shutil.rmtree(partial, ignore_errors=True)
        raise Refused(
            f"Not starting: this code is new to the state and the backup before the upgrade failed: "
            f"{type(e).__name__}: {e}\nNothing was upgraded. Free disk space or repair the file named "
            f"(python sarah_ctl.py upgrade --check), then start again.") from e
    return made


def _drop_oldest(root) -> None:
    """Every code change makes one, so only the newest KEEP stay."""
    made = sorted(path for path in (root / "backups").iterdir()
                  if _MADE.fullmatch(path.name) and path.is_dir() and not path.is_symlink())
    for path in made[:-KEEP]:
        shutil.rmtree(path, ignore_errors=True)


def prepare() -> Path | None:
    """Call once at daemon start, before anything is written. Returns the backup made, if any."""
    refuse_newer()
    if not upgrade_due():
        return None
    root = state_root()
    made = _back_up_before_upgrade(root) if _has_state(root) else None
    write_json_atomic(root / WRITTEN_BY, {
        "code": code_version(), "schema": SCHEMA,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    if made:
        _drop_oldest(root)
        print(f"State backed up before the upgrade: {made}")
    return made


def check_report() -> tuple[bool, list]:
    """(no problems, lines) for `sarah_ctl.py upgrade --check`."""
    found, record = survey(), written_by()
    lines = [f"state root: {state_root()}", f"this code: {code_version()}",
             "last prepared by: " + ("unreadable record" if record is None
                                     else str(record.get("code", "a version that did not say")))]
    for row in found:
        version = "" if row["version"] is None else f" (version {row['version']})"
        lines.append(f"  {row['name']}{version}")
        lines += [f"    will add: {what}" for what in row["added"]]
        lines += [f"    PROBLEM: {row['problem']}"] if row["problem"] else []
    newer = _newer(found)
    lines += [f"PROBLEM: {reason}" for reason in newer if reason.startswith(WRITTEN_BY)]
    if not found:
        lines.append("  no stores yet")
    elif upgrade_due() and not newer:
        lines.append(f"next daemon start: one backup <time>{SUFFIX}, then {WRITTEN_BY} is written")
    return not (newer or any(row["problem"] for row in found)), lines
