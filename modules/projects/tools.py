"""The model's two read-only tools. Who is reasoning decides which projects exist
for a call; only a conversation with the operator moves the last-look mark."""
from modules.files.tools import local_caller
from modules.inbox.store import OPERATOR
from modules.projects import store, view
from modules.projects.overview import NO_MATCH, Overview
from modules.soul.identity_state.identity_state import active_character_id, active_person_id

LIST_LIMIT = 30


def _looked(overview, projects) -> None:
    # An unattended round has no person, so it never moves the mark.
    if active_person_id.get() == OPERATOR:
        store.move(overview.character, projects)


def _overview() -> Overview:
    return Overview(local_caller.get(), active_character_id.get())


def list_projects():
    overview = _overview()
    if nothing := overview.nothing():
        return nothing
    projects = overview.read()
    shown = projects[:LIST_LIMIT]
    lines = [view.line(project) for project in shown]
    if len(projects) > len(shown):
        lines.append(f"({len(projects) - len(shown)} more projects)")
    if overview.finder.cut:
        lines.append(f"(cut: {overview.finder.cut}; there may be more)")
    if not overview.finder.local:
        lines.append("(only folders marked cloud are shown)")
    _looked(overview, shown)
    return "\n".join([*lines, view.NOT_FETCHED])


def project_status(name: str):
    overview = _overview()
    if nothing := overview.nothing():
        return nothing
    paths = overview.named(name)
    if len(paths) > 1:
        return "Several projects have that name: " + ", ".join(overview.names[p] for p in paths)
    if not paths:
        return NO_MATCH
    project = overview.read(paths)[0]
    _looked(overview, [project])
    return f"{view.details(project)}\n{view.NOT_FETCHED}"
