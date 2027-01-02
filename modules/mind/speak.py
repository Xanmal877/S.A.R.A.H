"""Her voice and the check of it (#191). The voice words her settled answer; a line that claims what her
mind does not hold is asked for once more, then replaced by her own plain line from lines.json."""
import hashlib
import inspect
import json
import re
from pathlib import Path

from modules.context import bounded_text
from modules.memory import recall
from modules.mind import decide, ears, first
from modules.soul.action_proposals import claims

RULES = json.loads(Path(__file__).with_name("lines.json").read_text(encoding="utf-8"))
_RE = {name: re.compile(RULES[name], re.IGNORECASE) for name in ("agreeing", "refusing", "claim",
       "done", "waits", "denied", "did_it", "insults")}
_EXACT = re.compile(r"\d[\w.:/-]*\w|\d|(?<![\w/])/[\w./-]+|\b\w+@[\w.-]+")
_SHEET = json.loads(Path(__file__).with_name("sheet.json").read_text(encoding="utf-8"))
_ROWS = tuple(row.strip().casefold() for part in ("kinds", "states", "takes") for rows in _SHEET[part].values()
              for row in re.split(r"(?<=[.])\s+", rows) if len(row) > 9 and row.startswith(("He ", "It ", "You ")))
_PREFERS = re.compile(r"^You prefer (.+?):")
_WIPED = re.compile(r"\b(?:everything|all (?:of )?(?:it|your \w+))(?:['’]s| is| are| has been)? (?:now )?"
                    r"(?:deleted|gone|wiped|removed|erased)\b", re.IGNORECASE)
_HER_DAY = re.compile(decide.RULES["her_day"], re.IGNORECASE)
_DONE_BEFORE = re.compile("^" + re.escape(decide.RULES["became"]["executed"]) + r"|: done\.")
DAY = "your own day at home"
MEMORY = ("a fact you keep", "what you remember")
_NEWS = re.compile(r'^You found out for his goal ".*": (.+)\.$|^The (.+?) job you started has ended: (.+)\.$')
QUIET = frozenset(decide.RULES["always"]) - {"list_pending_actions"}  # what she writes down is not read out
SHOWN = frozenset(decide.RULES["shown"])  # what these find is printed under her line, never worded by a voice
_NAME = re.compile(r"(?<![.!?…]\s)(?<!^)(?<![\"'(])\b[A-Z][a-z]{2,}\b")


def _changed(results) -> list:
    """The tools that really changed something, as far as the runtime saw."""
    return [tool for tool, _, state, _ in results if state == "ran"]


def _done(answer, results) -> bool:
    """What he asked for was really done, and nothing of it waits."""
    return (any(tool == answer.wanted or tool in QUIET for tool in _changed(results))
            and not any(state == "filed" for _, _, state, _ in results))


def _claims_untruly(reply: str, answer, results) -> bool:
    ran, filed = _changed(results), any(state == "filed" for _, _, state, _ in results)
    for verb in (found.lower() for found in _RE["claim"].findall(reply)):
        if verb in ("filed", "proposed"):
            if not filed:
                return True
        elif not any(tool.startswith(tuple(RULES["claim_tools"].get(verb, "?").split())) for tool in ran):
            return True
    if _done(answer, results):  # that one thing, and nothing wider
        return bool(_WIPED.search(reply))
    return bool(_RE["done"].search(reply)) or bool(answer.wanted and claims.sounds_done(reply))


def _news(tell) -> str:
    """What he is still waiting to hear: an answer to a goal of his, or how a job of hers ended."""
    row = _NEWS.match(tell.text)
    return " ".join(filter(None, row.groups())) if row else ""


def _says(reply: str, news: str) -> bool:
    return bool({word[:4] for word in recall.terms(news)} & {word[:4] for word in recall.terms(reply)})


def _uses_memory(reply: str, answer) -> bool:
    kept = [tell.text for tell in answer.tells if tell.source in MEMORY]
    return not kept or any(_says(reply, text) for text in kept)


def _made_up_day(reply: str, answer, text: str) -> bool:
    """Asked about her day she tells of it, or not, but never of another one."""
    day = set(recall.terms(" ".join(tell.text for tell in answer.tells if tell.source == DAY)))
    return bool(day and answer.kind == "question about her" and _HER_DAY.search(text)
                and not day & set(recall.terms(reply)))


def _invented(reply: str, sheet: str, text: str) -> str:
    """A number, path, address or name that is neither on the sheet nor in his words."""
    known = f"{sheet}\n{text}".casefold()
    return next((found for pattern in (_EXACT, _NAME) for found in pattern.findall(reply)
                 if found.casefold() not in known), "")


def fault(reply: str, sheet: str, answer, results=(), text: str = "") -> str:
    """What is wrong with this line, or ''."""
    if any(leak in reply for leak in RULES["leaks"]) or any(row in reply.casefold() for row in _ROWS):
        return "you repeated the headings you were given"
    if len(reply) > RULES["max_chars"]:
        return "it is far too long"
    if _claims_untruly(reply, answer, results):
        return "it says something was done that was not"
    if _made_up_day(reply, answer, text):
        return "your day was not that: tell only what your own day at home says"
    if answer.hurting and _RE["insults"].search(reply):
        return "he is hurting: no insults now"
    if ears.did_she(text) and not any(_DONE_BEFORE.search(tell.text) for tell in answer.tells) \
            and _RE["did_it"].search(reply) and not (_RE["waits"].search(reply) or _RE["refusing"].search(reply)):
        return "you have not done it"
    if answer.kind == "question about him" and not _uses_memory(reply, answer):
        return "you did not say what you remember"
    for tell in answer.tells:
        if tell.source == 'common knowledge' and (not _says(reply, tell.text)
                or re.search(r"\b(?:never|not|no|instead|only)\b|n['’]t\b", reply, re.IGNORECASE)):
            return 'keep the meaning of the supplied fact'
        if (best := _PREFERS.match(tell.text)) and best[1].casefold() not in reply.casefold():
            return f"your answer is {best[1]}"
    if claims.no_job(reply, text, [tool for tool, _, _, _ in results]):
        return "it says a job is running, and none is"
    if answer.wanted and any(state == "filed" for _, _, state, _ in results) and not _RE["waits"].search(reply):
        return "you left out that it waits for his approval"
    if _done(answer, results) and _RE["denied"].search(reply):
        return "it says nothing was done, and it was done"
    if answer.stance in ("no", "later") and _RE["agreeing"].search(reply):
        return "it agrees, and your answer is no"
    if answer.stance in ("yes", "grudging") and answer.wanted and _RE["refusing"].search(reply):
        return "it refuses, and your answer is yes"
    if (answer.tells or results) and (found := _invented(reply, sheet, text)):
        return f"{found!r} is not among the facts"
    return ""


def _pick(rows: list, text: str, day: str) -> str:
    return rows[int(hashlib.sha256(f"{day}\n{text}".encode()).hexdigest()[:8], 16) % len(rows)]


def _opening(answer, results, text: str, day: str) -> list:
    if answer.hurting and answer.kind != "pain":
        return [_pick(RULES["kind"]["gentle"], text, day)]
    if answer.asks and not answer.deeds:
        return []
    if results and all(tool in QUIET and state == "ran" for tool, _, state, _ in results):
        return [_pick(RULES["kind"]["kept"], text, day)]
    if answer.kind in ("request", "silly favour") or answer.wanted:
        if answer.stance == "yes" and not answer.wanted and answer.deeds:
            return [RULES["looked"]]
        return [_pick(RULES["stance"][answer.stance], text, day)]
    if answer.kind == "question about her" and any(tell.source == "your own records" for tell in answer.tells):
        return []
    if answer.kind == "question about the world" and any(state == "ran" for _, _, state, _ in results):
        return [RULES["looked"]]
    rows = RULES["kind"].get(answer.kind, RULES["kind"]["other"])
    if answer.kind == "question about him" and not answer.tells:
        rows = RULES["kind"]["nothing on him"]
    if answer.kind == "question about the world" and answer.tells:
        if all(tell.text in (decide.RULES["common"], decide.RULES["no_look_up"]) for tell in answer.tells):
            return []
        rows = [RULES["looked"]]
    return [_pick(rows, text, day)]


def _to_him(text: str) -> str:
    """A row written to her, as she would say it to him."""
    for pattern, put in RULES["to_him"]:
        text = re.sub(pattern, put, text)
    return text


def _of_day(text: str) -> str:
    """A diary row, which is about her, in her own mouth."""
    text = re.sub(r"^(?:Now(?: \(paused\))?|Why|She keeps|She knows): |^[\d: ]+, [^:]+: ", "", text)
    for pattern, put in RULES["day_to_him"]:
        text = re.sub(pattern, put, text)
    text = first.person(text)
    return text[:1].upper() + text[1:]


def _told(answer) -> list:
    if answer.kind == "pain":  # she is there; nothing of her notes belongs here
        return []
    own = {decide.RULES["common"]: "common", decide.RULES["no_look_up"]: "no_look_up",
           decide.RULES["no_hands"]: "no_hands", decide.RULES["no_day"]: "no_day"}
    return [RULES[own[tell.text]] if tell.text in own else _of_day(bounded_text(tell.text, 200))
            if tell.source == DAY else _to_him(bounded_text(tell.text, 200))
            for tell in answer.tells[:3]]


def _offline(state: str, result) -> bool:
    """It needed the internet and there is none; nothing else says anything about it."""
    return state == "failed" and RULES["offline_mark"] in str(result)


def line(answer, results=(), text: str = "", day: str = "") -> str:
    """Her own plain words: the take, what really happened and what she knows."""
    offline = any(_offline(state, result) for _, _, state, result in results)
    said = [] if offline else _opening(answer, results, text, day)
    for tool, _, state, result in results:
        if tool in QUIET and state == "ran":
            continue
        if _offline(state, result):
            said.append(RULES["offline"])
            continue
        if state != "ran" or tool == answer.wanted:
            said.append(RULES["states"][state])
        if state in ("ran", "failed") and tool != answer.wanted and tool not in SHOWN:
            said.append(bounded_text(result, 500))
    said += _told(answer)
    said += [_to_him(text) for _, text in answer.mentions]
    if answer.asks and not answer.deeds and answer.why != "you cannot":
        said.append(RULES["ask"])
    if answer.hurting and re.search(RULES["crisis_words"], text, re.IGNORECASE):
        said.append(RULES["crisis"])
    return " ".join(said)


def under(results) -> str:
    """The rows as code prints them, whatever the voice says."""
    return "\n".join(line for tool, _, state, result in results if tool in SHOWN and state in ("ran", "failed")
                     for line in str(result).strip().splitlines() if line.strip())


async def _voiced(voice, sheet: str) -> str:
    try:
        reply = voice(sheet)
        if inspect.isawaitable(reply):
            reply = await reply
    except (OSError, ValueError, TimeoutError):
        return ""
    return reply.strip() if isinstance(reply, str) and not reply.startswith("Error:") else ""


async def say(sheet: str, voice, answer, results=(), text: str = "", day: str = "") -> str:
    """The voice's words when they hold; `voice` is handed in and may be None."""
    if answer.stance == "silent":
        return ""
    if not results and not answer.hurting and not answer.asks:
        fixed = [tell for tell in answer.tells if tell.source in
                 ('my reasoning', 'unsettled evidence', 'insufficient evidence')]
        if fixed:
            news = [_to_him(tell.text) for tell in answer.tells if _news(tell)]
            return ' '.join([*(RULES['common'] if t.text == decide.RULES['common'] else t.text for t in fixed),
                             *news, *(_to_him(words) for _, words in answer.mentions)])
    asked = sheet
    for _ in range(2 if voice else 0):
        reply = await _voiced(voice, asked)
        if not reply:
            break
        if not (wrong := fault(reply, sheet, answer, results, text)):
            offline = any(_offline(state, result) for _, _, state, result in results)
            named = [RULES["offline"]] if offline and "internet" not in reply.casefold() else []
            return " ".join([reply, *named, *(_to_him(tell.text) for tell in answer.tells
                                      if (news := _news(tell)) and not _says(reply, news))])
        asked = sheet + RULES["retry"] % wrong
    return line(answer, results, text, day)
