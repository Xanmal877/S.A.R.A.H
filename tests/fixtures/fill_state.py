"""Fill a throwaway state root with made-up data, using the checkout on sys.path.

Run by make_states.py inside an old checkout. A store that version did not have is skipped;
a store it had must accept the data, or this fails. argv[1] receives what must survive."""
from datetime import datetime, timedelta
import importlib
import importlib.util
import inspect
import json
import os
from pathlib import Path
import sys
import time
from unittest import mock

WHO, PERSON = "sarah", "local:operator"
FAR = 10 ** 9  # seconds: a made-up proposal must not expire while it sits in a fixture

FACTS = [
    ("favourite_tea", "green tea", "user_stated"),
    ("disk_layout", "two made-up disks", "tool_evidence"),
    ("likely_hobby", "gardening", "inferred"),
    ("story_seed", "a lighthouse", "generated"),
]
EPISODES = [("conversation", "We planned a made-up picnic."), ("observation", "The test lamp blinked twice.")]
TURNS = [("Remember the word heron.", "I will remember heron."), ("What did I say?", "You said heron.")]


class Tomorrow(datetime):
    """The clock a day on, for one call: proposals cannot be made to lapse in a second."""

    @classmethod
    def now(cls, tz=None):
        return datetime.now(tz) + timedelta(days=1)


def has(module):
    try:
        return importlib.util.find_spec(module) is not None
    except ModuleNotFoundError:
        return False


def load(module):
    return importlib.import_module(module)


def call(function, *args, **kwargs):
    """Pass only the keywords this version's signature knows."""
    known = inspect.signature(function).parameters
    open_ended = any(p.kind is p.VAR_KEYWORD for p in known.values())
    return function(*args, **{k: v for k, v in kwargs.items() if open_ended or k in known})


def mental_state(kept):
    soul = call(load("modules.soul.soul").Soul, character_id=WHO)
    needs = soul.mental_state.needs
    needs.hunger, needs.morale, needs.loneliness = 0.31, 0.82, 0.17
    load("modules.soul.persistence").save_mental_state(soul.mental_state, WHO)
    kept["needs"] = {"hunger": 0.31, "morale": 0.82, "loneliness": 0.17}


def identity(kept):
    state = load("modules.soul.identity_state.identity_state").IdentityState(character_id=WHO)
    state.form_opinion("rain", "good for thinking", "made-up reason")
    state.add_interest("tide tables")
    state.add_dislike("flickering lamps")
    state.add_relationship_note("The operator likes short answers.")
    state.add_goal("Learn the made-up tide tables")
    kept["identity"] = {"opinions": {"rain": "good for thinking"}, "interests": ["tide tables"],
                        "dislikes": ["flickering lamps"],
                        "relationship_notes": ["The operator likes short answers."],
                        "goals": ["Learn the made-up tide tables"]}


def saved_memory(kept):
    if not has("modules.memory.persistent_memory"):
        return
    memory = load("modules.memory.persistent_memory").PersistentMemory
    history = load("modules.memory.change_history").ChangeHistory
    scoped = "character_id" in inspect.signature(memory.__init__).parameters
    call(memory, character_id=WHO).store("made_up_key", "made-up value")
    call(history, character_id=WHO).record("tidy the made-up shelf", "tidied", "ok")
    base = f"state/{WHO}/" if scoped else ""
    kept["files"] = [base + "memory.json", base + "history.json"]
    kept["saved_memory"] = {"made_up_key": "made-up value"} if scoped else {}
    kept["changes"] = ["tidy the made-up shelf"] if scoped else []


def facts(kept):
    if not has("modules.memory.semantic_memory"):
        return
    store = load("modules.memory.semantic_memory").SemanticMemoryStore(WHO)
    sourced = "source_kind" in inspect.signature(getattr(store, "assert_fact", store.add_fact)).parameters
    for topic, value, kind in FACTS:
        call(store.add_fact, topic, value, **({"source_kind": kind} if sourced else {}))
    store.add_fact("editor", "made-up editor one")
    store.add_fact("editor", "made-up editor two")
    # A version without source kinds wrote none ("unknown" today); a later one defaulted to inferred.
    plain = "inferred" if sourced else "unknown"
    kept["facts"] = [[t, v, "active", k if sourced else plain] for t, v, k in FACTS]
    kept["facts"] += [["editor", "made-up editor two", "active", plain],
                      ["editor", "made-up editor one", "superseded", plain]]
    changed_facts(store, sourced, kept)


def changed_facts(store, sourced, kept):
    if hasattr(store, "retract_fact"):
        wrong = store.add_fact("pet", "a made-up newt")
        store.retract_fact(wrong, "it was made up", "operator")
        kept["facts"].append(["pet", "a made-up newt", "retracted", "inferred" if sourced else "unknown"])
    if hasattr(store, "forget_fact"):
        gone = store.add_fact("secret_word", "must not return")
        store.forget_fact(gone, "asked to forget")
        kept["forgotten_facts"] = 1
    if sourced and "keep_stated" in inspect.signature(store.assert_fact).parameters:
        store.assert_fact("favourite_tea", "black tea", source_kind="inferred", keep_stated=True)
        kept["facts"].append(["favourite_tea", "black tea", "hypothesis", "inferred"])


def episodes(kept):
    if not has("modules.memory.episodic_memory"):
        return
    store = load("modules.memory.episodic_memory").EpisodicMemoryStore(WHO)
    for kind, content in EPISODES:
        assert call(store.record, kind, content, person_id=PERSON, source_kind="user_stated")
    kept["episodes"] = [content for _, content in EPISODES]


def profiles(kept):
    if not has("modules.soul.person_profiles"):
        return
    store = load("modules.soul.person_profiles.person_profile").PersonProfileStore(WHO)
    store.upsert_profile(PERSON, "Test Person", source="operator")
    store.add_relationship_note(PERSON, "Met in a made-up test.", source="operator")
    store.set_preference(PERSON, "tone", "plain", source="operator")
    store.set_consent_boundary(PERSON, "photos", "never", source="operator")
    kept["profile"] = {"person": PERSON, "name": "Test Person", "tone": "plain", "photos": "never",
                       "note": "Met in a made-up test."}


def goals(kept):
    if not has("modules.soul.goals.goals"):
        return
    store = load("modules.soul.goals.goals").GoalStore(WHO)
    made = {title: store.create_goal(title, rationale="made up") for title in
            ("Sort the test shells", "Count the test gulls", "Mend the test net",
             "Paint the test boat", "Sell the test boat")}
    store.activate_goal(made["Count the test gulls"])
    store.mark_blocked(made["Mend the test net"], "no made-up thread")
    store.complete_goal(made["Paint the test boat"], "painted")
    store.abandon_goal(made["Sell the test boat"], "kept it")
    kept["goals"] = dict(zip(made, ["proposed", "active", "blocked", "completed", "abandoned"]))
    commitment(made["Count the test gulls"], kept)


def commitment(goal_id, kept):
    if not has("modules.soul.goals.commitment"):
        return
    with load("modules.soul.goals.commitment").edit_state(WHO) as state:
        state.update(current=goal_id, rounds=2, focus=goal_id)
    kept["commitment"] = {"rounds": 2, "current_title": "Count the test gulls"}


def proposals(kept):
    if not has("modules.soul.action_proposals.action_proposals"):
        return
    module = load("modules.soul.action_proposals.action_proposals")
    store = module.ActionProposalStore(WHO)

    def make(name, ttl=FAR):
        return store.propose("run_command", {"command": f"echo {name}"}, rationale=name, ttl_seconds=ttl)

    make("waiting")
    store.approve(make("approved"))
    store.reject(make("rejected"), decision="not now")
    run_out(store, make, ("executed", True), ("failed", False))
    checked_run(store)
    lapsed = make("expired", ttl=1)
    store.approve(cut := make("interrupted"))
    store.validate_and_consume(cut, "run_command", {"command": "echo interrupted"})
    with mock.patch.object(module, "datetime", Tomorrow):
        store.approve(lapsed)  # too late, which also marks it expired
    assert store.to_dict()["proposals"][lapsed]["status"] == "expired"
    store.approve(make("saved after the expiry"))
    kept["proposals"] = {"waiting": "proposed", "approved": "approved", "rejected": "rejected",
                         "executed": "executed", "failed": "failed", "expired": "expired",
                         "interrupted": "executed", "checked": "failed"}


def checked_run(store):
    """A run with an effect check, so that the versions which learn lessons write one."""
    args = {"service": "made-up.service"}
    proposal = store.propose("start_service", args, rationale="checked", ttl_seconds=FAR)
    store.approve(proposal)
    store.validate_and_consume(proposal, "start_service", args)
    entry = store.record_outcome(proposal, "it did not start", False)
    if has("modules.soul.experience.lessons"):
        load("modules.soul.experience.lessons").record(entry, WHO)


def run_out(store, make, *runs):
    for name, success in runs:
        store.approve(proposal := make(name))
        store.validate_and_consume(proposal, "run_command", {"command": f"echo {name}"})
        entry = store.record_outcome(proposal, f"made-up {name} result", success)
        if has("modules.soul.experience.lessons"):
            load("modules.soul.experience.lessons").record(entry, WHO)


def reflections(kept):
    if not has("modules.soul.reflection_log.reflection_log"):
        return
    module = load("modules.soul.reflection_log.reflection_log")
    store = module.ReflectionLogStore(WHO)
    texts = []
    for name in ("ENTRY_AUTONOMOUS", "ENTRY_OUTCOME", "ENTRY_DECISION"):
        if kind := getattr(module, name, None):
            texts.append(f"Made-up {kind} thought about gulls.")
            assert call(store.append, kind=kind, content=texts[-1], local=True) > 0
    kept["reflections"] = texts


def conversation(kept):
    if not has("modules.memory.conversation"):
        return
    record = load("modules.memory.conversation").record_turn
    for user, reply in TURNS:
        call(record, WHO, PERSON, user, reply, local=True)
    kept["conversation"] = [list(turn) for turn in TURNS]


def screen_grant(kept):
    if not has("modules.perception.screen_grant"):
        return
    module = load("modules.perception.screen_grant")
    module._tell = lambda text: None  # no desktop notification from a fixture run
    kept["screen_grant_until"] = module.grant(24).isoformat(timespec="seconds")


def hive_config(kept):
    if not has("modules.hive.config"):
        return
    path = Path(load("modules.hive.config").CONFIG_PATH)
    assert path.is_relative_to(os.environ["HOME"]), path
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    made = {"node_name": "made-up-node", "port": 8765, "role": "peer"}
    path.write_text(json.dumps(made, indent=2))
    kept["hive_config"] = made


def operator_lists(kept):
    """Small root files: what is held back, excluded, shared or switched off."""
    if has("modules.system.notifications"):
        notices = load("modules.system.notifications")
        if hasattr(notices, "_hold"):
            notices._hold("Made-up notice", "held for later")
            kept["held"] = ["Made-up notice"]
    if has("modules.perception.screen_exclusions"):
        load("modules.perception.screen_exclusions").exclude("made-up-bank")
        kept["excluded_apps"] = ["made-up-bank"]
    if has("modules.auto_backup"):
        load("modules.auto_backup").change(enabled=False)
        kept["auto_backup_enabled"] = False
    if has("modules.files.shared"):
        folder = Path(os.environ["HOME"], "made-up-shared")
        folder.mkdir()
        kept["shared_folders"] = [str(load("modules.files.shared").share(str(folder)))]


def operator_stop(kept):
    if not has("modules.operator_stop"):
        return
    load("modules.operator_stop").stop("made-up stop for the fixture")
    kept["stop_reason"] = "made-up stop for the fixture"


def inbox(kept):
    if not has("modules.inbox.store"):
        return
    load("modules.inbox.store").add(WHO, PERSON, "Buy made-up rope", source="operator")
    kept["inbox"] = ["Buy made-up rope"]


def quiet_and_usage(kept):
    if has("modules.quiet_hours"):
        load("modules.quiet_hours").add("mon", "22:00", "07:00")
        kept["quiet"] = [["22:00", "07:00"]]
    if has("modules.usage"):
        usage = load("modules.usage")
        usage.set_limits({"all_requests": 500})
        client = type("Client", (), {"api_type": "ollama", "route": "local", "model": "made-up:1b"})()
        usage.metered(usage.Call(client, "made up " * 10, "chat"), lambda: "ok", lambda reply: None)
        kept["usage"] = {"limits": {"all_requests": 500}, "requests": 1}


def growth_and_world(kept):
    if has("modules.soul.personality_growth"):
        growth = load("modules.soul.personality_growth")
        growth.experience(WHO, {"mind": 1}, "made-up experience", "fixture:1")
        kept["growth"] = [row["why"] for row in growth.read(WHO)["history"]]
    if has("modules.inner_world.store"):
        store = load("modules.inner_world.store")
        state = store.load_state(WHO, load("modules.inner_world.home").load_home())
        state["world_seconds"] = 1234.0
        store.save_state(WHO, state)
        kept["world_seconds"] = 1234.0


# The operator stop is last: several writers refuse to work while it is set.
STEPS = (mental_state, identity, saved_memory, facts, episodes, profiles, goals, proposals, reflections,
         conversation, screen_grant, hive_config, inbox, quiet_and_usage, growth_and_world,
         operator_lists, operator_stop)


def main():
    sys.path.insert(0, os.getcwd())
    kept = {"made_at": time.time()}
    for step in STEPS:
        step(kept)
    if has("modules.soul.experience.lessons"):
        kept["lesson_tools"] = ["start_service"]
    Path(sys.argv[1]).write_text(json.dumps(kept, indent=2) + "\n")


if __name__ == "__main__":
    main()
