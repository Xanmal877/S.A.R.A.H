"""What one repository says about itself. Nothing in it is changed."""
from dataclasses import dataclass, field
from datetime import datetime
import os
from pathlib import Path
import re

from modules.projects import notes
from modules.projects.git import Git, GitFailed

NAME_CHARS = 100
SUBJECT_CHARS = 150
MAX_TIMED_FILES = 500
GIT_DATA = ("HEAD", "config", "index", "objects", "refs", "packed-refs", "logs", "info",
            "objects/pack", "objects/info", "refs/heads")
OPERATIONS = (("MERGE_HEAD", "merge"), ("rebase-merge", "rebase"), ("rebase-apply", "rebase"),
              ("CHERRY_PICK_HEAD", "cherry-pick"), ("REVERT_HEAD", "revert"))
OUTSIDE = "its git data is outside the shared folders, so it was not read"
# Fields before the path in one `status --porcelain=v2 -z` entry.
_FIELDS = {"1": 8, "u": 10, "?": 1}


@dataclass
class Project:
    path: Path
    name: str
    problem: str = ""
    kind: str = ""
    parent: str = ""
    branch: str = ""
    head: str = ""
    upstream: str = ""
    ahead: int = None
    behind: int = None
    changed: int = 0
    untracked: int = 0
    stashes: int = 0
    filtered: bool = False
    operation: str = ""
    committed: datetime = None
    subject: str = ""
    week: int = 0
    oldest_change: float = None
    newest_change: float = None
    note_file: str = ""
    notes: list = field(default_factory=list)
    seen_at: str = ""
    new_commits: int = None

    def worked(self) -> float:
        return max(self.committed.timestamp() if self.committed else 0, self.newest_change or 0)


def _git_dirs(git: Git, may_see) -> Path:
    """The git dir, refused when anything git would read lies elsewhere."""
    lines = git.run("rev-parse", "--absolute-git-dir", "--git-common-dir").split("\n")
    own, common = Path(lines[0]), Path(git.path, lines[1])
    read = [own, common, *(folder / name for folder in (own, common) for name in GIT_DATA)]
    try:
        borrowed = (common / "objects/info/alternates").read_text(errors="replace").splitlines()
    except OSError:
        borrowed = []
    read += [common / "objects" / line for line in borrowed if line and not line.startswith("#")]
    if not all(may_see(path) for path in read if os.path.lexists(path)):
        raise GitFailed(OUTSIDE)
    return own


def _lineage(project: Project, own: Path) -> None:
    """A linked worktree or a submodule names the project it belongs to."""
    parts = own.parts
    kind = "worktree" if "worktrees" in parts else "submodule" if "modules" in parts else ""
    if not kind or not (project.path / ".git").is_file():
        return
    parent = Path(*parts[:parts.index(".git")]) if ".git" in parts else own.parents[1]
    project.kind, project.parent = kind, notes.clean(parent.name, NAME_CHARS)


def _branch_line(project: Project, key: str, value: str) -> None:
    if key == "branch.head":
        project.branch = notes.clean(value, NAME_CHARS)
    elif key == "branch.oid" and value != "(initial)":
        project.head = value
    elif key == "branch.upstream":
        project.upstream = notes.clean(value, NAME_CHARS)
    elif key == "branch.ab":
        ahead, behind = value.split()
        project.ahead, project.behind = int(ahead), -int(behind)
    elif key == "stash":
        project.stashes = int(value)


def _status(project: Project, git: Git) -> None:
    out = git.run("status", "--porcelain=v2", "--branch", "--show-stash", "--no-renames",
                  "--untracked-files=all", "--ignore-submodules=all", "-z")
    paths = []
    for entry in filter(None, out.split("\0")):
        if entry.startswith("# "):
            _branch_line(project, *entry[2:].split(" ", 1))
            continue
        kind = entry[0]
        path = entry.split(" ", _FIELDS.get(kind, 1))[-1]
        # An untracked "folder/" is another repository: it is counted as itself.
        if kind == "?" and path.endswith("/"):
            continue
        project.untracked += kind == "?"
        project.changed += kind != "?"
        paths.append(path)
    _change_times(project, paths[:MAX_TIMED_FILES])


def _change_times(project: Project, paths: list) -> None:
    times = []
    for path in paths:
        try:
            times.append(os.lstat(project.path / path).st_mtime)
        except OSError:
            continue
    if times:
        project.oldest_change, project.newest_change = min(times), max(times)


def _commits(project: Project, git: Git, mark) -> None:
    if not project.head:
        return
    out = git.run("log", "-1", "--no-show-signature", "--no-ext-diff", "--no-textconv",
                  "--format=%cI%x00%s", "HEAD", "--")
    when, subject = out.rstrip("\n").split("\0", 1)
    project.committed = datetime.fromisoformat(when).astimezone()
    project.subject = notes.clean(subject, SUBJECT_CHARS)
    project.week = int(git.run("rev-list", "--count", "--since-as-filter=7.days.ago", "HEAD", "--"))
    if mark:
        _since(project, git, mark)


def _since(project: Project, git: Git, mark: dict) -> None:
    """How many commits are new since the last look; unknown when that commit is gone."""
    project.seen_at = mark["at"]
    if mark["commit"] == project.head:
        project.new_commits = 0
    elif re.fullmatch(r"[0-9a-f]{40,64}", mark["commit"]):
        try:
            count = int(git.run("rev-list", "--count", f"{mark['commit']}..HEAD", "--"))
            project.new_commits = count or None
        except GitFailed:
            pass


def read(path: Path, deadline: float, may_see, mark=None) -> Project:
    project = Project(path, notes.clean(path.name, NAME_CHARS))
    git = Git(path, deadline)
    try:
        own = _git_dirs(git, may_see)
        _lineage(project, own)
        project.operation = next((what for name, what in OPERATIONS if (own / name).exists()), "")
        project.filtered = git.disable_filters()
        _status(project, git)
        _commits(project, git, mark)
    except GitFailed as e:
        project.problem = str(e)
    except (ValueError, IndexError):
        project.problem = "git could not read it"
    project.note_file, project.notes = notes.read(path)
    return project
