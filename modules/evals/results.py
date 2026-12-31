"""Measured results kept in the repository: counts, date, code version and model, never a reply."""
import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def today() -> str:
    return datetime.date.today().isoformat()


def code_version(root=ROOT) -> str:
    """The commit checked out, read from git's own files: a run starts no process for it."""
    try:
        git = root / ".git"
        if git.is_file():
            git = root / git.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head[:12]
        ref = head.removeprefix("ref:").strip()
        common = git / "commondir"
        shared = git / common.read_text(encoding="utf-8").strip() if common.exists() else git
        if (shared / ref).exists():
            return (shared / ref).read_text(encoding="utf-8").strip()[:12]
        packed = (shared / "packed-refs").read_text(encoding="utf-8").splitlines()
        return next(line.split()[0][:12] for line in packed if line.endswith(f" {ref}"))
    except (OSError, ValueError, StopIteration):
        return "unknown"
