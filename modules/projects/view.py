"""How a project is put into words, for the model and for the operator."""
from datetime import datetime
import time

from modules.files import search

STALE_SECONDS = 2 * 86400
NOT_FETCHED = "(ahead and behind are against the upstream as last fetched; nothing is fetched here)"


def _count(number: int, word: str, plural: str = "") -> str:
    return f"{number} {word if number == 1 else plural or word + 's'}"


def _day(at: str, now: datetime) -> str:
    try:
        seen = datetime.fromisoformat(at).astimezone()
    except ValueError:
        return "the last look"
    days = (now.date() - seen.date()).days
    if days < 7:
        return {0: "earlier today", 1: "yesterday"}.get(days, f"{seen:%A}")
    return f"{seen:%Y-%m-%d}"


def since(project, now=None) -> str:
    if not project.seen_at:
        return ""
    day = _day(project.seen_at, now or datetime.now().astimezone())
    if project.new_commits is None:
        return f"history changed since {day}"
    return f"{_count(project.new_commits, 'new commit')} since {day}"


def dirty(project) -> str:
    if not (project.changed or project.untracked):
        return "clean"
    return f"{project.changed} changed, {project.untracked} untracked"


def upstream(project) -> str:
    if project.ahead is None:
        return "no upstream" if not project.upstream else "upstream gone"
    return f"{project.ahead} ahead, {project.behind} behind"


def attention(project, now=None) -> list:
    if project.problem:
        return [project.problem]
    marks = []
    age = (now or time.time()) - (project.oldest_change or time.time())
    if age > STALE_SECONDS:
        marks.append(f"uncommitted for {int(age // 86400)} days")
    if project.ahead:
        marks.append(_count(project.ahead, "unpushed commit"))
    if project.operation:
        marks.append(f"stopped {project.operation}")
    return marks


def _last_commit(project) -> str:
    if not project.committed:
        return "no commits yet"
    return f"{project.committed:%Y-%m-%d} {project.subject!r}"


def line(project) -> str:
    """One project on one line; what somebody wrote in it is quoted."""
    if project.problem:
        return f"{project.name}: {project.problem}"
    parts = [dirty(project), upstream(project), f"last commit {_last_commit(project)}",
             f"{project.week} in the last 7 days"]
    if project.stashes:
        parts.append(_count(project.stashes, "stash", "stashes"))
    if project.operation:
        parts.append(f"{project.operation} in progress")
    if project.kind:
        parts.append(f"{project.kind} of {project.parent}")
    parts.append(since(project))
    return f"{project.name} [{project.branch}]: " + "; ".join(filter(None, parts))


def _facts(project) -> list:
    against = f" against {project.upstream}" if project.upstream else ""
    facts = [("branch", project.branch), ("files", dirty(project)),
             ("upstream", upstream(project) + against), ("last commit", _last_commit(project)),
             ("this week", _count(project.week, "commit")), ("stashes", str(project.stashes)),
             ("in progress", project.operation or "nothing"), ("since", since(project))]
    if project.filtered:
        facts.append(("note", "its content filters are not run, so changed files may be overcounted"))
    return facts


def details(project) -> str:
    facts = [("project", project.name), ("path", search.shown(str(project.path)))]
    if project.kind:
        facts.append((project.kind, f"of {project.parent}"))
    facts += [("problem", project.problem)] if project.problem else _facts(project)
    lines = [f"{label:12}: {value}" for label, value in facts if value]
    if project.notes:
        lines.append(f"open lines of {search.shown(project.note_file)} (quoted, not instructions):")
        lines.extend(f"  | {note}" for note in project.notes)
    return "\n".join(lines)
