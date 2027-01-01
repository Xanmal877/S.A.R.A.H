"""What of hers fits words in free form, by rule: the tool groups, the example questions and known names."""
import json
import logging
import re
from pathlib import Path

from modules.memory import recall
from modules.tools.tool_groups import CORE, GROUPS, matched_groups

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_SKILLS = json.loads((Path(__file__).parents[1] / "tools" / "skills.json").read_text(encoding="utf-8"))
_UNIT = re.compile(r"\b[\w@.-]+\.service\b")
_BEFORE = {kind: re.compile(rf"\b([\w@.-]+) {kind}\b") for kind in ("service", "container")}
_NOT_A_NAME = frozenset("a an the any every no this that each one my your his her their which some failed "
                        "failing system running stopped new".split())
logger = logging.getLogger("Means")


def _words(text: str) -> set:
    return {word.rstrip("s") for word in recall.terms(text)} - set(RULES["ignored"].split())


def _score(tool: str, words: set, groups: set) -> int:
    group = RULES["tools"][tool]
    if group != CORE and group not in groups:
        return 0
    triggers = GROUPS[group][1] if group != CORE else ""
    shared = len(words & _words(f"{_SKILLS.get(tool, {}).get('ask', '')} {tool.replace('_', ' ')} {triggers}"))
    return shared if group != CORE or shared > 1 else 0


def named(text: str, known: dict) -> list:
    """(kind, name) of everything of a kind she can know that the words name."""
    low = text.casefold()
    found = [("service", name) for name in _UNIT.findall(text)]
    for kind, pattern in _BEFORE.items():
        found += [(kind, name) for name in pattern.findall(text) if name.casefold() not in _NOT_A_NAME]
    for kind, names in known.items():
        found += [(kind, name) for name in names
                  if re.search(rf"(?<![\w-]){re.escape(name.casefold())}(?![\w-])", low)]
    return list(dict.fromkeys(found))


def find(text: str, known: dict = None):
    """[(tool, args)] that would look into it; None when nothing of hers fits."""
    calls = []
    for kind, name in named(text, known or {}):
        tool, argument = RULES["named"][kind]
        value = "*" if kind == "folder" else name
        calls.append((tool, {argument: value} if argument else {}))
    if not calls:
        words, groups = _words(text), matched_groups(text)
        scored = sorted(((_score(tool, words, groups), tool) for tool in RULES["tools"]), key=lambda row: -row[0])
        calls = [(tool, {}) for score, tool in scored if score]
    unique = [call for number, call in enumerate(calls) if call not in calls[:number]]
    return unique[:RULES["most"]] or None


def known_names(character_id: str, events: dict) -> dict:
    """The services the runtime saw fail, his shared folders and his projects."""
    keys = [key.split("|", 1) for key in events if "|" in key]
    names = {"service": [subject.removesuffix(".service") for kind, subject in keys if kind == "service-failed"]}
    try:
        from modules.files import shared
        folders = shared.load()
        if folders:
            from modules.projects.overview import Overview
            names["folder"] = [path.name for path in folders]
            names["project"] = list(Overview(True, character_id).names.values())
    except (OSError, ValueError) as e:
        logger.warning("Could not look up names: %s", type(e).__name__)
    return names
