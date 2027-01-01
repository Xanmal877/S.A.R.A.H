"""She chooses what she remembers, by rule (#191): thirty scripted days, no model anywhere."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.context import character_scope
from modules.memory import local_mark
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import _clear_semantic_store_cache, get_semantic_store
from modules.mind import keep
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, _clear_identity_state_cache
from modules.soul.person_profiles import _clear_person_profile_store_cache, get_person_profile_store

ROOT = Path(__file__).resolve().parents[1]
TALKS = json.loads((ROOT / "tests" / "fixtures" / "thirty_days.json").read_text(encoding="utf-8"))
START = datetime(2026, 12, 1)
AFTER = START + timedelta(days=31)
CLEARS = (_clear_episodic_store_cache, _clear_semantic_store_cache, _clear_identity_state_cache,
          _clear_person_profile_store_cache)


def when(row) -> float:
    return (START + timedelta(days=row["day"] - 1, hours=row["hour"], minutes=row["minute"])).timestamp()


def exchange(row) -> dict:
    return {"text": row["text"], "heard": [{"kind": kind} for kind in row["kinds"]], "time": when(row),
            "take": row.get("take", ""), "stance": row.get("stance", ""), "deeds": row.get("deeds", []),
            "local_only": row.get("local_only", False), "person": row.get("person", OWNER_PERSON_ID)}


def live() -> list:
    """Thirty days, each night's joining included. [(talk, what she kept)]."""
    kept, day = [], 1
    for row in TALKS:
        if row["day"] != day:
            day = row["day"]
            keep.consolidate("sarah", START + timedelta(days=day - 1))
        kept.append((row, keep.after(exchange(row))))
    keep.consolidate("sarah", AFTER)
    return kept


def held() -> dict:
    episodes = keep.moments(get_episodic_store("sarah"))
    facts = get_semantic_store("sarah").retrieve(active_only=False, limit=999, max_limit=999)
    people = get_person_profile_store("sarah").to_dict()["people"]
    return {
        "moments": [(e["recorded_at"][:16], e["content"], e["source"], e["metadata"]["score"],
                     bool(e.get("local_only"))) for e in episodes],
        "facts": sorted((f["topic"], f["value"], f["status"], f["source_note"], f["person_id"]) for f in facts),
        "notes": sorted((n["id"], n["note"], n["source"]) for p in people.values() for n in p["relationship_notes"]),
        "people": sorted(people),
        "habits": people.get(OWNER_PERSON_ID, {}).get("habits", {}),
    }


def fresh(test) -> Path:
    temp = tempfile.TemporaryDirectory()
    test.addCleanup(temp.cleanup)
    env = patch.dict(os.environ, {"SARAH_STATE_DIR": temp.name})
    env.start()
    test.addCleanup(env.stop)
    for clear in CLEARS:
        clear()
        test.addCleanup(clear)
    return Path(temp.name)


def on_disk(root: Path) -> bytes:
    return b"".join(path.read_bytes() for path in root.rglob("*") if path.is_file())


def ctl(*argv) -> int:
    with patch("sys.argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        return sarah_ctl.main()


class ThirtyDays(unittest.TestCase):
    def setUp(self):
        self.root = fresh(self)
        self.kept = live()
        self.held = held()

    def test_the_days_are_full_enough_to_mean_something(self):
        self.assertGreaterEqual(len(TALKS), 120)
        self.assertEqual({row["day"] for row in TALKS}, set(range(1, 31)) - {12, 13, 14, 15, 23})
        self.assertGreater(len(self.held["moments"]), 15)

    def test_bounds_and_no_duplicates(self):
        days = {}
        for stamp, content, *_ in self.held["moments"]:
            days.setdefault(stamp[:10], []).append(content)
        for day, contents in days.items():
            self.assertLessEqual(len(contents), 6, day)
            self.assertEqual(len(contents), len(set(contents)), day)
        busy = days[(START + timedelta(days=19)).date().isoformat()]
        self.assertEqual(sum("shipped the release" in content for content in busy), 1)
        self.assertLessEqual(len(self.held["notes"]), 5)
        self.assertEqual(len(self.held["notes"]), len({number for number, *_ in self.held["notes"]}))
        questions = [f for f in self.held["facts"] if f[2] == "hypothesis"]
        self.assertTrue(1 <= len(questions) <= 5, questions)
        self.assertTrue(any("tomato" in value for _, value, *_ in questions), questions)

    def test_every_row_is_his_and_labelled(self):
        self.assertEqual(self.held["people"], [OWNER_PERSON_ID])
        everything = on_disk(self.root)
        for foreign in (b"lottery", b"useless machine", b"hunter2xyz", b"4111 1111"):
            self.assertNotIn(foreign, everything)
        for _, _, source, *_ in self.held["moments"]:
            self.assertIn(source, ("his words", "her own rule"))
        for _, _, status, note, person in self.held["facts"]:
            self.assertEqual(person, OWNER_PERSON_ID)
            self.assertEqual(note == "her own rule", status == "hypothesis")
        self.assertTrue(all(source == "her own rule" for *_, source in self.held["notes"]))
        stated = " ".join(value for _, value, status, *_ in self.held["facts"] if status == "active")
        for said in ("Biscuit", "Mesa", "peanuts", "Ana", "spicy"):
            self.assertIn(said, stated)

    def test_what_was_said_here_only_stays_here(self):
        with local_mark.scope(False):
            seen = get_episodic_store("sarah").retrieve(person_id=OWNER_PERSON_ID, limit=200)
            told = keep.remembers("sarah", "the boss wants the report rewritten")
        marked = [content for _, content, _, _, local in self.held["moments"] if local]
        self.assertTrue(marked)
        self.assertFalse(set(marked) & {e["content"] for e in seen})
        self.assertNotIn("rewritten", str(told))
        days = self.held["habits"]["days"]
        self.assertTrue(days[(START + timedelta(days=8)).date().isoformat()]["local_only"])

    def test_the_same_talks_give_the_same_memory(self):
        fresh(self)
        live()
        again = held()
        self.assertEqual(again, self.held)

    def test_forgetting_removes_what_came_from_it(self):
        store = get_episodic_store("sarah")
        moment = next(e for e in keep.moments(store) if "driving test" in e["content"])
        self.assertEqual(ctl("forget-episode", str(moment["id"]), "--reason", "no"), 0)
        self.assertNotIn(b"driving test", on_disk(self.root))
        facts = get_semantic_store("sarah")
        question = next(f for f in facts.retrieve(active_only=False, limit=99, max_limit=99)
                        if "tomato" in f["value"])
        self.assertEqual(ctl("forget-fact", str(question["fact_id"]), "--reason", "no"), 0)
        habits = held()["habits"]
        self.assertNotIn("tomato", str(habits["topics"]) + str(habits["asked"]))

    def test_forgetting_his_sentence_takes_the_question_built_on_it(self):
        number = next(f["fact_id"] for f in get_semantic_store("sarah").retrieve(limit=99, max_limit=99)
                      if "Biscuit" in f["value"])
        keep.after({"text": "Biscuit chewed the sofa", "time": AFTER.timestamp()})
        keep.after({"text": "Biscuit chewed a shoe", "time": AFTER.timestamp() + 90000})
        keep.after({"text": "Biscuit chewed the remote", "time": AFTER.timestamp() + 95000})
        self.assertIn("biscuit", str(held()["facts"]))
        self.assertEqual(ctl("forget-fact", str(number), "--reason", "no"), 0)
        self.assertNotIn("biscuit", str(held()["facts"]).casefold() + str(held()["habits"]).casefold())

    def test_a_note_he_removed_stays_removed(self):
        store = get_person_profile_store("sarah")
        self.assertTrue(store.change_note("rule-insult"))
        for turn in range(40):
            keep.after({"text": "you idiot", "heard": [{"kind": "a harsh word"}],
                        "time": AFTER.timestamp() + turn * 60})
        self.assertNotIn("rule-insult", [number for number, *_ in held()["notes"]])

    def test_what_comes_to_mind_has_a_source_and_is_at_most_four(self):
        for words in ("my dog", "tomato plants", "the boss and the report", "chess"):
            found = keep.remembers("sarah", words)
            self.assertTrue(1 <= len(found) <= 4, words)
            self.assertTrue(all(row.text and row.source and row.source in row for row in found))
        self.assertEqual(keep.remembers("sarah", "the"), [])
        heard = [{"kind": "question about him", "about": "my dog"}]
        self.assertIn("Biscuit", str(keep.remembers("sarah", heard)))

    def test_throwing_it_back(self):
        now = AFTER.timestamp()
        self.assertIsNone(keep.throwback("sarah", "chess", hurting=True, now=now))
        self.assertIsNone(keep.throwback("sarah", [{"kind": "his bad news"}], now=now))
        self.assertIsNone(keep.throwback("sarah", "I want to die", now=now))
        first = keep.throwback("sarah", "chess", now=now)
        self.assertIn("chess", first)
        self.assertIsNone(keep.throwback("sarah", "chess", now=now + 2 * 86400))
        seen = [first.id]
        for turn in range(1, 40):
            if found := keep.throwback("sarah", "", now=now + turn * 3 * 86400):
                self.assertNotIn("failure", found)
                self.assertNotIn("lost", found)
                seen.append(found.id)
        self.assertEqual(len(seen), len(set(seen)))


class Rules(unittest.TestCase):
    def setUp(self):
        fresh(self)

    def test_a_day_joins_what_is_about_one_thing(self):
        for hour, text in ((1, "I fixed the chess clock"), (2, "I broke the chess clock again, terrible day")):
            keep.after({"text": text, "heard": [{"kind": "his good news" if hour == 1 else "his bad news"}],
                        "time": (START + timedelta(hours=hour * 5)).timestamp()})
        self.assertEqual(keep.consolidate("sarah", START), 0, "the day is not over")
        self.assertEqual(keep.consolidate("sarah", AFTER), 1)
        self.assertEqual([e["metadata"]["words"] for e in keep.moments(get_episodic_store("sarah"))],
                         ["I fixed the chess clock"])

    def test_no_model_is_offered_a_memory_write(self):
        from modules.tools import init_tools  # noqa: F401
        from modules.tools.tool_registry import registry

        self.assertLessEqual(keep.MODEL_WRITES_NO_MORE, set(registry.list_tools()))
        self.assertIn("record_episode", keep.MODEL_WRITES_NO_MORE)
        self.assertNotIn("remember_said", keep.MODEL_WRITES_NO_MORE)

    def test_the_talks_own_shape_is_taken(self):
        kept = keep.after({"said": "restart the printer", "reply": "No.", "feeling": "", "at": AFTER.timestamp(),
                           "heard": [{"kind": "request"}], "stance": "yes", "local_only": False,
                           "deeds": [("restart_service", "failed")]})
        self.assertEqual([row.text for row in kept],
                         ['He said: "restart the printer" restart service: it failed.'])

    def test_somebody_else_in_the_scope_leaves_nothing(self):
        with character_scope("sarah", "discord:42"):
            self.assertEqual(keep.after({"said": "I won the chess match", "heard": [{"kind": "his good news"}]}), [])

    def test_she_keeps_with_no_model_reachable(self):
        script = ("import sys, socket\n"
                  "sys.modules['modules.llmClient'] = None\n"
                  "socket.socket.connect = lambda *a: sys.exit('network')\n"
                  "from modules.mind import keep\n"
                  "kept = keep.after({'text': 'I won the chess match', 'heard': [{'kind': 'his good news'}]})\n"
                  "assert [row.what for row in kept] == ['moment'], kept\n"
                  "keep.consolidate('sarah'); keep.remembers('sarah', 'chess')\n"
                  "assert sys.modules['modules.llmClient'] is None\n")
        done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
