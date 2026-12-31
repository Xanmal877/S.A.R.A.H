"""The `local_only` mark (#115): what a model made from data that stays on this computer.

A Scope says who is reading: a local model, a cloud one (also unknown), or, with
no scope, the operator and the runtime. A local model's scope turns `marked` on
once local-only data reached it, and what it writes from then on carries the mark."""
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar

FIELD = "local_only"


class Scope:
    def __init__(self, local: bool, marked: bool = False):
        self.local, self.marked = local, local and marked


_scope = ContextVar("local_only_scope", default=None)


class LocalContext(str):
    """Assembled context that holds something local-only."""
    local_only = True


class Kept(list):
    """Rows a reader may see; `kept` counts those held back from it."""
    def __init__(self, rows=(), kept: int = 0):
        super().__init__(rows)
        self.kept = kept


@contextmanager
def scope(local: bool, marked: bool = False):
    current = Scope(local, marked)
    token = _scope.set(current)
    try:
        yield current
    finally:
        _scope.reset(token)


def after(orchestrator):
    """For what the runtime writes down once that orchestrator's request is over."""
    return scope(True, True) if getattr(orchestrator, "read_local_only", False) is True else nullcontext()


def cloud() -> bool:
    current = _scope.get()
    return current is not None and not current.local


def operator() -> bool:
    return _scope.get() is None


def on() -> bool:
    current = _scope.get()
    return current is not None and current.marked


def turn_on() -> None:
    current = _scope.get()
    if current is not None and current.local:
        current.marked = True


def stamp(previous=None) -> bool:
    """Whether a record written now is marked. `previous`: the record it revises or comes from."""
    current = _scope.get()
    if current is None or not current.local:
        return False
    return current.marked or bool(previous and previous.get(FIELD))


def mark(record: dict, previous=None) -> dict:
    """For a record written whole; a partial change only ever adds the mark."""
    if stamp(previous):
        record[FIELD] = True
    else:
        record.pop(FIELD, None)
    return record


def hidden(record) -> bool:
    return cloud() and bool(record.get(FIELD))


def visible(rows, marked=lambda row: row.get(FIELD)) -> Kept:
    """The rows this reader may see. A local model that sees a marked one is marked."""
    rows = list(rows)
    if cloud():
        shown = [row for row in rows if not marked(row)]
        return Kept(shown, len(rows) - len(shown))
    if any(map(marked, rows)):
        turn_on()
    return Kept(rows)


def label(record) -> str:
    return " [local only]" if operator() and record.get(FIELD) else ""


def note(count: int, one: str, many: str) -> str:
    if not count:
        return ""
    what = f"{one} is" if count == 1 else f"{many} are"
    return f"{count} {what} kept on this computer and not shown to a cloud model"


def with_note(text: str, count: int, one: str, many: str) -> str:
    return "\n".join(filter(None, (text, note(count, one, many))))
