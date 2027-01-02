"""A report on one subject from his shared files, by rule (#193): the sentences that answer it, each with
its file and line, newest first. No model reads or words any of it. Limits are "report" in decide.json."""
import os
import re
import time

from modules.files import hands, search, shared
from modules.memory import local_mark
from modules.mind import decide

LIMITS = decide.RULES["report"]
HEAD = "Report on "
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_SKIP = frozenset(LIMITS["skip_words"])


def _wanted(topic: str) -> list:
    """One pattern per word of the topic; "the" and its like count only when nothing else is there."""
    words = re.findall(r"\w+", topic.casefold())
    words = [word for word in words if word not in _SKIP] or words
    return [re.compile(rf"\b{re.escape(word)}") for word in words]


def _answers(text: str, wanted: list) -> list:
    """(line number, sentence) of each sentence that holds every word."""
    rows = []
    for number, line in enumerate(search._lines(search.redact(text)), 1):
        for sentence in _SENTENCE.split(line.strip()):
            folded = sentence.casefold()
            if wanted and all(pattern.search(folded) for pattern in wanted):
                rows.append((number, search.shown(sentence[:LIMITS["sentence_chars"]])))
    return rows


def _gather(wanted: list, scan) -> list:
    """(changed at, path, its answering sentences) of every file that has one. Her own reports are left out."""
    found = []
    for fd, path in scan.files():
        loaded = search._load(fd, path.name)
        if loaded is None or loaded[0].startswith(HEAD) or not (rows := _answers(loaded[0], wanted)):
            continue
        try:
            found.append((os.stat(path.name, dir_fd=fd, follow_symlinks=False).st_mtime, path, rows))
        except OSError:
            continue
    return found


def build(topic: str, local: bool = True) -> str:
    """The report, which also says what was searched and where it stopped."""
    scan = search._Scan(local)
    if not scan.roots:
        return search.NOTHING_SHARED
    found = _gather(_wanted(topic), scan)
    best = sorted(found, key=lambda row: -len(row[2]))[:LIMITS["files"]]
    rows = [f"{time.strftime('%Y-%m-%d', time.localtime(at))}  {search.shown(str(path))}:{number}: {sentence}"
            for at, path, answers in sorted(best, key=lambda row: (-row[0], str(row[1])))
            for number, sentence in answers[:LIMITS["per_file"]]]
    total = sum(len(row[2]) for row in found)
    shown = rows[:LIMITS["sentences"]]
    head = f"{HEAD}\"{search.shown(topic)}\": {len(shown)} sentences from your files, newest first."
    if not shown:
        head = f"{HEAD}\"{search.shown(topic)}\": nothing in your files says anything about it."
    notes = [f"Searched {scan.count} files in: " + ", ".join(search.shown(str(root)) for root in scan.roots)]
    if total > len(shown):
        notes.append(f"(stopped at {len(shown)} of {total} sentences; the rest is in the files)")
    if scan.cut:
        notes.append(f"(cut: {scan.cut}; there may be more)")
    return "\n".join([head, *shown, *notes])


def _slug(topic: str) -> str:
    words = [word for word in re.findall(r"\w+", topic.casefold()) if word not in _SKIP]
    return "-".join(words[:4])[:60] or "notes"


def filed(topic: str, into: str, local: bool = True) -> tuple:
    """(what hands said, the report) written as a new file in a folder open for writing. A folder a cloud
    model may see gets only what such a model may read."""
    try:
        folder = hands.folder_for(into)
        cloud = shared.load()[shared.containing(folder, shared.load())]
    except (hands.Refused, OSError, ValueError, KeyError) as exc:
        return {"ok": False, "error": str(exc) or hands.NO_FOLDER}, build(topic, local)
    text = build(topic, local and not cloud)
    name = f"report-{_slug(topic)}.md"
    with local_mark.scope(True, not cloud):  # her own code writes it: no cloud model words a line of it
        done = hands.write(str(folder), name, text + "\n")
        if not done["ok"] and done.get("free"):
            done = hands.write(str(folder), done["free"], text + "\n")
    return done, text
