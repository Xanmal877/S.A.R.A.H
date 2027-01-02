"""Counts model requests per local day in the state root (#101). Numbers only, never text."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
import fcntl
import json
import logging
import math
import os
import threading
import time

from modules import audit_log
from modules.memory.json_file_store import private_dirs, state_root, write_json_atomic

logger = logging.getLogger("Usage")

FILE = "usage.json"
KEEP_DAYS = 60
FIELDS = ("requests", "input_tokens", "output_tokens", "estimated_input_tokens", "seconds")
LOCK_WAIT_S = 1.0
MAX_COUNT = 10 ** 12
CHAT_WAIT_S = 60.0
LIMITS_FILE = "usage_limits.json"
SEARCH_ROUTE = "ollama-cloud:cloud|web_search"
SEARCHES = ("web", "web alone")  # web searches are not model requests: no model limit counts them
LIMIT_NAMES = ("autonomous_requests", "autonomous_tokens", "all_requests")
PAUSE_STEPS_S = (15 * 60, 30 * 60, 60 * 60)
LONGEST_PAUSE_S = 6 * 3600

ALL_LIMIT = ("Error: the daily request limit set by the operator is reached (`sarah_ctl.py usage` "
             "shows it). It starts again tomorrow.")
AUTONOMOUS_LIMIT = "Error: the daily limit for autonomous model use is reached; it starts again tomorrow."
PAUSED = "Error: autonomous model use is paused after a usage-limit answer."
NOT_COUNTABLE = "Error: model use cannot be counted, so a set limit cannot be kept."
REFUSALS = (ALL_LIMIT, AUTONOMOUS_LIMIT, PAUSED, NOT_COUNTABLE)

_purpose = ContextVar("usage_purpose", default=None)
_call = ContextVar("usage_call", default=None)
_default_purpose = "other"
_chats = 0
_chats_lock = threading.Lock()


def set_default_purpose(name: str) -> None:
    """For a process that only ever does one thing, like the Discord bot."""
    global _default_purpose
    _default_purpose = name


def current_purpose() -> str:
    return _purpose.get() or _default_purpose


def _count_chat(step: int) -> None:
    global _chats
    with _chats_lock:
        _chats += step


@contextmanager
def purpose(name: str):
    """A chat holds this for its whole request, so autonomous work waits behind it."""
    token = _purpose.set(name)
    _count_chat(name == "chat")
    try:
        yield
    finally:
        _count_chat(-(name == "chat"))
        _purpose.reset(token)


async def yield_to_chat() -> bool:
    """Autonomous requests let a waiting chat go first, for at most CHAT_WAIT_S; True if one did."""
    if current_purpose() != "autonomous" or not _chats:
        return False
    deadline = time.monotonic() + CHAT_WAIT_S
    while _chats and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
    return True


class Call:
    def __init__(self, client, prompt: str, name: str = None):
        self.route = f"{client.api_type}:{client.route}"
        self.model = client.model.strip().replace("|", "/")
        self.purpose = name or current_purpose()
        self.estimate = len(prompt) // 4
        self.input_tokens = self.output_tokens = 0
        self.retry_after, self.trial = 0.0, False

    @property
    def key(self) -> str:
        return f"{self.route}|{self.model}|{self.purpose}"


def _number(value) -> bool:
    return type(value) in (int, float) and 0 <= value < MAX_COUNT


def note_tokens(counts, input_field: str, output_field: str) -> None:
    """What the server says the running request cost; anything strange counts as nothing."""
    call = _call.get()
    if call is None or not isinstance(counts, dict):
        return
    for attribute, field in (("input_tokens", input_field), ("output_tokens", output_field)):
        value = counts.get(field)
        if type(value) is int and _number(value):
            setattr(call, attribute, value)


def note_retry_after(value) -> None:
    """A server's Retry-After header: seconds or an HTTP date."""
    call = _call.get()
    if call is None or not isinstance(value, str):
        return
    try:
        seconds = (float(value) if value.strip().isdigit()
                   else parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return
    if seconds > 0:
        call.retry_after = min(seconds, LONGEST_PAUSE_S)


def limits() -> dict | None:
    """The operator's limits; {} when none are set, None when the file is broken."""
    try:
        saved = _load(state_root() / LIMITS_FILE)
    except OSError:
        return None
    if saved is None or any(not (type(value) is int and _number(value))
                            for name, value in saved.items() if name in LIMIT_NAMES):
        return None
    return {name: saved[name] for name in LIMIT_NAMES if name in saved}


def set_limits(changes: dict) -> None:
    write_json_atomic(state_root() / LIMITS_FILE, {**(limits() or {}), **changes})
    audit_log.note("setting.changed", "usage limits", actor="operator")


def clear_limits() -> None:
    (state_root() / LIMITS_FILE).unlink(missing_ok=True)
    audit_log.note("setting.changed", "usage limits", "cleared", "operator")


def _spent(rows: dict, purpose_name: str = None) -> tuple[int, int]:
    """(requests, tokens) of a day's rows, for one purpose or for all."""
    wanted = [row for key, row in rows.items()
              if key.rsplit("|", 1)[-1] == purpose_name
              or purpose_name is None and key.rsplit("|", 1)[-1] not in SEARCHES]
    return (sum(row["requests"] for row in wanted),
            sum(row["input_tokens"] + row["output_tokens"] for row in wanted))


def _over_limit(data: dict, purpose_name: str) -> str | None:
    allowed = limits()
    if allowed is None:
        return NOT_COUNTABLE if purpose_name == "autonomous" else None
    rows = data["days"].get(date.today().isoformat(), {})
    if "all_requests" in allowed and _spent(rows)[0] >= allowed["all_requests"]:
        return ALL_LIMIT
    if purpose_name != "autonomous":
        return None
    requests, tokens = _spent(rows, "autonomous")
    if (requests >= allowed.get("autonomous_requests", math.inf)
            or tokens >= allowed.get("autonomous_tokens", math.inf)):
        return AUTONOMOUS_LIMIT
    return None


def _step(strikes: int) -> int:
    return PAUSE_STEPS_S[min(max(strikes, 1), len(PAUSE_STEPS_S)) - 1]


def paused_until(data: dict, route: str) -> float:
    """When autonomous requests may try this route again; 0 when they may now."""
    pause = data["pauses"].get(route)
    now = time.time()
    until = min(pause["until"], now + LONGEST_PAUSE_S) if pause else 0
    return until if until > now else 0


def _refusal(data: dict, call: Call) -> str | None:
    if refused := _over_limit(data, call.purpose):
        return refused
    if call.purpose != "autonomous" or call.route not in data["pauses"]:
        return None
    if paused_until(data, call.route):
        return PAUSED
    # The one try after a pause: claimed here, so a second request waits for its answer.
    pause = data["pauses"][call.route]
    pause["until"], call.trial = time.time() + _step(pause["strikes"]), True
    return None


def _note_outcome(data: dict, call: Call, kind: str | None) -> None:
    if kind is None:
        data["pauses"].pop(call.route, None)
    if kind != "limit":
        return
    pause = data["pauses"].get(call.route, {"strikes": 0, "until": 0})
    if call.trial or not paused_until(data, call.route):
        pause["strikes"] += 1
        pause["until"] = time.time() + max(_step(pause["strikes"]), call.retry_after)
    else:
        pause["until"] = max(pause["until"], time.time() + call.retry_after)
    if call.retry_after:
        pause["said"] = time.time() + call.retry_after  # the provider's own word on when
    data["pauses"][call.route] = pause


def held(client) -> str | None:
    """Why an autonomous round on this client would be refused now; reads only."""
    api_type = getattr(client, "api_type", None)
    if not isinstance(api_type, str):
        return None
    data = read()
    if refused := _over_limit(data, "autonomous"):
        return refused
    return PAUSED if paused_until(data, f"{api_type}:{client.route}") else None


def _clean_entry(entry) -> dict:
    entry = entry if isinstance(entry, dict) else {}
    clean = {field: entry[field] if _number(entry.get(field)) else 0 for field in FIELDS}
    failures = entry.get("failures")
    clean["failures"] = {kind: count for kind, count in failures.items()
                         if _number(count)} if isinstance(failures, dict) else {}
    return clean


def _clean(data) -> dict:
    days = data.get("days") if isinstance(data, dict) else None
    days = days if isinstance(days, dict) else {}
    pauses = data.get("pauses") if isinstance(data, dict) else None
    pauses = pauses if isinstance(pauses, dict) else {}
    return {"days": {day: {key: _clean_entry(entry) for key, entry in rows.items()}
                     for day, rows in days.items() if isinstance(rows, dict)},
            "pauses": {route: {key: pause[key] for key in ("strikes", "until", "said") if _number(pause.get(key))}
                       for route, pause in pauses.items() if isinstance(pause, dict)
                       and type(pause.get("strikes")) is int and _number(pause.get("until"))}}


def _load(path):
    """The saved object, {} when there is none, None when the file is broken."""
    try:
        with open(path, encoding="utf-8") as stream:
            data = json.load(stream)
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def read() -> dict:
    try:
        return _clean(_load(state_root() / FILE))
    except OSError:
        return _clean({})


@contextmanager
def _locked(path):
    """Like locked_json, but gives up: a stuck writer must not hold back a reply."""
    private_dirs(path.parent)
    fd = os.open(f"{path}.lock", os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.01)
        yield
    finally:
        os.close(fd)


@contextmanager
def _edit():
    path = state_root() / FILE
    with _locked(path):
        data = _load(path)
        if data is None:
            os.replace(path, f"{path}.unreadable-{time.time_ns()}")
            logger.warning("The usage file was unreadable; it was set aside")
        data = _clean(data)
        yield data
        write_json_atomic(path, data, compact=True)


def _entry(data: dict, call: Call) -> dict:
    today = date.today()
    oldest = (today - timedelta(days=KEEP_DAYS - 1)).isoformat()
    for day in [day for day in data["days"] if day < oldest]:
        del data["days"][day]
    return data["days"].setdefault(today.isoformat(), {}).setdefault(call.key, _clean_entry({}))


def _begin(call: Call) -> str | None:
    """Count the request before it is sent, or say why it must not be."""
    try:
        with _edit() as data:
            if refused := _refusal(data, call):
                return refused
            entry = _entry(data, call)
            entry["requests"] += 1
            entry["estimated_input_tokens"] += call.estimate
    except OSError as e:
        logger.warning("Could not count a model request: %s", type(e).__name__)
        allowed = limits()
        kept = allowed is None or "all_requests" in allowed or (call.purpose == "autonomous" and allowed)
        return NOT_COUNTABLE if kept else None
    return None


def _finish(call: Call, kind: str | None, seconds: float) -> None:
    try:
        with _edit() as data:
            entry = _entry(data, call)
            entry["input_tokens"] += call.input_tokens
            entry["output_tokens"] += call.output_tokens
            entry["seconds"] = round(entry["seconds"] + seconds, 2)
            if kind:
                entry["failures"][kind] = entry["failures"].get(kind, 0) + 1
            _note_outcome(data, call, kind)
    except OSError as e:
        logger.warning("Could not record a model request: %s", type(e).__name__)


def _search_row(data: dict, purpose_name: str) -> dict:
    today = data["days"].setdefault(date.today().isoformat(), {})
    return today.setdefault(f"{SEARCH_ROUTE}|{purpose_name}", _clean_entry({}))


def searches_today(purpose_name: str) -> int:
    return _spent(read()["days"].get(date.today().isoformat(), {}), purpose_name)[0]


def claim_search(purpose_name: str, most: int = None) -> bool:
    """Count one web search before it is sent. With `most`, False past it or when it cannot be counted."""
    try:
        with _edit() as data:
            row = _search_row(data, purpose_name)
            if most is not None and row["requests"] >= most:
                return False
            row["requests"] += 1
    except OSError as e:
        logger.warning("Could not count a web search: %s", type(e).__name__)
        return most is None
    return True


def note_search_failure(purpose_name: str, kind: str) -> None:
    try:
        with _edit() as data:
            failures = _search_row(data, purpose_name)["failures"]
            failures[kind] = failures.get(kind, 0) + 1
    except OSError as e:
        logger.warning("Could not record a web search: %s", type(e).__name__)


def metered(call: Call, send, kind_of) -> str:
    """Run one request and count it; `kind_of` names the failure a reply stands for."""
    if refused := _begin(call):
        return refused
    token, started, kind = _call.set(call), time.monotonic(), "other"
    try:
        reply = send()
        kind = kind_of(reply)
        return reply
    finally:
        _call.reset(token)
        _finish(call, kind, time.monotonic() - started)


_COLUMNS = "{:<10}  {:<10}  {:>8}  {:>9}  {:>9}  {:>9}  {:>8}  {}"
_HEADINGS = ("day", "purpose", "requests", "input", "estimate", "output", "seconds", "failures")


def _table(days: dict, count: int) -> list[str]:
    oldest = (date.today() - timedelta(days=max(1, min(count, KEEP_DAYS)) - 1)).isoformat()
    lines = []
    for day in sorted((day for day in days if day >= oldest), reverse=True):
        by_purpose = {}
        for key, row in days[day].items():
            by_purpose.setdefault(key.rsplit("|", 1)[-1], []).append(row)
        for name, rows in sorted(by_purpose.items()):
            total = {field: sum(row[field] for row in rows) for field in FIELDS}
            failures = {}
            for row in rows:
                for kind, number in row["failures"].items():
                    failures[kind] = failures.get(kind, 0) + number
            lines.append(_COLUMNS.format(
                day, name, total["requests"], total["input_tokens"], total["estimated_input_tokens"],
                total["output_tokens"], round(total["seconds"]),
                ", ".join(f"{kind} {number}" for kind, number in sorted(failures.items())) or "-"))
    return [_COLUMNS.format(*_HEADINGS), *lines] if lines else ["no model requests recorded"]


def limit_line() -> str:
    allowed = limits()
    if allowed is None:
        return (f"limits: {LIMITS_FILE} is unreadable, so autonomous use is stopped "
                "(set them again or use --clear)")
    if not allowed:
        return "limits: none"
    return "limits per day: " + ", ".join(f"{name.replace('_', ' ')} {value}" for name, value in allowed.items())


def _shares(rows: dict, label) -> str:
    """"name N requests, M tokens" for each group of today's model requests."""
    found = {}
    for key, row in rows.items():
        if key.rsplit("|", 1)[-1] not in SEARCHES:
            found.setdefault(label(key), []).append(row)
    return "; ".join(
        f"{name} {sum(row['requests'] for row in group)} requests, "
        f"{sum(row['input_tokens'] + row['output_tokens'] for row in group)} tokens"
        for name, group in sorted(found.items()))


def _next_limit(rows: dict) -> str:
    """The daily limit that will be reached first, by the share of it that is left."""
    allowed = limits()
    if not allowed:
        return "next limit: none of yours is set"
    chats, own = _spent(rows), _spent(rows, "autonomous")
    used = {"all_requests": chats[0], "autonomous_requests": own[0], "autonomous_tokens": own[1]}
    name = min(allowed, key=lambda name: max(allowed[name] - used[name], 0) / max(allowed[name], 1))
    return (f"next limit: {name.replace('_', ' ')}, {max(allowed[name] - used[name], 0)} of {allowed[name]} left; "
            "it starts again at midnight")


def _today_lines(data: dict) -> list[str]:
    rows = data["days"].get(date.today().isoformat(), {})
    lines = [f"today by {name}: {_shares(rows, label) or 'no model requests'}" for name, label in (
        ("purpose", lambda key: key.rsplit("|", 1)[-1]),
        ("provider", lambda key: key.split("|", 1)[0].replace(":", " ")))]
    lines.append(_next_limit(rows))
    for route, pause in sorted(data["pauses"].items()):
        if pause.get("said", 0) > time.time():
            lines.append(f"provider: {route.replace(':', ' ')} says to try again after "
                         f"{datetime.fromtimestamp(pause['said']):%Y-%m-%d %H:%M}")
        else:
            lines.append(f"provider: {route.replace(':', ' ')} refused for its usage limit and gave no reset time "
                         "still to come")
    return lines


def report(days: int = 7) -> list[str]:
    data = read()
    lines = _table(data["days"], days)
    lines.append("estimate: prompt characters / 4; input and output are what the server reported")
    lines += [*_today_lines(data), limit_line()]
    if refused := _over_limit(data, "autonomous"):
        lines.append(f"now: {refused.removeprefix('Error: ')}")
    for route, pause in sorted(data["pauses"].items()):
        if until := paused_until(data, route):
            lines.append(f"pause: autonomous requests on {route} until "
                         f"{datetime.fromtimestamp(until):%Y-%m-%d %H:%M} (usage limit, {pause['strikes']} in a row)")
    return lines
