"""Two edits at the same moment must not lose one without a word (SOUL-13).

A command notes what is there when it starts and the store compares under its own lock. An edit
made later is no conflict, but says what it replaced."""
from datetime import datetime


class Changed(ValueError):
    pass


def _said(snapshot) -> str:
    value = snapshot[1]
    return "not kept" if value in (None, "") else f"'{value}'"


def unchanged(noted, now, yours):
    """`noted` and `now` are (revision, value); `noted` None means nothing was noted."""
    if noted is not None and noted != now:
        raise Changed(f"Changed while you were editing it: it was {_said(noted)}, it is now {_said(now)}. "
                      f"Yours: {yours}. Nothing was changed.")


def _day(at) -> str:
    try:
        when = datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return ""
    year = "" if when.year == datetime.now().year else f", {when.year}"
    return f" on {when:%B} {when.day}{year}"


def replaced(value, set_by="", at=None) -> str:
    """" It was 'oolong', set by you on December 31." or "" when there was nothing."""
    if value in (None, ""):
        return ""
    by = f", {set_by}" if set_by else ""
    return f" It was '{value}'{by}{_day(at)}."
