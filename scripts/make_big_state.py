#!/usr/bin/env python3
"""Fill a throwaway state root with made-up data (#119): make_big_state.py DIR [--years 2].

DIR becomes the state root. It must be empty or absent, and is never the real one."""
import argparse
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import pwd
import random
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

WHO, PERSON = "sarah", "local:operator"
WORDS = ("garden tide lamp heron disk backup music kettle window train letter seed boat rain "
         "printer server battery recipe bicycle doctor invoice camera piano forest cable").split()
# (count at two years, count in the small state)
SIZES = {"episodes": (20_000, 20), "facts": (5_000, 10), "inbox": (1_000, 5), "goals": (500, 3),
         "proposals": (450, 3), "changes": (2_000, 3), "journal": (200, 3), "shifts": (500, 3),
         "usage_days": (60, 2), "audit_bytes": (62 * 1024 * 1024, 2_000), "lessons": (200, 2),
         "people": (50, 1), "turns": (20, 2)}


def refuse(root: Path) -> None:
    real = (Path(pwd.getpwuid(os.getuid()).pw_dir) / ".sarah").resolve()
    if root == real or real in root.parents or root in real.parents:
        raise SystemExit(f"refusing: {root} touches the real state root {real}")
    if root.exists() and any(root.iterdir()):
        raise SystemExit(f"refusing: {root} is not empty")


def sizes(years: float) -> dict:
    share = years / 2
    return {name: max(small, int(big * share)) for name, (big, small) in SIZES.items()}


def sentence(rng, words=12) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(words)).capitalize() + "."


def moment(rng, years, index, count) -> str:
    span = max(years, 0.02) * 365 * 86400
    back = span * (1 - (index + 1) / (count + 1)) + 60
    return (datetime.now() - timedelta(seconds=back)).isoformat(timespec="microseconds")


def episodes(rng, years, count):
    from modules.memory import episodic_memory as module

    rows = []
    for i in range(count):
        kind = rng.choice(("conversation", "task", "observation"))
        rows.append((moment(rng, years, i, count), WHO, rng.choice((PERSON, None)), kind,
                     f"{sentence(rng)} Episode {i}.", "cli", rng.random(), rng.random(), None, None,
                     rng.choice(("user_stated", "inferred", "tool_evidence"))))
    conn = module.EpisodicMemoryStore(WHO)._connect()
    with conn:
        conn.executemany(module._INSERT, rows)
    conn.close()


def facts(rng, years, count):
    """Every topic has two ended revisions, one retraction in ten, and a standing one."""
    from modules.memory import semantic_memory as module

    conn = module.SemanticMemoryStore(WHO)._connect()
    with conn:
        for i in range(count):
            topic, stamp = f"{rng.choice(WORDS)}_{i // 3}", moment(rng, years, i, count)
            status = "active" if i % 3 == 2 or i == count - 1 else "superseded"
            fact_id = conn.execute(module._INSERT, (
                WHO, None, topic, f"{sentence(rng, 8)} Revision {i}.", None, None, rng.random(),
                rng.random(), stamp, None, rng.choice(("user_stated", "inferred")))).lastrowid
            if status != "active":
                conn.execute("UPDATE facts SET status=?, superseded_at=? WHERE fact_id=?",
                             ("retracted" if i % 10 == 0 else status, stamp, fact_id))
    conn.close()


def inbox(rng, years, count):
    from modules.inbox import store

    items = []
    for i in range(count):
        stamp = moment(rng, years, i, count)[:19]
        due = (date.today() + timedelta(days=rng.randrange(-30, 60))).isoformat()
        items.append({"id": i + 1, "kind": rng.choice(store.KINDS), "text": f"{sentence(rng, 8)} {i}",
                      "project": rng.choice(("", "house")), "priority": rng.choice(store.PRIORITIES),
                      "due": rng.choice(("", due)), "next_step": "", "source": "operator",
                      "state": "open" if i % 10 else "done", "created": stamp, "changed": stamp,
                      "history": [{"at": stamp, "by": "operator", "changes": {}}]})
    data = {"version": store.VERSION, "people": {PERSON: {"count": count, "items": items}}}
    store.write_json_atomic(store.path_for(WHO), data)


def goals(rng, years, count):
    from modules.soul.goals.goals import GoalStore

    store = GoalStore(WHO)
    saved = {}
    for i in range(count):
        entry = store._new_entry(f"{sentence(rng, 5)} {i}", "active" if i < 8 else "completed",
                                 rationale=sentence(rng), created_at=moment(rng, years, i, count))
        saved[entry["goal_id"]] = entry
    store._save(saved)


def proposals(rng, years, count):
    """Retention keeps 90 days of finished ones."""
    from modules.soul.action_proposals import action_proposals as module

    store = module.ActionProposalStore(WHO)
    for i in range(count):
        entry = module._new_proposal_entry("run_command", {"command": f"echo {i}"}, sentence(rng),
                                           sentence(rng), None, None, 10 ** 8)
        made = moment(rng, min(years, 0.24), i, count)
        entry.update(created_at=made, status="executed" if i > 4 else "proposed")
        if entry["status"] == "executed":
            entry.update(outcome=sentence(rng), outcome_recorded_at=made)
        store._proposals[entry["id"]] = entry
    store._save()


def journal(rng, years, count):
    from modules.soul.reflection_log import reflection_log as module

    entries = [{"id": f"reflection-{i:08x}", "recorded_at": moment(rng, years / 20, i, count),
                "kind": "autonomous", "content": sentence(rng, 120), "goal_id": None,
                "proposal_id": None, "outcome": None, "source": "autonomous_loop", "local": False,
                "tools": []} for i in range(count)]
    from modules.memory.json_file_store import write_json_atomic

    write_json_atomic(module.ReflectionLogStore(WHO).storage_path,
                      {"version": module.REFLECTION_LOG_VERSION, "entries": entries})


def shifts(rng, years, count):
    from modules.memory.json_file_store import write_json_atomic
    from modules.soul import personality_growth as module

    history = [{"id": i + 1, "at": moment(rng, years, i, count), "trait": rng.choice(module.TRAITS),
                "delta": 0.001, "why": sentence(rng), "source": f"made:{i}", "undone": False}
               for i in range(count)]
    write_json_atomic(module.path_of(WHO), {"version": 1, "frozen": False,
                                            "shifts": {"energy": 0.8}, "history": history})


def usage_days(rng, years, count):
    from modules.memory.json_file_store import state_root, write_json_atomic

    row = {"requests": 40, "input_tokens": 90_000, "output_tokens": 9_000,
           "estimated_input_tokens": 80_000, "seconds": 120.5, "failures": {"other": 1}}
    days = {(date.today() - timedelta(days=i)).isoformat():
            {f"ollama:cloud|made-up|{purpose}": row for purpose in ("chat", "autonomous")}
            for i in range(count)}
    write_json_atomic(state_root() / "usage.json", {"days": days, "pauses": {}})


def _audit_file(stream, audit_log, last, limit):
    size = 0
    while size < limit:
        number = last["number"] + 1 if last else 1
        record = {"number": number, "time": "2026-01-01T00:00:00-07:00", "actor": "runtime",
                  "event": "tool.run", "subject": "check_disk_space", "result": "ok",
                  "previous": last["hash"] if last else ""}
        record["hash"] = audit_log._digest(record)
        line = audit_log._encode(record) + b"\n"
        stream.write(line)
        size, last = size + len(line), record
    return last


def audit_bytes(rng, years, count):
    """Full rotated files and a current one just under the limit."""
    from modules import audit_log
    from modules.memory.json_file_store import state_root

    root, last = state_root(), None
    while count > 0:
        part = min(count, audit_log.MAX_BYTES - 4096)
        path, first = root / audit_log.NAME, last["number"] + 1 if last else 1
        with open(path, "wb", opener=lambda name, flags: os.open(name, flags, 0o600)) as stream:
            last = _audit_file(stream, audit_log, last, part)
        count -= part
        if count > 0:
            os.rename(path, root / f"audit-{first}-{last['number']}.jsonl")


def changes(rng, years, count):
    from modules.memory.change_history import ChangeHistory
    from modules.memory.json_file_store import write_json_atomic
    from modules.memory.persistent_memory import PersistentMemory

    logs = [{"timestamp": moment(rng, years, i, count), "request": sentence(rng),
             "action": sentence(rng), "result": "ok", "files_changed": [], "backup_path": None}
            for i in range(count)]
    write_json_atomic(ChangeHistory(character_id=WHO).history_path, logs)
    write_json_atomic(PersistentMemory(character_id=WHO).storage_path,
                      {f"key_{i}": sentence(rng) for i in range(count // 4 + 1)})


def lessons(rng, years, count):
    from modules.memory.json_file_store import write_json_atomic
    from modules.soul.experience import lessons as module

    subjects = [{"tool": "start_service", "subject": f"made-{i}.service", "results": [
        {"at": moment(rng, years, j, 20), "verdict": module.RESULT_VERDICTS[0],
         "proposal": f"proposal-{j}", "difference": 0.1} for j in range(module.RESULT_LIMIT)]}
        for i in range(count)]
    write_json_atomic(module.path_of(WHO), {"version": 1, "subjects": subjects})


def people(rng, years, count):
    from modules.soul.identity_state.identity_state import IdentityState
    from modules.soul.person_profiles.person_profile import PersonProfileStore

    store, state = PersonProfileStore(WHO), IdentityState(character_id=WHO)
    store.upsert_profile(PERSON, "Test Person", source="operator")
    for i in range(count):
        store.upsert_profile(f"discord:{i}", f"Made Up {i}", source="operator")
        state.add_interest(f"{rng.choice(WORDS)} {i}")
        state.form_opinion(f"topic {i}", sentence(rng), "made up")


def turns(rng, years, count):
    from modules.memory.json_file_store import write_json_atomic
    from modules.memory import conversation

    now = time.time()
    said = [{"at": now - 60 * (count - i), "user": sentence(rng, 40), "reply": sentence(rng, 80),
             "local": False} for i in range(count)]
    write_json_atomic(conversation._path(WHO), {"version": 1, "people": {PERSON: said}})


def build(root, years: float) -> dict:
    """Fill `root` in this process; SARAH_STATE_DIR is put back afterwards."""
    root = Path(root).expanduser().resolve()
    refuse(root)
    before = os.environ.get("SARAH_STATE_DIR")
    os.environ["SARAH_STATE_DIR"] = str(root)
    try:
        from modules.memory.json_file_store import private_dirs

        private_dirs(root / "state" / WHO)
        rng, made = random.Random(119), sizes(years)
        for name, count in made.items():
            globals()[name](rng, years, count)
    finally:
        if before is None:
            del os.environ["SARAH_STATE_DIR"]
        else:
            os.environ["SARAH_STATE_DIR"] = before
    return made


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dir")
    parser.add_argument("--years", type=float, default=2)
    args = parser.parse_args()
    made = build(args.dir, args.years)
    print(json.dumps(made))


if __name__ == "__main__":
    main()
