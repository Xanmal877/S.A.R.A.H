"""Today's code against the state root in SARAH_STATE_DIR. Run by tests/test_old_states.py
in its own process, so HOME, the state root and module constants are all the throwaway ones.

    probe_state.py load EXPECTED [--ran]   every store loads and holds what EXPECTED lists
    probe_state.py start           the daemon's start sequence, fake model, a few ticks
    probe_state.py use             add a fact and a goal, as use after an upgrade would"""
import asyncio
import json
import socket
import sys
import types
from unittest import mock

WHO, PERSON, ALL = "sarah", "local:operator", 10 ** 6
DECISION = json.dumps({"action": "none", "thought": "A made-up quiet moment."})


def _refuse(*args, **kwargs):
    raise OSError("no network in a state probe")


def facts(want):
    from modules.memory.semantic_memory import SemanticMemoryStore
    rows = SemanticMemoryStore(WHO).retrieve(active_only=False, limit=ALL, max_limit=ALL, strict=True)
    found = {(r["topic"], r["value"], r["status"], r.get("source_kind")) for r in rows}
    return [f"fact {row}" for row in want if tuple(row) not in found]


def forgotten_facts(want):
    from modules.memory.semantic_memory import SemanticMemoryStore
    path = SemanticMemoryStore(WHO).storage_path
    import sqlite3
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT value FROM facts WHERE status='forgotten'").fetchall()
    return [] if rows == [("",)] * want else [f"forgotten facts: {rows}"]


def episodes(want):
    from modules.memory.episodic_memory import EpisodicMemoryStore
    rows = EpisodicMemoryStore(WHO).retrieve(limit=ALL, max_limit=ALL, strict=True)
    return [f"episode {text}" for text in want if text not in {r["content"] for r in rows}]


def profile(want):
    from modules.soul.person_profiles.person_profile import PersonProfileStore
    store = PersonProfileStore(WHO)
    got = store.get_profile(want["person"]) or {}
    text = json.dumps(got)
    problems = [f"profile {want[key]}" for key in ("name", "note") if want[key] not in text]
    for name, value in (("tone", store.get_preference), ("photos", store.get_consent_boundary)):
        if want[name] not in json.dumps(value(want["person"], name)):
            problems.append(f"profile {name}")
    return problems


def goals(want):
    from modules.soul.goals.goals import GoalStore
    found = {g["title"]: g["status"] for g in GoalStore(WHO).to_dict()["goals"].values()}
    return [f"goal {t}: {found.get(t)}" for t, status in want.items() if found.get(t) != status]


def commitment(want):
    from modules.soul.goals.commitment import read_state
    from modules.soul.goals.goals import GoalStore
    state = read_state(WHO)
    title = (GoalStore(WHO).get_goal(state["current"]) or {}).get("title")
    got = {"rounds": state["rounds"], "current_title": title}
    return [] if got == want else [f"commitment {got}"]


def proposals(want):
    from modules.soul.action_proposals.action_proposals import ActionProposalStore
    store = ActionProposalStore(WHO)
    found = {p["rationale"]: p["status"] for p in store.to_dict()["proposals"].values()}
    cut = [p["rationale"] for p in store.list_interrupted()]
    problems = [f"proposal {r}: {found.get(r)}" for r, s in want.items() if found.get(r) != s]
    return problems if "interrupted" in cut else problems + ["the interrupted run is not listed"]


def reflections(want):
    from modules.soul.reflection_log.reflection_log import ReflectionLogStore
    found = {e["content"] for e in ReflectionLogStore(WHO).to_dict()["entries"]}
    return [f"reflection {text}" for text in want if text not in found]


def identity(want):
    from modules.soul.identity_state.identity_state import IdentityState
    got = IdentityState(character_id=WHO).to_dict()
    found = {"opinions": {topic: row["opinion"] for topic, row in got["opinions"].items()},
             "interests": got["interests"], "dislikes": got["dislikes"],
             "relationship_notes": [row["note"] for row in got["relationship_notes"]],
             "goals": [row["goal"] for row in got["goals"]]}
    return [f"identity {key}: {found[key]}" for key, value in want.items() if found[key] != value]


def needs(want):
    from agents.sarah import SarahAgent
    got = SarahAgent().soul.mental_state.needs
    return [f"need {name}" for name, value in want.items() if abs(getattr(got, name) - value) > 1e-6]


def saved_memory(want):
    from modules.memory.json_file_store import load_json
    from modules.memory.persistent_memory import PersistentMemory
    got = load_json(PersistentMemory(character_id=WHO).storage_path, {})
    return [f"memory {key}" for key, value in want.items() if value not in json.dumps(got.get(key))]


def changes(want):
    from modules.memory.change_history import ChangeHistory
    from modules.memory.json_file_store import load_json
    got = load_json(ChangeHistory(character_id=WHO).history_path, [])
    return [f"change {text}" for text in want if text not in {row["request"] for row in got}]


def conversation(want):
    from modules.memory import conversation as talk
    from modules.memory.json_file_store import _read_json
    data = talk._checked(_read_json(talk._path(WHO), talk._empty()))
    got = [[turn["user"], turn["reply"]] for turn in data["people"].get(PERSON, [])]
    return [] if got[:len(want)] == want else [f"conversation {got}"]


def screen_grant_until(want):
    from modules.perception import screen_grant
    until = screen_grant.expires_at()
    got = until and until.isoformat(timespec="seconds")
    return [] if got == want else [f"screen grant {got}"]


def hive_config(want):
    from modules.hive.config import load_config
    got = load_config()
    return [f"hive config {key}" for key, value in want.items() if got.get(key) != value]


def stop_reason(want):
    from modules import operator_stop
    got = (operator_stop.current() or {}).get("reason")
    return [] if got == want else [f"operator stop {got}"]


def inbox(want):
    from modules.inbox import store
    got = [item["text"] for item in store.items(WHO, PERSON)]
    return [f"inbox {text}" for text in want if text not in got]


def quiet(want):
    from modules import quiet_hours
    got = [[p["from"], p["to"]] for p in quiet_hours.load()["periods"]]
    return [] if got == want else [f"quiet hours {got}"]


def usage(want):
    from modules import usage as counts
    days = counts.read()["days"].values()
    requests = sum(row["requests"] for day in days for row in day.values())
    ok = counts.limits() == want["limits"] and requests >= want["requests"]
    return [] if ok else [f"usage {counts.limits()} {requests}"]


def growth(want):
    from modules.soul import personality_growth
    got = [row["why"] for row in personality_growth.read(WHO)["history"]]
    return [f"growth {why}" for why in want if why not in got]


def world_seconds(want):
    from modules.inner_world import store
    got = (store.saved(WHO) or {}).get("world_seconds")
    return [] if got == want else [f"inner world at {got}"]


def lesson_tools(want):
    from modules.soul.experience import lessons
    got = [row["tool"] for row in lessons.read(WHO)["subjects"]]
    return [f"lesson {tool}" for tool in want if tool not in got]


def held(want):
    from modules.memory.json_file_store import _read_json
    from modules.system import notifications
    got = _read_json(notifications._held_path(), notifications._empty())["held"]
    return [f"held notice {title}" for title in want if title not in [e["title"] for e in got]]


def excluded_apps(want):
    from modules.perception import screen_exclusions
    got = screen_exclusions.operator_lists()[0]
    return [f"excluded app {app}" for app in want if app not in got]


def auto_backup_enabled(want):
    from modules import auto_backup
    got = auto_backup.settings().get("enabled")
    return [] if got == want else [f"automatic backup enabled: {got}"]


def shared_folders(want):
    # The made-up folder itself is gone, so the list is read as saved.
    from modules.files import shared
    got = [row["path"] for row in json.loads(shared._list_path().read_text())["folders"]]
    return [f"shared folder {path}" for path in want if path not in got]


def prompt(expected):
    from agents.sarah import SarahAgent
    from modules.context import assemble_autonomous_context
    text = assemble_autonomous_context(SarahAgent(), local_model=True,
                                       request="favourite tea and tide tables")
    wanted = ["tide tables"] + (["green tea"] if "facts" in expected else [])
    return [f"not in her prompt: {word}" for word in wanted if word not in text]


# "files" and "made_at" describe the archive; the test reads them itself.
CHECKS = (facts, forgotten_facts, episodes, profile, goals, commitment, proposals, reflections, identity,
          needs, saved_memory, changes, conversation, screen_grant_until, hive_config, stop_reason,
          inbox, quiet, usage, growth, world_seconds, lesson_tools, held, excluded_apps,
          auto_backup_enabled, shared_folders)


RUNNING_MOVES = {"needs", "commitment", "world_seconds"}


def load(path, ran=False):
    """`ran`: she has lived a few ticks, so what moves by itself is not compared."""
    from modules import restore_drill
    with open(path) as stream:
        expected = json.load(stream)
    unknown = set(expected) - {check.__name__ for check in CHECKS} - {"files", "made_at"}
    problems = [f"no check for {key}" for key in unknown]
    if restore_drill.main():
        problems.append("a store warned, failed or set a file aside (see the report above)")
    for check in CHECKS:
        if check.__name__ in expected and not (ran and check.__name__ in RUNNING_MOVES):
            problems += check(expected[check.__name__])
    return problems + prompt(expected)


async def _run_daemon(ticks=2):
    """main.py's sequence, without sockets, the screen, a model or deletion by age."""
    import main  # registers the tool layer, as the daemon does
    from agents import baseAgent
    agent = main.SarahAgent()
    agent._start_llm_server = agent._start_hive = agent._start_avatar_bridge = mock.AsyncMock()
    think, count = agent.stateMachine.StateMachineLogic, []

    async def tick():
        await think()
        count.append(1)
        if len(count) >= ticks:
            raise asyncio.CancelledError

    agent.stateMachine.StateMachineLogic = tick
    # The loop counts ticks, not time: the second between two of them tests nothing.
    quick = types.SimpleNamespace(**{**vars(asyncio), "sleep": lambda _seconds: asyncio.sleep(0.05)})
    with mock.patch.object(baseAgent, "asyncio", quick), \
            mock.patch.object(baseAgent, "MENTAL_STATE_SAVE_INTERVAL_S", 1):
        try:
            await agent.Run()
        except asyncio.CancelledError:
            pass
    return len(count)


def start():
    from modules.memory.json_file_store import daemon_lock
    with mock.patch("modules.llmClient.LLMClient._send", return_value=DECISION), \
            mock.patch("modules.llmClient.LLMClient._send_vision", return_value=""), \
            mock.patch("modules.perception.screen_grant.active", return_value=False), \
            mock.patch("modules.retention.Retention.poll"), daemon_lock():
        ticks = asyncio.run(_run_daemon())
    return [] if ticks == 2 else [f"the daemon ticked {ticks} times"]


def use():
    """Something new that only the upgraded Sarah knows."""
    from modules.memory.semantic_memory import SemanticMemoryStore
    from modules.soul.goals.goals import GoalStore
    SemanticMemoryStore(WHO).add_fact("after_upgrade", "a made-up new thing", source_kind="user_stated")
    GoalStore(WHO).create_goal("Made after the upgrade", rationale="made up")
    return []


def main_probe():
    socket.socket.connect = socket.socket.connect_ex = _refuse
    mode = sys.argv[1]
    if mode == "load":
        problems = load(sys.argv[2], ran="--ran" in sys.argv)
    else:
        problems = {"start": start, "use": use}[mode]()
    print("PROBLEMS " + json.dumps(problems))


if __name__ == "__main__":
    main_probe()
