"""The projects one caller may see, read within one shared time budget."""
from collections import Counter
import time

from modules.files import search
from modules.projects import git, notes, read, store
from modules.projects.find import Finder

NO_MATCH = "No project by that name in the folders you can see."


class Overview:
    def __init__(self, local: bool, character: str):
        self.character = character
        self.finder = Finder(local)
        paths = self.finder.repositories()
        counts = Counter(path.name for path in paths)
        # Two folders of one name are told apart by the folder above.
        self.names = {path: notes.clean(path.name if counts[path.name] == 1
                                        else f"{path.parent.name}/{path.name}", read.NAME_CHARS)
                      for path in paths}

    def nothing(self) -> str:
        """Why there is no project to show, or ""."""
        if not self.finder.roots:
            return search.NOTHING_SHARED
        return "" if self.names else "No git project in the shared folders."

    def named(self, name: str) -> list:
        """Paths with this shown name or full path, else with this folder name."""
        wanted = name.strip().casefold()
        exact = [path for path, shown in self.names.items()
                 if wanted in (shown.casefold(), str(path).casefold())]
        return exact or [path for path in self.names if path.name.casefold() == wanted]

    def read(self, paths=None) -> list:
        """Most recently worked on first."""
        marks = store.marks(self.character)
        deadline = time.monotonic() + git.TOTAL_SECONDS
        projects = []
        for path in self.names if paths is None else paths:
            project = read.read(path, deadline, self.finder.may_see, marks.get(str(path)))
            project.name = self.names[path]
            projects.append(project)
        return sorted(projects, key=lambda p: (-p.worked(), str(p.path)))
