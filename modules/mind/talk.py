"""A talk from end to end (#191): ears, mind, hands, sheet, voice, check. The model translates his words
into closed lists and says her settled answer; nothing else of the talk is its doing."""
import asyncio
import hashlib
import logging
import os
import re
from dataclasses import asdict
from datetime import datetime

from modules import operator_stop
from modules.context import (GENERAL_HEADING, _memory_reminder_summary, _semantic_fact_summary, bounded_text,
                             character_scope)
from modules.files import changes, shared
from modules.inner_world.report import context_section
from modules.memory import conversation, local_mark, recall
from modules.mind import decide, ears, found, keep, musing, report, sheet, speak, taste, who
from modules.projects.overview import Overview
from modules.soul import bearing, feelings, hearing, pain
from modules.soul.action_proposals.action_proposals import get_action_proposal_store, get_risk_category
from modules.soul.goals import asked, word
from modules.soul.goals.goals import get_goal_store
from modules.soul.identity_state import her_say
from modules.soul.identity_state.identity_state import get_identity_state
from modules.soul.person_profiles import get_person_profile_store
from modules.tools import orders, skill_catalogue, time_budget
from modules.tools.tool_registry import registry
from modules.workers import config as workers_config, store as jobs

logger = logging.getLogger("Talk")
MODEL_LEAST_S = 10.0
NEWS_MOST = 3
NEWS = "news he has not heard: say it to him, in your own way"
EVEN = 0.1
TOLD = "tell:"
NOT_UNDERSTOOD = ("other", "question about the world", "request")  # with no deed, and no one to translate them
GOAL_KEPT = "The goal is kept."
_OF_REPORT = ("report", "into")


def _safely(read, empty):
    """What she cannot read she does not tell; it never stops a talk."""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 - optional recall must not break a talk
        logger.warning("Could not read a record: %s", type(exc).__name__)
        return empty


def _taste(character_id: str, mind, guest: bool):
    return lambda topic: _safely(lambda: taste.of(character_id, topic, mind, guest).like, 0.0) if topic else 0.0


def _remembers(goals):
    options = {'focus': set(recall.terms(' '.join(goal.text for goal in goals)))} if goals else {}
    return lambda character, heard, text: _safely(lambda: list(keep.remembers(character, heard, text, **options)), [])


def _throwback(character: str, heard: list, text: str, hurting: bool):
    """One thing of an earlier talk to throw back at him, drawn only if she brings it up."""
    return lambda: _safely(lambda: keep.throwback(character, heard, text, hurting=hurting), None)


def _keep_after(mind, text: str, reply: str, exchange: dict, local_only: bool) -> None:
    """Told once of each exchange, after it."""
    _safely(lambda: keep.after({"said": text, "reply": reply, "feeling": feelings.words(mind),
                                "at": conversation.now(), "local_only": local_only, **exchange}), None)


def _own_names(character_id: str) -> dict:
    """What of his the rules may know by name (#193); it never reaches a translator."""
    running = _safely(jobs.jobs, [])
    live = [job["id"] for job in running if job["state"] in jobs.LIVE]
    latest = {job["worker"]: job["id"] for job in reversed(running)}
    undone = {}
    for row in _safely(changes.rows, []):
        if not row.get("undone"):
            undone[row["what"]] = undone[""] = row["number"]
    return {"folder": [path.name for path in _safely(shared.load, {})],
            "project": _safely(lambda: list(Overview(True, character_id).names.values()), []),
            "worker": {**{name: latest.get(name, "") for name in _safely(workers_config.workers, {})},
                       "": live[0] if len(live) == 1 else ""},
            "live": live,
            "change": undone}


def _for_him(orchestrator, caller) -> list:
    """The readings she can do for him with any voice, because only he gets to see what they find (#193)."""
    if not caller.him or orchestrator.leaves_machine:
        return []
    allowed = orchestrator._effective_allowlist
    return [name for name in decide.RULES["shown"]
            if registry.get_tool(name) and get_risk_category(name) == "readonly"
            and (allowed is None or name in allowed)]


def _lists(orchestrator, caller, text: str) -> tuple:
    """(what his message may point at, {tool: required arguments}, {tool: risk})."""
    permitted = [name for name in orchestrator._permitted_tools() if name in caller.tools]
    permitted += [name for name in _for_him(orchestrator, caller) if name not in permitted]
    asks = {name: row["ask"] for name, row in skill_catalogue.data().items() if "ask" in row}
    schemas = {name: registry.get_tool(name)["args_schema"] for name in permitted}
    people = _safely(lambda: get_person_profile_store(orchestrator.character_id).list_profiles(), []) \
        if caller.him else []
    known = ears.lists(text, permitted, asks, {name: row["properties"] for name, row in schemas.items()},
                       [row["display_name"] for row in people if row["person_id"] != caller.person_id],
                       _own_names(orchestrator.character_id) if caller.him else {})
    return (known, {name: tuple(row.get("required", ())) for name, row in schemas.items()},
            {name: get_risk_category(name) for name in permitted})


def _tells(text: str, source: str, most: int = 4) -> list:
    rows = [row.strip().removeprefix("- ") for row in str(text).split(GENERAL_HEADING)[0].splitlines()]
    return [decide.Tell(row, source) for row in rows if row and not row.startswith(("[", "Profile ("))][:most]


def _opinions(character_id: str, mind, about: str, wanted: bool, guest: bool) -> list:
    """`wanted`: they ask for her opinion, so that she says it even when it is that she has none."""
    sides = [side.strip() for side in re.split(r"\s+or\s+", about)] if about else []
    if len(sides) > 1:
        best = taste.compare(character_id, sides, mind, guest)
        return [f"You prefer {best.topic}: {best.why}."]
    if about and (hers := taste.of(character_id, about, mind, guest)):
        feels = "like" if hers.like > EVEN else "cannot stand" if hers.like < -EVEN else "do not care about"
        return [f"You {feels} {about}: {hers.why}."] if hers.known or wanted else []
    held = {} if guest else get_identity_state(character_id).to_dict()["opinions"]
    return [f"About {topic}: {row.get('opinion', '')}" for topic, row in held.items()
            if about and (topic.casefold() in about.casefold() or about.casefold() in topic.casefold())
            and not (row.get(local_mark.FIELD) and local_mark.cloud())]


def _shared(character_id: str, caller, mind, about: str, wanted: bool) -> dict:
    """What anybody may have of her, and what she keeps about this person where nobody else reads."""
    opinions = _safely(lambda: _opinions(character_id, mind, about, wanted, not caller.him), [])
    profile = "" if caller.public else _safely(
        lambda: get_person_profile_store(character_id).summary(caller.person_id), "")
    source = "what you keep about him" if caller.him else "what you keep about them"
    return {"mood": [decide.Tell(f"You are {bearing.mood(mind)}.", "your mood")],
            "him": _tells(profile, source),
            "opinion": [decide.Tell(row, "your opinion") for row in opinions[:2]]}


def _records(character_id: str, caller, mind, text: str, about: str, wanted: bool = False) -> dict:
    shared = _shared(character_id, caller, mind, about, wanted)
    if not caller.him:
        return {**shared, "memory": _safely(lambda: who.theirs(character_id, caller, text), [])}

    def own_goals():
        goals = get_goal_store(character_id).list_active(person_id=(None, caller.person_id), limit=None)
        return [g['title'] for g in local_mark.visible(g for g in goals if g.get('origin') == 'self')]

    def asked_after():
        """What her own records say of the deed he names, the newest of each."""
        said, rows, store = text.casefold(), {}, get_action_proposal_store(character_id)
        unknown = {row["id"] for row in store.list_interrupted()}
        for row in sorted(store.list(limit=100), key=lambda row: row["created_at"]):
            if any(str(value).casefold() in said for value in row["args"].values() if value):
                rows[sheet.deed(row["tool"], row["args"])] = decide.RULES["became"].get(
                    "unknown" if row["id"] in unknown else row["status"])
        known = [f"{became}: {deed}." for deed, became in rows.items() if became]
        return known or ([decide.RULES["no_record"]] if ears.did_she(text) else [])

    memory = [*_tells(_semantic_fact_summary(text, character_id, text), "a fact you keep"),
              *[tell for tell in _tells(_memory_reminder_summary(text, character_id, text), "what you remember")
                if not pain.said(tell.text)]]
    return {**shared, "memory": memory,
            "doing": _tells(_safely(lambda: context_section(character_id), ""), "your own day at home", 3),
            "goals": [decide.Tell(f"You are after: {title}.", "your goals") for title in _safely(own_goals, [])[:2]],
            "pending": [decide.Tell(row, "your own records") for row in _safely(asked_after, [])[:2]]}


def _key(kind: str, text: str) -> str:
    return f"{kind}:{hashlib.sha256(text.encode()).hexdigest()[:24]}"


def _mentions(character_id: str, person_id: str, mind, text: str, records: dict, cut_off, throwback) -> list:
    """What she could bring up herself, the weightiest first."""
    found = []
    if view := _safely(lambda: her_say.choose(character_id, person_id, text,
                                              hurried=time_budget.current.get() is not None), None):
        found.append((f"view:{view.key}", view.plain))
    found += [(f"{TOLD}{what}", f"You kept this to tell him, about {what}: {fact}")
              for what, fact in _safely(lambda: musing.to_tell(character_id, not local_mark.cloud()), [])[:1]]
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


def _reported(orchestrator, caller, args: dict, result: str) -> list:
    """The search she was let do, turned into the report he asked for, and filed where he said (#193)."""
    local = caller.him and not orchestrator.leaves_machine
    if "into" not in args:
        return [("search_files", args, "ran", _safely(lambda: report.build(args["text"], local), result))]
    if not local or (refused := operator_stop.refusal()):
        return [("search_files", args, "ran", result)]
    done, text = report.filed(args["text"], args["into"], local)
    said = (f"Written: {done['path']} (change {done['change']}; it can be undone)." if done["ok"]
            else f"Error: not written: {done['error']}.")
    name = os.path.basename(done["path"]) if done["ok"] else "the report"
    return [("search_files", args, "ran", text),
            ("write_new_file", {"name": name}, "ran" if done["ok"] else "failed", said)]


async def _hands(orchestrator, caller, answer, world, kept: str) -> list:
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
        state, result = await orchestrator.do(tool, {k: v for k, v in args.items() if k not in _OF_REPORT},
                                              his_eyes=tool in _for_him(orchestrator, caller))
        if state == "failed" and not caller.him:
            result = ""  # an error's insides are for him
        done = [(tool, args, state, str(result))]
        if state == "ran" and "report" in args:
            done = _reported(orchestrator, caller, args, str(result))
        results += done
        if (then := decide.follow(answer, tool, args, result, world)) and then[0] in caller.tools:
            answer.deeds.append(then)
            queue.append(then)
    return results


def _mind_of(agent, character_id: str):
    mind = getattr(getattr(agent, "soul", None), "mental_state", None)
    return mind if mind is not None and mind.personality() is not None else word.mind_of(character_id)


def _world(character_id: str, caller, mind, text: str, heard: list, cut_off, ended: list, answers: list,
           **known) -> decide.World:
    """All her mind may read. Her life with him, his records and his news only when it is him."""
    about = next((h.about for h in heard if h.about), "")
    records = _records(character_id, caller, mind, text, about, any(h.kind == "opinion asked" for h in heard))
    world = decide.World(
        text=text, day=datetime.fromtimestamp(conversation.now()).date().isoformat(), records=records,
        orders_today=sum(map(orders.given, known["earlier"])), taste=_taste(character_id, mind, not caller.him),
        character=character_id, **known)
    if caller.him:
        world.news = tuple(decide.Tell(f"The {job['worker']} job you started has ended: {job['state']}.",
                                       NEWS) for job in ended)
        world.news += tuple(decide.Tell(f"You found out for his goal \"{title}\": {answer}.", NEWS)
                            for _key, title, answer in answers)
        world.mentions = tuple(_mentions(character_id, caller.person_id, mind, text, records, cut_off,
                                         _throwback(character_id, heard, text, world.hurting)))
        world.said_today, world.remembers = _said_today(character_id), _remembers(records['goals'])
        world.which = keep.which_to_ask
    return world


async def _talked(agent, orchestrator, client, text: str, caller, said_before: str) -> str:
    character_id, local, person_id = orchestrator.character_id, orchestrator.local_data_allowed, caller.person_id
    hurting = _safely(lambda: pain.said(text) or pain.still(character_id, person_id, local_model=local), False)
    kept = asked.write_down()
    hearing.hear(agent, person_id, text)
    mind = _mind_of(agent, character_id)
    known, required, risk = _lists(orchestrator, caller, text)
    voice = _model(orchestrator, client)
    # A translation may point at a request, not award a memory emotional weight.
    ruled = ears.by_rule(text.strip(), known)
    heard = who.heard_by(caller, await ears.hear(text, known, voice, ruled=ruled))
    witnessed = heard if ruled[1] else who.heard_by(caller, ruled[0]) or [ears.Heard('other')]
    turns, earlier = _today(character_id, person_id, local)
    ended = _safely(jobs.untold, [])[:NEWS_MOST] if caller.him else []
    answers = _safely(lambda: found.untold(character_id, not local_mark.cloud()), [])[:NEWS_MOST] if caller.him else []
    cut_off = None if caller.public else conversation.take_checkpoint(character_id, person_id, local_model=local)
    world = _world(character_id, caller, mind, text, heard, cut_off, ended, answers,
                   hurting=hurting, required=required, risk=risk, earlier=earlier)
    answer = decide.answer(mind, heard, world)
    who.may_tell(caller, answer)
    orchestrator.understood = bool(answer.deeds or answer.wanted or answer.asks) or answer.kind not in NOT_UNDERSTOOD
    orchestrator.lost = bool(voice and voice.failed) and not orchestrator.understood
    reply, results = "", []
    try:
        results = await _hands(orchestrator, caller, answer, world, kept)
        if refused := operator_stop.refusal():
            orchestrator._keep_place(person_id, text)
            return refused
        orchestrator.exchange = {"heard": [asdict(entry) for entry in witnessed],
                                 "take": answer.take if witnessed == heard else '',
                                 "stance": answer.stance, "deeds": [
                                     (tool, args, state, "" if tool in decide.RULES["shown"] else result)
                                     for tool, args, state, result in results]}
        talk = sheet.Talk(text, character_id, () if caller.public else tuple(turns), said_before,
                          other=not caller.owner, public=caller.public)
        reply = await speak.say(sheet.of(answer, results, mind, talk), voice, answer, results, text, world.day)
        orchestrator.derived_reply = any(t.source in ('my reasoning', 'unsettled evidence') for t in answer.tells)
        orchestrator.under = speak.under(results) if caller.him and reply else ""
        reply = _voice_down(orchestrator, client, voice, reply)
    finally:
        if reply and not answer.hurting:
            _safely(lambda: jobs.told(ended), None)
            _safely(lambda: found.told(character_id, [key for key, _, _ in answers]), None)
        brought = [key for key, _ in answer.mentions] if reply else []
        if cut_off and not any(key.startswith("unfinished") for key in brought):
            orchestrator._offer_again(person_id, cut_off)
        for key in brought:
            if key.startswith(TOLD):
                _safely(lambda: musing.told(character_id, key.removeprefix(TOLD)), None)
            _safely(lambda: her_say.said(character_id, key.removeprefix("view:")), None)
    return reply


def _voice_down(orchestrator, client, voice, line: str) -> str:
    """Her line names a cloud voice that cannot be reached, once for each time it goes."""
    failed = voice.failed[0] if voice and voice.failed else ""
    if not failed:
        if orchestrator._model_calls:
            orchestrator.voice_gone = False
        return line
    unreached = "Failed to connect" in failed or "timed out" in failed
    cloud, told = getattr(client, "route", "") == "cloud", getattr(orchestrator, "voice_gone", False)
    if not line or not unreached or not cloud or told:
        return line
    orchestrator.voice_gone = True
    return f"{line} {speak.RULES['offline_voice']}"


def _with_rows(orchestrator, line: str) -> str:
    """Her line with what was found printed under it. Only the line is kept and spoken: the rows can hold
    what never leaves this computer. `aloud` is what a voice reads instead of the whole."""
    if not orchestrator.under:
        return line
    orchestrator.aloud = f"{line} {speak.RULES['on_screen'] % len(orchestrator.under.splitlines())}"
    return f"{line}\n{orchestrator.under}"


async def answer(agent, orchestrator, client, text: str, context: str = "", said_before: str = "",
                 public: bool = False) -> str:
    """Her reply to whoever the application bound; "" when she says nothing. `public`: others can read it."""
    text = str(text)
    orchestrator.understood = orchestrator.lost = False
    orchestrator.exchange = orchestrator.aloud = None
    orchestrator.under = ""
    with orchestrator.attended(text) as person_id:
        seen = (getattr(context, local_mark.FIELD, False) is True
                or bool(said_before) and orchestrator.local_data_allowed)
        with character_scope(orchestrator.character_id, person_id), \
                local_mark.scope(orchestrator.local_data_allowed, seen) as scope:
            if refused := operator_stop.refusal():
                return refused
            caller = who.speaker(person_id, orchestrator._permitted_tools(), public)
            try:
                reply = await _talked(agent, orchestrator, client, text, caller,
                                      said_before if caller.him else "")
            except asyncio.CancelledError:
                orchestrator._keep_place(person_id, text)
                raise
            finally:
                orchestrator.read_local_only = scope.marked
            if reply and orchestrator._named:
                reply = "\n".join([reply, *(f"(Named before starting: {n})" for n in orchestrator._named.values())])
            if reply and not orchestrator.lost:
                # A derived answer might not quote its sources and so evade their erasure.
                logged = '[reasoned from memory]' if orchestrator.derived_reply else reply
                orchestrator._remember_turn(person_id, text, logged)
                orchestrator.read_local_only = scope.marked
            if orchestrator.exchange:
                _keep_after(_mind_of(agent, orchestrator.character_id), text, reply, orchestrator.exchange,
                            scope.marked)
            return _with_rows(orchestrator, reply)
