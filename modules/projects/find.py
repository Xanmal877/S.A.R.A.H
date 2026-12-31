"""Which git repositories lie in the shared folders this caller may see."""
import os
import stat
import time
from pathlib import Path

from modules.files import search, shared

MAX_DEPTH = 4
MAX_REPOS = 200
MAX_SECONDS = 5.0


class Finder:
    """One bounded walk. Links are never followed; the sharing rules of the file
    tools decide what is entered."""

    def __init__(self, local: bool):
        self.local = local
        self.folders = shared.load()
        self.roots = sorted(path for path, cloud in self.folders.items() if local or cloud)
        self.blocked = shared.blocked_dirs()
        self.deadline = time.monotonic() + MAX_SECONDS
        self.cut = None

    def may_see(self, path: Path) -> bool:
        real = shared.real_path(path)
        root = shared.containing(real, self.folders)
        return (root is not None and (self.local or self.folders[root])
                and not any(real.is_relative_to(folder) for folder in self.blocked))

    def repositories(self) -> list:
        found = []
        pending = [(root, 0) for root in reversed(self.roots)]
        while pending:
            if time.monotonic() >= self.deadline:
                self.cut = f"stopped looking after {MAX_SECONDS:g} seconds"
                break
            folder, depth = pending.pop()
            try:
                holds_git, below = self._look(folder)
            except OSError:
                continue
            if holds_git and len(found) == MAX_REPOS:
                self.cut = f"stopped at {MAX_REPOS} projects"
                break
            if holds_git:
                found.append(folder)
            if depth < MAX_DEPTH:
                pending.extend((path, depth + 1) for path in reversed(below))
        return found

    def _look(self, folder: Path):
        """(is a repository, folders to enter)."""
        holds_git, below = False, []
        with search._open_dir(folder) as fd:
            if search._is_venv(fd):
                return False, []
            with os.scandir(fd) as entries:
                for entry in entries:
                    if entry.name == ".git":
                        mode = entry.stat(follow_symlinks=False).st_mode
                        holds_git = stat.S_ISDIR(mode) or stat.S_ISREG(mode)
                    elif entry.is_dir(follow_symlinks=False) and self._enters(folder / entry.name):
                        below.append(folder / entry.name)
        return holds_git, sorted(below)

    def _enters(self, path: Path) -> bool:
        return not (search._skipped_name(path.name) or path.name in search.SKIPPED_DIRS
                    or path in self.folders or path in self.blocked)
