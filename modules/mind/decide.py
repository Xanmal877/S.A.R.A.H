"""Her mind in a talk (#191): how she takes it, whether she will, what she does about it, what she tells
and what she brings up. Rules only: the same inputs give the same Answer."""
import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from modules.memory import recall
from modules.mind import relations
from modules.soul import bearing, pain

RULES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_WORDS = {name: re.compile(RULES[name], re.IGNORECASE) for name in ("safety", "urgent", "please", "firm", "current")}


@dataclass(frozen=True)
class Tell:
    text: str
    source: str = "your own records"
    foreign: bool = False  # text she did not write


def _neutral(topic: str) -> float:
    return 0.0


def _nothing_kept(character: str, heard: list, text: str) -> list:
    return []


@dataclass
class World:
    """Everything the mind may read, gathered before it decides."""
    text: str = ""
    day: str = ""
    hurting: bool = False
    records: dict = field(default_factory=dict)  # key: [Tell]
    required: dict = field(default_factory=dict)  # tool: argument names it cannot do without
    risk: dict = field(default_factory=dict)  # tool: risk category
    which: object = staticmethod(lambda _tool, _args, _memories: "")  # keep.which_to_ask
    earlier: tuple = ()  # what he said earlier today
    orders_today: int = 0
    news: tuple = ()  # Tells he has not heard yet: a job of hers that ended
    mentions: tuple = ()  # (key, text) she could bring up, the weightiest first
    said_today: object = staticmethod(lambda key: False)
    taste: object = staticmethod(_neutral)
    character: str = "sarah"
    remembers: object = staticmethod(_nothing_kept)  # (character, heard, text) -> [fact]: what she chose to keep


@dataclass
class Answer:
    stance: str = "yes"  # yes, grudging, later, no, silent
    kind: str = "other"
    take: str = ""
    deeds: list = field(default_factory=list)  # (tool, args)
    tells: list = field(default_factory=list)
    mentions: list = field(default_factory=list)  # (key, text)
    asks: str = ""
    why: str = ""
    wanted: str = ""  # what he asked her to do, as heard
    hurting: bool = False


def _seed(world: World) -> int:
    return int(hashlib.sha256(f"{world.day}\n{_plain(world.text)}".encode()).hexdigest()[:8], 16)


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _pushed(world: World) -> str:
    """Why he is not to be put off, or ''."""
    said = _plain(world.text)
    if _WORDS["firm"].search(world.text):
        return "he ordered it"
    if _WORDS["urgent"].search(world.text):
        return "it cannot wait"
    if said and any(said == _plain(earlier) for earlier in world.earlier):
        return "he asked again"
    if _WORDS["please"].search(world.text):
        return "he said please"
    return ""


def _weighed(terms: dict, world: World, topic: str) -> tuple:
    """(stance, why) on being asked to do something."""
    take, liking, pushed = bearing.take(terms, RULES["asked"]), world.taste(topic), _pushed(world)
    if _WORDS["safety"].search(world.text):
        return "yes", "it is about safety"
    if pushed:
        return "grudging", pushed
    if liking <= RULES["dislikes_below"]:
        return "no", "you cannot stand it"
    if liking >= RULES["likes_above"]:
        return "yes", "you like it"
    if take == "reluctant":
        return "later", "you are not in the mood"
    if world.orders_today >= RULES["tired_of_giving"]:
        return "later", "you have done enough for him today"
    return ("yes" if take == "willing" else "grudging"), ""


def _favour(terms: dict, world: World, topic: str) -> tuple:
    if world.taste(topic) >= RULES["likes_above"] or _pushed(world):
        return "grudging", "he begged"
    if bearing.take(terms, RULES["asked"]) != "reluctant" and _seed(world) % RULES["favour_one_in"] == 0:
        return "grudging", "it happens to amuse you"
    return "no", "he can beg for it"


def _take(terms: dict, heard: list) -> str:
    for entry in heard:
        remark = RULES["remarks"].get(entry.kind, entry.kind)
        if remark in bearing.RULES["fits"] and remark != RULES["asked"]:
            return bearing.take(terms, remark)
    return ""


def _deeds(answer: Answer, terms: dict, heard: list, world: World) -> None:
    """What she does about it: looking something up is answered, changing something is weighed."""
    for entry in heard:
        tool = entry.deed
        if not tool or entry.kind != "request" and world.risk.get(tool) != "readonly":
            continue  # a question never changes anything
        if tool == "write_new_file" and "text" not in entry.args and world.earlier:
            entry = replace(entry, args={**entry.args, "text": world.earlier[-1] + "\n"})  # "write that down"
        if missing := [name for name in world.required.get(tool, ()) if name not in entry.args]:
            answer.asks = f"Which {missing[0].replace('_', ' ')} he means."
            continue
        if world.risk.get(tool) != "readonly" and tool not in RULES["always"]:
            stance, why = ("yes", "it is no time to argue") if world.hurting else _weighed(terms, world, entry.about)
            answer.stance, answer.why, answer.wanted = stance, why, answer.wanted or tool
            if stance in ("later", "no"):
                continue
        if asks := world.which(tool, entry.args, world.remembers(world.character, heard, world.text)):
            answer.asks = asks  # she holds it two ways, and the deed depends on it
            continue
        if (tool, entry.args) not in answer.deeds and len(answer.deeds) < RULES["max_deeds"]:
            answer.deeds.append((tool, dict(entry.args)))


def _tells(answer: Answer, heard: list, world: World) -> None:
    for entry in heard:
        for key in RULES["tells"].get(entry.kind, ()):
            answer.tells += [tell for tell in world.records.get(key, ()) if tell not in answer.tells]
    ordered = all(entry.deed for entry in heard)  # he asked for something to be done, not for her memories
    remembered = [] if ordered else world.remembers(world.character, heard, world.text)
    kept = []
    for memory in remembered:
        finding = getattr(memory, 'finding', None)
        content = str(memory)
        if len(content) > recall.RECORD_LIMIT and hasattr(memory, 'source'):
            content = recall.bounded([(memory.text, f' ({memory.source})')])
        if finding and not finding.episode:
            kept.append(Tell(finding.text, 'my reasoning'))
        elif getattr(memory, 'sides', None):
            kept.append(Tell(content, 'unsettled evidence', foreign=True))
        else:
            kept.append(Tell(content, 'what you remember', foreign=True))
    if not kept and any(entry.kind == "question about him" for entry in heard):
        asked = recall.terms(world.text)  # what he said a moment ago is in no store yet
        kept = [Tell(f'He said: "{said}"', "what you remember") for said in reversed(world.earlier)
                if set(asked) & set(recall.terms(said)) and "?" not in said][:1]
    if any(tell.text.startswith(tuple(RULES["became"].values())) for tell in answer.tells):
        kept = []  # the record of the deed itself, not what it looked like when he asked for it
    if any(tell.text.startswith("He said: ") for tell in kept):  # she does remember what became of it
        answer.tells = [tell for tell in answer.tells if tell.text != RULES["no_record"]]
    answer.hurting = answer.hurting or any(pain.said(tell.text) for tell in kept)  # no jokes over what hurt him
    answer.tells = [*kept, *(tell for tell in answer.tells if tell not in kept)][:RULES["max_tells"]]
    if not answer.hurting:
        answer.tells = [*world.news, *answer.tells]  # he has not heard these, so they come first
    for entry in heard:
        if entry.kind != "question about the world" or entry.deed or world.records.get("memory") or kept:
            continue
        look_up = RULES["look_up"]
        if knowledge := relations.general(world.text):
            answer.tells.append(Tell(knowledge, 'common knowledge'))
        elif not _WORDS["current"].search(world.text):
            answer.tells.append(Tell(RULES["common"], "insufficient evidence"))
        elif look_up["tool"] in world.risk:
            answer.deeds.append((look_up["tool"], {look_up["arg"]: entry.about or world.text}))
        else:
            answer.tells.append(Tell(RULES["no_look_up"]))


def _brought_up(answer: Answer, heard: list, world: World) -> None:
    if world.hurting or not any(entry.kind in RULES["mention_on"] or key.startswith("view:")
                                for entry in heard for key, _ in world.mentions):
        return
    casual = all(entry.kind in RULES["mention_on"] for entry in heard) and not answer.deeds
    for key, text in world.mentions:
        if not (casual or key.startswith("view:")) or world.said_today(key):
            continue
        if text := text() if callable(text) else text:  # what costs her something is drawn only when used
            answer.mentions.append((key, str(text)))
            return


def answer(mind, heard: list, world: World) -> Answer:
    """`mind` is her mental state; nothing of it is changed."""
    kinds = [entry.kind for entry in heard]
    result = Answer(kind=kinds[0], hurting=world.hurting or "pain" in kinds)
    terms = bearing._terms(mind)
    if "order to be quiet" in kinds:
        result.stance = "silent"
        return result
    if "order to stop" in kinds or kinds == ["no"]:
        result.why = "he said so"
        return result
    result.take = "" if result.hurting else _take(terms, heard)
    _deeds(result, terms, heard, world)
    if "silly favour" in kinds and not result.hurting:
        topic = next(entry.about for entry in heard if entry.kind == "silly favour")
        result.stance, result.why = _favour(terms, world, topic)
    unheld = [entry for entry in heard if entry.kind == "request" and not entry.deed]
    if unheld and not result.deeds:
        result.stance, result.why = "no", "you cannot"
        result.tells.append(Tell(RULES["no_hands"]))
    if "question about her" in kinds and not world.records.get("doing") \
            and re.search(RULES["her_day"], world.text, re.IGNORECASE):
        result.tells.append(Tell(RULES["no_day"]))
    _tells(result, heard, world)
    _brought_up(result, heard, world)
    return result


def follow(answered: Answer, tool: str, args: dict, result: str, world: World):
    """The second deed the first result calls for, or None. Only looking is done without being asked."""
    if len(answered.deeds) >= RULES["max_deeds"]:
        return None
    for row in RULES["follow"]:
        if row["after"] != tool or not (found := re.search(row["when"], str(result), re.MULTILINE)):
            continue
        values = {**args, **found.groupdict()}
        then = (row["then"], {name: values[source] for name, source in row["args"].items() if source in values})
        if world.risk.get(row["then"]) == "readonly" and then not in answered.deeds:
            return then
    return None
