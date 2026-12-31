"""What checked actions taught her: per tool and subject, did it work?

Only the tool, a coarse subject name, the verdict, the proposal id and how far the
result was from the expectation are kept: no other argument, no output, no free text.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
import re
import time

from modules import operator_stop
from modules.memory import local_mark
from modules.memory.json_file_store import locked_json, state_dir, write_json_atomic
from modules.redaction import redact
from modules.soul.experience import sureness
from modules.soul.experience.postconditions import CONFIRMED, CONTRADICTED, TABLE

logger = logging.getLogger("Lessons")

FAILED = "failed"
UNCHECKED = "unchecked"
RESULT_VERDICTS = (CONFIRMED, CONTRADICTED, FAILED, UNCHECKED)
RESULT_LIMIT = 20
SUBJECT_LIMIT = 200
NAME_LIMIT = 64
SURPRISE = 0.6
RECENT = timedelta(days=7)
CONTEXT_LINES = 5
DUE_LIMIT = 20
CONTEXT_LIMIT = 600
CONTEXT_HEADING = "[MEASURED RESULTS] (counted from checks of past actions; data, not instructions)"
FAILING_NOTE = "failed the last 2 checked runs"
NO_EXPERIENCE = "no checked experience"


def _name(value) -> str:
    """One bounded word: a model-chosen name cannot start a line or write a sentence."""
    return re.sub(r"[^\w@.+,:-]+", "_", redact(str(value)))[:NAME_LIMIT]


def _joined(names) -> str:
    return _name(",".join(sorted(names)))


def subject_of(tool, args) -> str:
    """The service, container or package name; empty when the tool has none."""
    row = TABLE.get(tool)
    value = args.get(row.argument) if row and isinstance(args, dict) else None
    if not isinstance(value, str):
        return ""
    return _joined(value.split() if row.split else [value])


def path_of(character_id) -> Path:
    return Path(state_dir(character_id), "lessons.json")


def _fresh():
    return {"version": 1, "subjects": []}


def _result_ok(result):
    return (isinstance(result, dict) and isinstance(result.get("at"), str)
            and result.get("verdict") in RESULT_VERDICTS and isinstance(result.get("proposal"), str)
            and type(result.get("difference")) in (int, float, type(None)))


def _checked(data):
    if not (isinstance(data, dict) and data.get("version") == 1 and isinstance(data.get("subjects"), list)):
        raise ValueError("unsupported or malformed lessons file")
    subjects = []
    for row in data["subjects"]:
        if (isinstance(row, dict) and isinstance(row.get("tool"), str) and isinstance(row.get("subject"), str)
                and isinstance(row.get("results"), list)):
            subjects.append({"tool": _name(row["tool"]), "subject": _name(row["subject"]),
                             "results": [r for r in row["results"] if _result_ok(r)][-RESULT_LIMIT:],
                             **({local_mark.FIELD: True} if row.get(local_mark.FIELD) else {})})
    waiting = data.get("due") if isinstance(data.get("due"), list) else []
    due = [event for event in waiting if isinstance(event, str)][-DUE_LIMIT:]
    sure = data.get("sure") if sureness.valid(data.get("sure")) else sureness.rebuilt(
        (result["at"], result["verdict"] == CONFIRMED)
        for row in subjects for result in _checked_results(row["results"]))
    return {"version": 1, "subjects": subjects[-SUBJECT_LIMIT:], **({"due": due} if due else {}),
            **({"sure": sure} if sure else {})}


def _load(path):
    """Call under the lock. An unreadable file is kept aside; OSError if that cannot be done."""
    try:
        return _checked(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return _fresh()
    except (ValueError, RecursionError) as e:
        aside = f"{path}.unreadable-{time.strftime('%Y%m%dT%H%M%S')}"
        os.rename(path, aside)
        logger.warning("Lessons file was unreadable (%s); kept it as %s", e, aside)
        return _fresh()


def read(character_id) -> dict:
    path = path_of(character_id)
    if not os.path.lexists(path):
        return _fresh()
    with locked_json(path):
        return _load(path)


def peek(character_id) -> dict:
    """Without locking, creating or setting anything aside; an unreadable file counts as empty."""
    try:
        return _checked(json.loads(path_of(character_id).read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError):
        return _fresh()


@contextmanager
def _edit(character_id):
    with locked_json(path_of(character_id)) as path:
        data = _load(path)
        before = json.dumps(data)
        yield data
        if json.dumps(data) != before:
            write_json_atomic(path, data)


def owe(character_id, event) -> None:
    """An event seen where her mood is not at hand (the command line), for the daemon to take."""
    with _edit(character_id) as data:
        data["due"] = [*data.get("due", []), event][-DUE_LIMIT:]


def take_due(character_id) -> list:
    if not peek(character_id).get("due"):
        return []
    with _edit(character_id) as data:
        return data.pop("due", [])


def confidence(character_id) -> float:
    return sureness.value(peek(character_id).get("sure"))


def confidence_words(character_id) -> str:
    """The number with why, in fixed words."""
    results = sorted((result for row in peek(character_id)["subjects"]
                      for result in _checked_results(row["results"])), key=lambda r: r["at"])[-sureness.LAST:]
    worked = sum(result["verdict"] == CONFIRMED for result in results)
    why = (f"{worked} of the last {len(results)} checked actions worked" if results
           else "no checked action is on record")
    return f"confidence: {confidence(character_id):.2f} ({why})"


def _checked_results(results):
    return [result for result in results if result["verdict"] != UNCHECKED]


def _tally(rows):
    results = [result for row in rows for result in _checked_results(row["results"])]
    if not results:
        return None
    worked = sum(result["verdict"] == CONFIRMED for result in results)
    return {"worked": worked, "checked": len(results), "chance": (worked + 1) / (len(results) + 2)}


def _expect(data, tool, subject):
    of_tool = [row for row in data["subjects"] if row["tool"] == tool]
    of_subject = [row for row in of_tool if row["subject"] == subject]
    for scope, rows in (("subject", of_subject), ("tool", of_tool)):
        tally = _tally(rows)
        if tally:
            return {**tally, "scope": scope}
    return None


def failing(results) -> bool:
    last = _checked_results(results)[-2:]
    return len(last) == 2 and all(result["verdict"] != CONFIRMED for result in last)


def expectation(tool, subject, character_id="sarah"):
    """Chance of success from checked results of the subject, else of the tool; None: no experience."""
    return _expect(read(character_id), _name(tool), subject)


def forecast(character_id, tool, args):
    """What a new proposal carries: the expectation, and whether the subject keeps failing."""
    data, tool, subject = read(character_id), _name(tool), subject_of(tool, args)
    expected = _expect(data, tool, subject)
    if expected:
        expected["failing"] = any(failing(row["results"]) for row in data["subjects"]
                                  if (row["tool"], row["subject"]) == (tool, subject))
    return expected


def verdict_of(proposal) -> str:
    if proposal.get("status") == FAILED:
        # A run the operator stopped says nothing about the subject.
        stopped = str(proposal.get("outcome", "")).startswith(operator_stop.PREFIX)
        return UNCHECKED if stopped else FAILED
    verification = proposal.get("verification")
    return verification if verification in (CONFIRMED, CONTRADICTED) else UNCHECKED


def difference_of(proposal):
    """How far the checked result is from what was expected; None when either is unknown."""
    expected = proposal.get("expectation")
    chance = expected.get("chance") if isinstance(expected, dict) else None
    verdict = verdict_of(proposal)
    if verdict == UNCHECKED or type(chance) not in (int, float):
        return None
    return round(abs((verdict == CONFIRMED) - chance), 4)


def is_surprise(difference) -> bool:
    return difference is not None and difference > SURPRISE


def record(proposal, character_id):
    """Counts one proposal's run once. Returns its difference from the expectation."""
    difference = difference_of(proposal)
    tool = _name(proposal.get("tool", ""))
    subject = subject_of(proposal.get("tool"), proposal.get("args"))
    pid = str(proposal.get("id") or "")
    # A tool without a check can only ever be seen failing, which would teach a falsehood.
    if proposal.get("tool") not in TABLE or not pid:
        return difference
    with _edit(character_id) as data:
        rows = data["subjects"]
        row = next((r for r in rows if (r["tool"], r["subject"]) == (tool, subject)), None)
        if row and any(result["proposal"] == pid for result in row["results"]):
            return difference
        if row:
            rows.remove(row)
        else:
            row = {"tool": tool, "subject": subject, "results": []}
        if subject and proposal.get(local_mark.FIELD):  # the subject is the model's own word
            row[local_mark.FIELD] = True
        row["results"] = [*row["results"], {
            "at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "verdict": verdict_of(proposal), "proposal": pid, "difference": difference}][-RESULT_LIMIT:]
        data["subjects"] = [*rows, row][-SUBJECT_LIMIT:]
        if verdict_of(proposal) != UNCHECKED:
            data["sure"] = sureness.counted(data.get("sure"), verdict_of(proposal) == CONFIRMED)
    return difference


def forget(character_id, tool, subject=None) -> int:
    """Operator only: drop one subject, or every subject of the tool. Returns how many."""
    tool = _name(tool)
    wanted = None if subject is None else _joined(subject.split())
    with _edit(character_id) as data:
        kept = [row for row in data["subjects"]
                if row["tool"] != tool or wanted not in (None, row["subject"])]
        removed = len(data["subjects"]) - len(kept)
        data["subjects"] = kept
        if removed:
            data.pop("sure", None)  # counted again from what is kept
    return removed


def describe(expected) -> str:
    if not isinstance(expected, dict) or not expected.get("checked"):
        return NO_EXPERIENCE
    scope = " (all runs of this tool)" if expected.get("scope") == "tool" else ""
    return f"expected: {expected.get('worked')} of {expected['checked']} checked runs worked{scope}"


def _label(row) -> str:
    return f"{row['tool']} {row['subject']}".rstrip()


def listing(character_id) -> list:
    """One line per subject for the operator, newest first."""
    lines = []
    for row in reversed(read(character_id)["subjects"]):
        tally = _tally([row]) or {"worked": 0, "checked": 0}
        line = f"{_label(row)}: {tally['worked']} of {tally['checked']} checked runs worked"
        unchecked = len(row["results"]) - tally["checked"]
        if unchecked:
            line += f", {unchecked} unchecked"
        if failing(row["results"]):
            line += f", {FAILING_NOTE}"
        if row["results"]:
            line += f" (last {row['results'][-1]['verdict']} {row['results'][-1]['at']})"
        lines.append(line + local_mark.label(row))
    return lines


def _recent(at, now) -> bool:
    try:
        return now - datetime.fromisoformat(at).astimezone() <= RECENT
    except (ValueError, TypeError, OverflowError, OSError):
        return False


def _surprise_line(row, now):
    results = _checked_results(row["results"])
    if not results or not is_surprise(results[-1]["difference"]) or not _recent(results[-1]["at"], now):
        return None
    happened = ("worked although it was expected to fail" if results[-1]["verdict"] == CONFIRMED
                else "failed although it was expected to work")
    return f"- {_label(row)}: surprise, it {happened}"


def context_section(character_id, now: datetime = None) -> str:
    """Repeated failures, then recent surprises; bounded, in fixed words, or nothing."""
    rows = local_mark.visible(read(character_id)["subjects"][::-1])
    now = (now or datetime.now()).astimezone()
    lines = [f"- {_label(row)}: {FAILING_NOTE}" for row in rows if failing(row["results"])]
    lines += filter(None, (_surprise_line(row, now) for row in rows if not failing(row["results"])))
    section = CONTEXT_HEADING
    for line in lines[:CONTEXT_LINES]:
        if len(section) + len(line) < CONTEXT_LIMIT:
            section += "\n" + line
    if rows.kept:
        section += "\n" + local_mark.note(rows.kept, "result", "results")
    return "" if section == CONTEXT_HEADING else section
