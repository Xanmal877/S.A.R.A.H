"""Her ears (#191): his words become entries of closed lists. Nothing here decides anything.

Rules come first. Only what they do not explain goes to `translate`, and everything it answers is checked
here: a value that is on no list and not in his message is dropped."""
import inspect
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from modules import files, web
from modules.audio import commands
from modules.soul import hearing, pain
from modules.soul.goals import asked
from modules.tools import on_request, orders, tool_groups

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_KINDS = frozenset(RULES["kinds"]) | frozenset(hearing.RULES["kinds"])
_RULES = [(kind, re.compile(RULES["lead"] + f"(?:{pattern})" + RULES["tail"], re.IGNORECASE))
          for kind, pattern in RULES["rules"]]
_DEEDS = [(tool, re.compile(RULES["lead"] + f"(?:{pattern})" + RULES["tail"], re.IGNORECASE))
          for tool, pattern in RULES["deeds"]]
_ORDERED = {tool: re.compile(RULES["lead"] + pattern, re.IGNORECASE)
            for tools, pattern in RULES["ordered"] for tool in tools.split()}
_WORLD = re.compile(RULES["world"], re.IGNORECASE)
_RELATION = re.compile(r"(?:where (?:is|are)|(?:can|could|would|will) you wear|"
                       r"(?:can|could|would|will|does) [\w -]+ fit) [\w -]+\?", re.IGNORECASE)
_INSISTING = re.compile(r"^\W*i (?:said|told you to)\b\W*", re.IGNORECASE)


@dataclass(frozen=True)
class Heard:
    kind: str
    deed: str = ""
    args: dict = field(default_factory=dict)
    about: str = ""
    tone: str = "neutral"
    manner: str = "plain"
    sure: str = "sure"


@dataclass(frozen=True)
class Lists:
    """What a message may point at: {tool: sentence that asks for it}, {tool: argument names}, known names.
    `own` is what only the rules see, never a translator: "folder" and "project" names, "worker" as
    {name: its job} with "" for the one live job, "live" jobs, and "change", {"moved", "binned" or "" for any: the last
    such file change not yet undone}."""
    deeds: dict = field(default_factory=dict)
    args: dict = field(default_factory=dict)
    names: tuple = ()
    own: dict = field(default_factory=dict)


def lists(text: str, permitted, asks: dict, schemas: dict, names=(), own=None) -> Lists:
    """The tools she may use for this person, those his words touch first; a translator sees max_deeds."""
    touched = tool_groups.matched_groups(text) - {tool_groups.CORE}
    ranked = sorted((name for name in permitted if name in asks),
                    key=lambda name: tool_groups.group_of(name) not in touched)
    return Lists({name: asks[name] for name in ranked}, {name: tuple(schemas.get(name, ())) for name in ranked},
                 tuple(names), dict(own or {}))


def _sentences(text: str) -> list:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part.strip()]


def _named(kind: str, known: Lists) -> str:
    """The names of one list as a pattern; an empty list matches nothing."""
    names = [re.escape(name) for name in sorted(filter(None, known.own.get(kind, ())), key=len, reverse=True)]
    names += [r"job-[0-9a-f]{6}"] if kind == "worker" else []
    return "|".join(names) or "(?!)"


def _compiled(pattern: str, known: Lists):
    pattern = pattern.replace("{file}", RULES["file_clause"])
    for kind in ("folder", "project", "worker"):
        pattern = pattern.replace("{%s}" % kind, _named(kind, known))
    return re.compile(RULES["lead"] + f"(?:{pattern})" + RULES["tail"], re.IGNORECASE)


def _job_of(tool: str, name: str, known: Lists) -> tuple:
    """The job he means; without one there is only the status to tell."""
    jobs = {key.casefold(): job for key, job in known.own.get("worker", {}).items()}
    job = name if name.startswith("job-") else jobs.get(name.casefold(), "")
    if tool == "stop_worker" and job not in known.own.get("live", ()):
        job = ""  # nothing of it runs, so there is nothing she could stop
    return (tool, {"job": job}) if job else ("worker_status", {})


def _own_args(tool: str, found: dict, known: Lists) -> tuple:
    if tool in ("worker_report", "stop_worker"):
        return _job_of(tool, found.get("worker", ""), known)
    if tool == "report":
        into = found.get("into")
        into = None if into is None else re.sub(r"^(?:a (?:new )?file(?: in )?)?(?:my |the )?| folder$", "", into)
        return "search_files", {"text": found["topic"].strip(" \"'"), "report": "yes",
                                **({} if into is None else {"into": into})}
    if tool == "undo_file_change":
        number = found.get("number") or known.own.get("change", {}).get(RULES["undo_of"].get(found.get("of", ""), ""))
        return tool, {"number": int(number)} if number else {}
    if "ext" in found:
        return tool, {"name": f"*.{found['ext']}"}
    if "folder" in found or "every" in found:
        return tool, {"name": "*", "folder": found.get("folder", "*")}
    return tool, found


def _own(sentence: str, known: Lists):
    """His files, projects and workers (#193)."""
    for tool, pattern in RULES["own"]:
        if ("search_files" if tool == "report" else tool) not in known.deeds:
            continue
        if found := _compiled(pattern, known).match(sentence):
            groups = {key.rstrip("0123456789"): value for key, value in found.groupdict().items() if value}
            tool, args = _own_args(tool, groups, known)
            return Heard("request", tool, args, str(next(iter(args.values()), ""))) if tool in known.deeds else None
    return None


def _matched(sentence: str, known: Lists):
    if found := _own(sentence, known):
        return found
    for tool, pattern in _DEEDS:
        if (found := pattern.match(sentence)) and tool in known.deeds:
            args = {RULES["words_of"].get(k, k): v for k, v in found.groupdict().items() if v}
            if tool == "check_machine":
                word = args.get("what") or args.get("clock", "")
                args = {"what": RULES["words_of"].get(word.lower(), word.lower())}
            if tool == "remember_said":
                args = {"topic": "", "words": args["words"]}
            if tool == "retract_semantic_fact":
                args["reason"] = "he told you to"
            about = next(iter(args.values()), "")
            return Heard("request", tool, args, about)
    for kind, pattern in _RULES:
        if found := pattern.match(sentence):
            about = next((value for value in found.groupdict().values() if value), "")
            return Heard(kind, about=about.strip(" ?.!"))
    if _RELATION.fullmatch(sentence):
        return Heard('question about the world', about=sentence.rstrip('?'))
    return None


_DID = re.compile(r"^(?:so|and|hey|well|sarah)?\W*did you (?:already |even |really )?([^?\n]+)\?*$", re.IGNORECASE)


def _job(what: str, _text: str) -> dict:
    worker, _, task = what.partition("\n")
    return {"worker": worker, **({"task": task} if task else {})}


def _new_file(_what: str, text: str) -> dict:
    """Folder, name and content in his words; "that" leaves the text open, her mind knows what was said."""
    wanted = files.asked_to_write(text)
    if wanted is None:
        return {}
    title, listed, rows = re.split(r"\b(with|containing)\b", wanted["what"], maxsplit=1) \
        if re.search(r"\b(?:with|containing)\b", wanted["what"]) else (wanted["what"], "", "")
    content = "\n".join(row for row in re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", rows.strip()) if row) or title.strip()
    name = wanted["name"] or " ".join(re.sub(r"^(?:a|an|the|my)\s+", "", title.strip()).split()[:4]) + ".txt"
    pointed = title.strip().casefold() in RULES["said_before"]
    name = "note.txt" if pointed and not wanted["name"] else name
    return {"folder_or_path": wanted["folder"], "name": name,
            **({} if pointed and not listed else {"text": content + "\n"})}


_ARGS = {"start_worker": _job, "write_new_file": _new_file}


def _asked_for(text: str, known: Lists) -> list:
    """What the existing rules of his own words find: runs without a second yes, and his goals."""
    found = []
    for tool, what in on_request.asked_for(text):
        if tool in known.deeds:
            args = _ARGS[tool](what, text) if tool in _ARGS else {"text": what} if what else {}
            about = args.get("task") or args.get("worker") or args.get("name") or what
            found.append(Heard("request", tool, args, about))
    if "look_up" in known.deeds and (query := web.query_from(text)):
        found.append(Heard("question about the world", "look_up", {"query": query}, query))
    found += [Heard("request", "create_goal", {"title": what}, what) for what in asked.asked_for(text)]
    return found


def did_she(text: str) -> str:
    """"Did you restart nginx?": the deed he asks after, which only her own records answer."""
    asked_after = _DID.match(text.strip())
    return asked_after[1] if asked_after and orders.to_change(asked_after[1]) else ""


def by_rule(text: str, known: Lists) -> tuple:
    """(what the rules heard, whether they explain the whole message)."""
    plain = commands.plain(text)
    if plain in commands.YES or plain in commands.NO:
        return [Heard("yes" if plain in commands.YES else "no")], True
    if pain.said(text):
        return [Heard("pain", tone="sad")], True
    owned = [_own(sentence, known) for sentence in _sentences(text)]
    if owned and all(owned):
        return owned[:RULES["max_said"]], True
    if found := _asked_for(text, known):
        return found, True
    if did_she(text):
        return [Heard("question about her", about=text.rstrip("?! "))], True
    heard, explained = [], True
    remark = hearing.remark(text)
    for sentence in _sentences(text):
        if entry := _matched(sentence, known):
            heard.append(entry)
        elif remark:
            heard.append(Heard(remark, manner="harsh" if remark == "a harsh word" else "plain"))
        else:
            explained = False
            if orders.given(sentence):
                heard.append(Heard("request", about=sentence.rstrip(".!")))
            elif _WORLD.match(sentence):
                heard.append(Heard("question about the world", about=sentence.rstrip("?")))
    unique = [entry for i, entry in enumerate(heard) if entry not in heard[:i]]
    return unique[:RULES["max_said"]], explained and bool(unique)


def _offered(known: Lists, text: str) -> dict:
    """What a translator may pick. Nothing that writes down what she keeps, unless he plainly ordered it."""
    sentences = _sentences(text)

    def open_to_it(name):
        if name in RULES["never_picked"]:
            return False
        return name not in _ORDERED or any(_ORDERED[name].match(sentence) for sentence in sentences)

    return {name: known.deeds[name] for name in [n for n in known.deeds if open_to_it(n)][:RULES["max_deeds"]]}


def prompt(text: str, known: Lists) -> str:
    return RULES["prompt"] % {
        "max": RULES["max_said"], "kinds": ", ".join(sorted(_KINDS)), "tones": ", ".join(RULES["tones"]),
        "manners": ", ".join(RULES["manners"]), "sure": ", ".join(RULES["sure"]),
        "names": ", ".join(known.names) or "none", "message": json.dumps(text[:RULES["max_chars"]]),
        "deeds": "\n".join(f"{name} = {sentence}" for name, sentence in _offered(known, text).items())}


def _stands(value: str, text: str, names) -> bool:
    if value in names:
        return True
    return bool(re.search(rf"(?<!\w){re.escape(value.casefold())}(?!\w)", text.casefold()))


def _one_of(value, allowed, default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _entry(row, text: str, known: Lists):
    if not isinstance(row, dict) or (kind := _one_of(row.get("kind"), _KINDS, "")) == "":
        return None
    deed = _one_of(row.get("deed"), _offered(known, text), "")
    given = row.get("args") if isinstance(row.get("args"), dict) else {}
    args = {key: value for key, value in given.items()
            if deed and key in known.args.get(deed, ()) and key != "proposal_id"
            and isinstance(value, str) and value.strip() and _stands(value, text, known.names)}
    about = row.get("about")
    about = about if isinstance(about, str) and about.strip() and _stands(about, text, known.names) else ""
    return Heard(kind, deed, args, about, _one_of(row.get("tone"), RULES["tones"], "neutral"),
                 _one_of(row.get("manner"), RULES["manners"], "plain"),
                 _one_of(row.get("sure"), RULES["sure"], "guess"))


def checked(reply, text: str, known: Lists) -> list:
    """The entries of a translator's answer that hold; garbage and prose give nothing."""
    if not isinstance(reply, str):
        return []
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", reply.strip())
    try:
        said = json.loads(body)["said"]
    except (ValueError, LookupError, TypeError, RecursionError):
        return []
    if not isinstance(said, list):
        return []
    return [entry for row in said[:RULES["max_said"]] if (entry := _entry(row, text, known))]


async def hear(text: str, known: Lists, translate=None, *, ruled=None) -> list:
    text = str(text).strip()
    heard, explained = ruled if ruled is not None else by_rule(text, known)
    if not explained and translate is not None:
        reply = translate(prompt(text, known))
        if inspect.isawaitable(reply):
            reply = await reply
        found = checked(reply, text, known)
        stated = [entry for entry in heard if entry.deed or entry.kind != "question about the world"]
        if len(_sentences(text)) == 1 and any(entry.kind == "question about the world" for entry in heard):
            found = [entry for entry in found if entry.kind != "request"]  # a question is no order
        if found:
            heard = (stated + [entry for entry in found if entry not in stated])[:RULES["max_said"]]
    if not asked._whole_message_is_his(_INSISTING.sub("", text)):  # pasted or quoted words ask for nothing
        heard = [Heard(entry.kind if entry.kind != "request" else "other", about=entry.about) for entry in heard]
    return heard or [Heard("other")]
