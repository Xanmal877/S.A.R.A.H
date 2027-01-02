"""A talk from end to end (#191): ears, mind, hands, sheet, voice, check. The model translates his words
into closed lists and says her settled answer; nothing else of the talk is its doing."""
import asyncio
import hashlib
import logging
import re
from dataclasses import asdict
from datetime import datetime

from modules import operator_stop
from modules.context import (GENERAL_HEADING, _memory_reminder_summary, _semantic_fact_summary, bounded_text,
                             character_scope)
from modules.inner_world.report import context_section
from modules.memory import conversation, local_mark
from modules.mind import decide, ears, keep, sheet, speak, taste
from modules.soul import bearing, feelings, hearing, pain
from modules.soul.action_proposals.action_proposals import get_action_proposal_store, get_risk_category
from modules.soul.goals import asked, word
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state import her_say
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.tools import orders, skill_catalogue, time_budget
from modules.tools.tool_registry import registry
from modules.workers import store as jobs

logger = logging.getLogger("Talk")
MODEL_LEAST_S = 10.0
NEWS_MOST = 3
EVEN = 0.1
NOT_UNDERSTOOD = ("other", "question about the world", "request")  # with no deed, and no one to translate them
GOAL_KEPT = "The goal is kept."


def _safely(read, empty):
    """What she cannot read she does not tell; it never stops a talk."""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 - optional recall must not break a talk
        logger.warning("Could not read a record: %s", type(exc).__name__)
        return empty


def _taste(character_id: str, mind):
    return lambda topic: _safely(lambda: taste.of(character_id, topic, mind).like, 0.0) if topic else 0.0


def _remembers():
    return lambda character, heard, text: _safely(lambda: list(keep.remembers(character, heard, text)), [])


def _throwback(character: str, heard: list, text: str, hurting: bool):
    """One thing of an earlier talk to throw back at him, drawn only if she brings it up."""
    return lambda: _safely(lambda: keep.throwback(character, heard, text, hurting=hurting), None)


def _keep_after(mind, text: str, reply: str, exchange: dict, local_only: bool) -> None:
    """Told once of each exchange, after it."""
    _safely(lambda: keep.after({"said": text, "reply": reply, "feeling": feelings.words(mind),
                                "at": conversation.now(), "local_only": local_only, **exchange}), None)


def _lists(orchestrator, person_id: str, text: str) -> tuple:
    """(what his message may point at, {tool: required arguments}, {tool: risk})."""
    permitted = orchestrator._permitted_tools()
    asks = {name: row["ask"] for name, row in skill_catalogue.data().items() if "ask" in row}
    schemas = {name: registry.get_tool(name)["args_schema"] for name in permitted}
    people = _safely(lambda: get_person_profile_store(orchestrator.character_id).list_profiles(), [])
    known = ears.lists(text, permitted, asks, {name: row["properties"] for name, row in schemas.items()},
                       [row["display_name"] for row in people if row["person_id"] != person_id])
    return (known, {name: tuple(row.get("required", ())) for name, row in schemas.items()},
            {name: get_risk_category(name) for name in permitted})


def _tells(text: str, source: str, most: int = 4) -> list:
    rows = [row.strip().removeprefix("- ") for row in str(text).split(GENERAL_HEADING)[0].splitlines()]
    return [decide.Tell(row, source) for row in rows if row and not row.startswith(("[", "Profile ("))][:most]


def _records(character_id: str, person_id: str, mind, text: str, about: str, wanted: bool = False) -> dict:
    """`wanted`: he asks for her opinion, so that she says it even when it is that she has none."""
    def own_goals():
        return [g["title"] for g in get_goal_store(character_id).list_active(limit=None) if g.get("origin") == "self"]

    def opinions():
        sides = [side.strip() for side in re.split(r"\s+or\s+", about)] if about else []
        if len(sides) > 1:
            best = taste.compare(character_id, sides, mind)
            return [f"You prefer {best.topic}: {best.why}."]
        if about and (hers := taste.of(character_id, about, mind)):
            feels = "like" if hers.like > EVEN else "cannot stand" if hers.like < -EVEN else "do not care about"
            return [f"You {feels} {about}: {hers.why}."] if hers.known or wanted else []
        held = get_identity_state(character_id).to_dict()["opinions"]
        return [f"About {topic}: {row.get('opinion', '')}" for topic, row in held.items()
                if about and (topic.casefold() in about.casefold() or about.casefold() in topic.casefold())
                and not (row.get(local_mark.FIELD) and local_mark.cloud())]

    def pending():
        rows = get_action_proposal_store(character_id).list_pending()
        said = text.casefold()
        rows = [f"This still waits for his approval and has not happened: {sheet.deed(row['tool'], row['args'])}."
                for row in rows if any(str(value).casefold() in said for value in row["args"].values() if value)]
        return rows or ([decide.RULES["no_record"]] if ears.did_she(text) else [])

    profile = _safely(lambda: get_person_profile_store(character_id).summary(person_id), "")
    memory = [*_tells(_semantic_fact_summary(text, character_id, text), "a fact you keep"),
              *[tell for tell in _tells(_memory_reminder_summary(text, character_id, text), "what you remember")
                if not pain.said(tell.text)]]
    return {"mood": [decide.Tell(f"You are {bearing.mood(mind)}.", "your mood")],
            "doing": _tells(_safely(lambda: context_section(character_id), ""), "your own day at home", 3),
            "goals": [decide.Tell(f"You are after: {title}.", "your goals") for title in _safely(own_goals, [])[:2]],
            "him": _tells(profile, "what you keep about him"),
            "memory": memory, "pending": [decide.Tell(row, "your own records") for row in _safely(pending, [])[:2]],
            "opinion": [decide.Tell(row, "your opinion") for row in _safely(opinions, [])[:2]]}


def _key(kind: str, text: str) -> str:
    return f"{kind}:{hashlib.sha256(text.encode()).hexdigest()[:24]}"


def _mentions(character_id: str, person_id: str, mind, text: str, records: dict, cut_off, throwback) -> list:
    """What she could bring up herself, the weightiest first."""
    found = []
    if view := _safely(lambda: her_say.choose(character_id, person_id, text,
                                              hurried=time_budget.current.get() is not None), None):
        found.append((f"view:{view.key}", view.plain))
    found.append(("throwback", throwback))
    if records["doing"]:
        found.append((_key("home", records["doing"][0].text), records["doing"][0].text))
    if grudge := _safely(lambda: feelings.words(mind), ""):
        found.append((_key("grudge", grudge), f"You are {grudge}."))
    if cut_off:
        row = f"You were in the middle of this with him: {bounded_text(cut_off['asked'], 200)}"
        found.append((_key("unfinished", row), row))
    found += [(_key("wish", tell.text), tell.text) for tell in records["goals"][:1]]
    return found


def _said_today(character_id: str):
    return lambda key: _safely(lambda: get_identity_state(character_id).said_lately(key.removeprefix("view:")), False)


def _today(character_id: str, person_id: str, local: bool) -> tuple:
    """The last turns of this talk, and what he said earlier today."""
    turns = _safely(lambda: conversation.recent_turns(character_id, person_id, local_model=local), [])
    turns = local_mark.visible(turns)
    day = datetime.fromtimestamp(conversation.now()).date()
    return ([(turn["user"], turn["reply"]) for turn in turns],
            tuple(turn["user"] for turn in turns if datetime.fromtimestamp(turn["at"]).date() == day))


def _model(orchestrator, client):
    """The one way a model is reached in a talk: text in, text out, inside his time."""
    ask = getattr(client, "generate_response", None)
    if ask is None:
        return None

    failed = []

    async def reply(prompt):
        left = time_budget.left()
        if failed or operator_stop.refusal() or (left is not None and left <= 0):
            return None
        orchestrator._model_calls += 1
        try:
            async with asyncio.timeout(None if left is None else max(left, MODEL_LEAST_S)):
                said = await ask(prompt)
            if str(said).startswith("Error:"):
                failed.append(said)  # it is not asked a second time for this message
            return said
        except (TimeoutError, OSError, ValueError) as exc:
            logger.warning("The voice did not answer: %s", type(exc).__name__)
            return None

    reply.failed = failed
    return reply


async def _hands(orchestrator, answer, world, kept: str) -> list:
    """(tool, args, state, result) of each deed she chose and of those its results call for."""
    results, queue = [], list(answer.deeds)
    if kept and not any(tool in asked.TOOLS for tool, _ in queue):
        queue.insert(0, ("create_goal", {"title": answer.wanted or "that"}))
    for tool, args in queue:
        if operator_stop.refusal() or len(results) >= decide.RULES["max_deeds"]:
            break
        if tool in asked.TOOLS and kept:
            orchestrator.tools_run.append(tool)
            results.append((tool, args, "ran", GOAL_KEPT))
            continue
        orchestrator._next_step = f"go on after {tool}"
        state, result = await orchestrator.do(tool, args)
        results.append((tool, args, state, str(result)))
        if then := decide.follow(answer, tool, args, result, world):
            answer.deeds.append(then)
            queue.append(then)
    return results


def _mind_of(agent, character_id: str):
    mind = getattr(getattr(agent, "soul", None), "mental_state", None)
    return mind if mind is not None and mind.personality() is not None else word.mind_of(character_id)


async def _talked(agent, orchestrator, client, text: str, person_id: str, said_before: str) -> str:
    character_id, local = orchestrator.character_id, orchestrator.local_data_allowed
    hurting = _safely(lambda: pain.said(text) or pain.still(character_id, person_id, local_model=local), False)
    kept = asked.write_down()
    hearing.hear(agent, person_id, text)
    mind = _mind_of(agent, character_id)
    known, required, risk = _lists(orchestrator, person_id, text)
    voice = _model(orchestrator, client)
    heard = await ears.hear(text, known, voice)
    turns, earlier = _today(character_id, person_id, local)
    records = _records(character_id, person_id, mind, text, next((h.about for h in heard if h.about), ""),
                       any(h.kind == "opinion asked" for h in heard))
    ended = _safely(jobs.untold, [])[:NEWS_MOST]
    cut_off = conversation.take_checkpoint(character_id, person_id, local_model=local)
    world = decide.World(
        text=text, day=datetime.fromtimestamp(conversation.now()).date().isoformat(), hurting=hurting,
        records=records, required=required, risk=risk, earlier=earlier,
        orders_today=sum(map(orders.given, earlier)),
        news=tuple(decide.Tell(f"The {job['worker']} job you started has ended: {job['state']}.", "your own records")
                   for job in ended),
        mentions=tuple(_mentions(character_id, person_id, mind, text, records, cut_off,
                                 _throwback(character_id, heard, text, hurting))),
        said_today=_said_today(character_id), taste=_taste(character_id, mind),
        character=character_id, remembers=_remembers())
    answer = decide.answer(mind, heard, world)
    orchestrator.understood = bool(answer.deeds or answer.wanted or answer.asks) or answer.kind not in NOT_UNDERSTOOD
    orchestrator.lost = bool(voice and voice.failed) and not orchestrator.understood
    reply, results = "", []
    try:
        results = await _hands(orchestrator, answer, world, kept)
        if refused := operator_stop.refusal():
            orchestrator._keep_place(person_id, text)
            return refused
        orchestrator.exchange = {"heard": [asdict(entry) for entry in heard], "take": answer.take,
                                 "stance": answer.stance, "deeds": list(results)}
        talk = sheet.Talk(text, character_id, tuple(turns), said_before)
        reply = await speak.say(sheet.of(answer, results, mind, talk), voice, answer, results, text, world.day)
    finally:
        if reply and not answer.hurting:
            _safely(lambda: jobs.told(ended), None)
        brought = [key for key, _ in answer.mentions] if reply else []
        if cut_off and not any(key.startswith("unfinished") for key in brought):
            orchestrator._offer_again(person_id, cut_off)
        for key in brought:
            _safely(lambda: her_say.said(character_id, key.removeprefix("view:")), None)
    return reply


async def answer(agent, orchestrator, client, text: str, context: str = "", said_before: str = "") -> str:
    """Her reply to the owner at this computer; "" when she says nothing."""
    text = str(text)
    orchestrator.understood = orchestrator.lost = False
    orchestrator.exchange = None
    with orchestrator.attended(text) as person_id:
        seen = (getattr(context, local_mark.FIELD, False) is True
                or bool(said_before) and orchestrator.local_data_allowed)
        with character_scope(orchestrator.character_id, person_id), \
                local_mark.scope(orchestrator.local_data_allowed, seen) as scope:
            if refused := operator_stop.refusal():
                return refused
            try:
                reply = await _talked(agent, orchestrator, client, text, person_id, said_before)
            except asyncio.CancelledError:
                orchestrator._keep_place(person_id, text)
                raise
            finally:
                orchestrator.read_local_only = scope.marked
            if reply and orchestrator._named:
                reply = "\n".join([reply, *(f"(Named before starting: {n})" for n in orchestrator._named.values())])
            if reply and not orchestrator.lost:
                orchestrator._remember_turn(person_id, text, reply)
                orchestrator.read_local_only = scope.marked
            if orchestrator.exchange:
                _keep_after(_mind_of(agent, orchestrator.character_id), text, reply, orchestrator.exchange,
                            scope.marked)
            return reply
