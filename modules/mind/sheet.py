"""What the voice gets, and only that (#191): who she is, how she is, her settled answer, the facts,
what she brings up, the last turns and his words."""
import json
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from modules.context import bounded_text, contained
from modules.evals.voice import style_prompt
from modules.mind import speak
from modules.soul import bearing

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Talk:
    text: str
    character_id: str = "sarah"
    turns: tuple = ()  # (his words, her reply)
    said_before: str = ""  # what she said unprompted, before he wrote
    other: bool = False  # somebody who is not the owner
    public: bool = False  # others can read the reply


def deed(tool: str, args: dict) -> str:
    """The deed in plain words."""
    try:
        return RULES["deeds"][tool].format(**args)
    except LookupError:
        return RULES["other_deed"]


def _rows(answer, results) -> list:
    rows = [RULES["kinds"].get(answer.kind, RULES["kinds"]["other"])]
    settled = False
    for tool, args, state, result in results:
        if tool == answer.wanted and not settled:
            settled = True
            rows.append(f"He asked you to {deed(tool, args)}. {RULES['stances'][answer.stance]} "
                        f"{RULES['states'][state]}")
        else:
            rows.append(RULES["looked"][state].format(deed=deed(tool, args)))
        if tool in speak.SHOWN and state in ("ran", "failed"):
            rows.append(RULES["printed"] % len(speak.under([(tool, args, state, result)]).splitlines()))
    ran = any(state == "ran" for _, _, state, _ in results)
    if not settled and not ran and (answer.wanted or answer.kind in ("request", "silly favour")):
        rows.append(f"{RULES['stances'].get(answer.stance, '')} Nothing was done.")
    if answer.why:
        rows.append(f"Why: {answer.why}.")
    if answer.take:
        rows.append(RULES["takes"][answer.take])
    if answer.asks:
        rows.append(f"Ask him: {answer.asks}")
    return rows + [RULES["news"] % contained(tell.text) for tell in answer.tells if speak._news(tell)]


def _facts(answer, results) -> list:
    rows = [f"- ({tell.source}{', ' + RULES['untrusted'] if tell.foreign else ''}) "
            + (json.dumps(tell.text, ensure_ascii=False) if tell.foreign else contained(tell.text))
            for tell in answer.tells]
    rows += [f"- (what it found, {RULES['untrusted']}) "
             f"{json.dumps(bounded_text(result, RULES['fact_chars']), ensure_ascii=False)}"
             for tool, _, state, result in results
             if state in ("ran", "failed") and tool not in speak.QUIET | speak.SHOWN]
    return rows


def _worn(talk: Talk) -> list:
    """Her pet words of the last replies, which he has not used himself."""
    replies = [set(re.findall(r"[a-z']{5,}", hers.casefold())) for _, hers in talk.turns[-RULES["turns_sent"]:]]
    count = Counter(word for reply in replies for word in reply)
    return sorted(word for word, times in count.items() if times > 1 and word not in talk.text.casefold())[:8]


def _who(answer, mind, talk: Talk) -> str:
    """Who she is is the same with everybody; how she is with him is for him alone."""
    alone = not (talk.other or talk.public)
    rows = [] if alone else [RULES["name"] % talk.character_id.capitalize()]
    rows.append(bearing.person(mind) if mind.personality() else "")
    rows.append(style_prompt(talk.character_id, with_owner=alone, hurting=answer.hurting and alone,
                             work=False).strip())
    rows += [RULES[row] for row, holds in (("other", talk.other), ("public", talk.public)) if holds]
    return "\n".join(rows)


def of(answer, results, mind, talk: Talk) -> str:
    """`results`: (tool, args, state, result) of what ran."""
    parts = [f"{RULES['who']}\n{_who(answer, mind, talk)}",
             f"{RULES['mood']}\n{bearing.mood(mind)}",
             "\n".join([RULES["answer"], *_rows(answer, results)])]
    if facts := _facts(answer, results):
        parts.append("\n".join([RULES["facts"], *facts]))
    if answer.mentions:
        parts.append("\n".join([RULES["mentions"], *(f"- {contained(text)}" for _, text in answer.mentions)]))
    turns = [f"He: {contained(bounded_text(his, RULES['turn_chars']))}\n"
             f"You: {contained(bounded_text(hers, RULES['turn_chars']))}"
             for his, hers in talk.turns[-RULES["turns_sent"]:]]
    if talk.said_before:
        said = json.dumps(bounded_text(talk.said_before, RULES["fact_chars"]), ensure_ascii=False)
        turns.append(f"{RULES['unprompted']}\n  {said}")
    if turns:
        parts.append("\n".join([RULES["turns"], *turns]))
    if worn := _worn(talk):
        parts.append(RULES["worn"] % ", ".join(worn))
    parts.append(f"{RULES['said']}\n{json.dumps(talk.text, ensure_ascii=False)}")
    parts.append(RULES["write"])
    return "\n\n".join(parts)
