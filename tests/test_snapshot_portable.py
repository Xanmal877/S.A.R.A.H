"""Snapshot format 2 (#140): plain JSON with schemas, a byte-equal round trip, format 1 still read."""
import json
import os
from pathlib import Path
import shutil
import unittest

from modules.inbox import store as inbox_store
from modules.inner_world import store as inner_store
from modules.inner_world.home import load_home
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.snapshot import Refused, actions, content, form, install, schema
from modules.soul import personality_growth as growth
from modules.soul.goals import goals as goal_rules
from modules.soul.goals.goals import GoalStore
from modules.soul.mental_state.mental_state import MentalState
from tests.test_snapshot import SARAH, Case, members, resealed, tar, tree

FIXTURE = Path(__file__).parent / "fixtures/snapshot_format1.tar"
FACTS = SARAH + "semantic_memory.jsonl"


def but_time(path) -> dict:
    """Every member; the manifest without its time and the seal over it."""
    inside = members(path)
    manifest = json.loads(inside.pop("MANIFEST.json"))
    del manifest["at"], manifest["seal"]
    return {**inside, "MANIFEST.json": manifest}


class RoundTrip(Case):
    def again(self, *without):
        source = Path(shutil.copytree(self.filled, self.home / "source"))
        self.use(source)
        self.export(*without)
        self.use(self.home / "target")
        install.install(self.file, growth)
        second = self.home / "again.tar"
        self.export(*without, file=second)
        return second

    def test_export_import_export_differs_in_the_time_only(self):
        second = self.again()
        self.assertEqual(but_time(second), but_time(self.file))
        self.assertEqual(second.stat().st_size, self.file.stat().st_size)

    def test_also_with_parts_left_out(self):
        self.assertEqual(but_time(self.again("people,home")), but_time(self.file))

    def test_an_unpaused_goal_of_her_own_differs_only_by_its_pause(self):
        source = Path(shutil.copytree(self.filled, self.home / "own"))
        self.use(source)
        own = GoalStore("sarah").create_goal("Look at the made-up stars", origin="self")
        self.export()
        self.use(self.home / "target")
        install.install(self.file, growth)
        self.export(file=self.home / "again.tar")
        first, second = but_time(self.file), but_time(self.home / "again.tar")
        changed = {name for name in first if first[name] != second[name]}
        self.assertEqual(changed, {"MANIFEST.json", SARAH + "goals.json"})
        self.assertTrue(json.loads(second[SARAH + "goals.json"])["goals"][own]["paused"])


class Plain(Case):
    def test_rows_schemas_and_readme_without_any_database(self):
        manifest = self.export()
        inside = members(self.file)
        self.assertEqual(manifest["format"], 2)
        self.assertNotIn(b"SQLite format", self.file.read_bytes())
        for name in (FACTS, SARAH + "episodes.jsonl"):
            key = "fact_id" if name == FACTS else "id"
            ids = [json.loads(line)[key] for line in inside[name].splitlines()]
            self.assertEqual(ids, sorted(ids))
        for part in manifest["parts"]:
            self.assertEqual(inside[form.doc_name(part)], schema.text(part))
            self.assertIn(f"  {part}: ".encode(), inside["README.txt"])


class OldFields(Case):
    def test_a_field_nobody_reads_is_left_out_and_named(self):
        """The owner's own state holds two fields of an older program."""
        self.use(Path(shutil.copytree(self.filled, self.home / ".sarah")))
        path = self.root / SARAH / "identity_state.json"
        state = json.loads(path.read_text())
        state.update(identity_manifest="old words", manifest_sha256="00")
        next(iter(state["opinions"].values()))["mood_ring"] = "blue"
        path.write_text(json.dumps(state))
        manifest = self.export()
        named = {row["name"]: row["why"] for row in manifest["left_out"]}
        for field in ("identity_manifest", "manifest_sha256", "opinions.*.mood_ring"):
            self.assertIn("not used", named[f"identity_state.json: {field}"])
        self.assertNotIn(b"old words", self.file.read_bytes())
        self.assertIn("identity_manifest", path.read_text())
        self.use(self.home / "target")
        install.install(self.file, growth)
        self.assertEqual(json.loads((self.root / SARAH / "identity_state.json").read_text())["interests"],
                         state["interests"])


class FormatOne(Case):
    def test_a_file_of_the_old_format_is_imported_and_exports_as_format_2(self):
        self.assertIn("semantic_memory.sqlite", str(members(FIXTURE).keys()))
        self.use(self.home / "target")
        install.install(FIXTURE, growth)
        topics = {row["topic"]: row["value"] for row in SemanticMemoryStore("sarah").retrieve(limit=9)}
        self.assertEqual(topics, {"favourite_tea": "made-up mint tea", "editor": "made-up editor two"})
        self.assertEqual([g["title"] for g in GoalStore("sarah").list_goals()], ["Sort the made-up shells"])
        self.assertEqual(self.export()["format"], 2)
        self.assertIn(b"The made-up lamp blinked.", members(self.file)[SARAH + "episodes.jsonl"])


def with_data(inside, name, data):
    """A careful attacker's file: the record count, hashes and seal fit."""
    def fit(manifest):
        for entry in manifest["files"]:
            if entry["path"] == name and name.endswith(".jsonl"):
                entry["records"] = data.count(b"\n")
    return tar(resealed({**inside, name: data}, fit))


def with_row(inside, name=FACTS, **change):
    first, rest = inside[name].split(b"\n", 1)
    return with_data(inside, name, json.dumps({**json.loads(first), **change}).encode() + b"\n" + rest)


def with_json(inside, name, change):
    data = json.loads(inside[SARAH + name])
    change(data)
    return with_data(inside, SARAH + name, json.dumps(data).encode())


def hostile(inside):
    facts = inside[FACTS]
    first = facts.split(b"\n")[0] + b"\n"
    yield "not JSON", with_data(inside, FACTS, b"{nonsense\n" + facts), "not JSON"
    yield "too deep", with_data(inside, FACTS, b"[" * 100000 + b"\n"), "not JSON"
    yield "not a row", with_data(inside, FACTS, b"[1]\n"), "not a row"
    yield "cut line", with_data(inside, FACTS, facts[:-1]), "cut off"
    yield "duplicate id", with_data(inside, FACTS, facts + first), "same fact_id twice"
    yield "very long line", with_row(inside, value="x" * (form.MAX_LINE + 1)), "too long"
    yield "unknown field", with_row(inside, extra="x"), "unknown field 'extra'"
    yield "unknown column name", with_row(inside, **{"x) VALUES (1); --": 1}), "unknown field"
    yield "wrong type", with_row(inside, value=["a"]), "wrong type"
    yield "not a number", with_row(inside, confidence=float("nan")), "wrong type"
    yield "huge integer", with_row(inside, fact_id=10 ** 30), "not a snapshot I can trust"
    yield "another character", with_row(inside, character_id="tama"), "another character"
    yield "field in a goal", with_json(inside, "goals.json", lambda d: next(
        iter(d["goals"].values())).update(extra=1)), "unknown field 'extra'"
    yield "field in a need", with_json(inside, "mental_state.json", lambda d: d["needs"].update(
        extra=1)), "unknown field 'extra'"
    yield "field in a profile", with_json(inside, "person_profiles.json", lambda d: next(
        iter(d["people"].values())).update(extra=1)), "unknown field 'extra'"
    yield "changed README", tar({**inside, "README.txt": b"else"}), "README or schemas"
    yield "schema gone", tar({k: v for k, v in inside.items() if k != form.doc_name("facts")}), "match"
    yield "database inside", tar(resealed({(SARAH + "semantic_memory.sqlite" if k == FACTS else k): v
                                           for k, v in inside.items()}, lambda m: [
        e.update(path=SARAH + "semantic_memory.sqlite") for e in m["files"] if e["path"] == FACTS])), \
        "does not belong"


class Hostile(Case):
    def test_each_is_refused_with_one_line_and_nothing_written(self):
        self.export()
        inside = members(self.file)
        self.use(self.home / "target")
        bad = self.home / "bad.tar"
        for name, made, why in hostile(inside):
            with self.subTest(name):
                bad.write_bytes(made)
                before = tree(self.home)
                with self.assertRaisesRegex(Refused, why) as caught:
                    install.install(bad, growth, replace=True)
                self.assertNotIn("\n", str(caught.exception))
                self.assertEqual(tree(self.home), before)

    def test_a_schema_changed_inside_the_file_is_never_used(self):
        self.export()
        inside = members(self.file)
        name = form.doc_name("facts")
        loose = {**inside, name: b'{"type": "object"}'}

        def about(manifest):
            for entry in manifest["about"]:
                entry.update(actions._about(entry["path"], loose[entry["path"]]))
        bad = self.home / "bad.tar"
        self.use(self.home / "target")
        bad.write_bytes(tar(resealed({**loose, **{FACTS: inside[FACTS].replace(
            b'{"fact_id"', b'{"extra": 1, "fact_id"', 1)}}, about)))
        with self.assertRaisesRegex(Refused, "unknown field 'extra'"):
            install.install(bad, growth)
        bad.write_bytes(tar(resealed(loose, about)))
        install.install(bad, growth)
        self.assertTrue(SemanticMemoryStore("sarah").retrieve(limit=1))


def properties(part, name="", inside=None) -> set:
    whole, defs = schema.of(part, name)
    return set((defs[inside] if inside else whole)["properties"])


class StoresAndSchemas(unittest.TestCase):
    """A store that gains a field fails here until its schema knows it."""

    def test_database_columns(self):
        for store, part in (("semantic_memory.sqlite", "facts"), ("episodes.sqlite", "episodes")):
            self.assertEqual(properties(part), set(content._expected(store)[1]), store)

    def test_goal_fields(self):
        store = GoalStore.__new__(GoalStore)
        made = set(store._new_entry("t")) | set(goal_rules.OPTIONAL_FIELDS) | {"parent"}
        self.assertLessEqual(made, properties("goals", inside="goal"))

    def test_mood_home_inbox_and_growth_fields(self):
        mood = MentalState().to_dict()
        whole = schema.of("mood", "")[0]["properties"]
        for part in ("needs", "drives", "mbti", "enneagram"):
            self.assertEqual(set(mood[part]), set(whole[part]["properties"]), part)
        self.assertLessEqual(set(inner_store.initial_state(load_home())), properties("home"))
        self.assertLessEqual({*inbox_store._SHAPE, "at", "local_only"}, properties("inbox", inside="item"))
        self.assertLessEqual(set(growth._fresh()), properties("personality"))


class OldStates(Case):
    def test_states_written_by_older_code_fit_the_schemas(self):
        for state in sorted(Path(__file__).parent.glob("fixtures/states/*/state.tar.gz")):
            with self.subTest(state.parent.name):
                root = self.home / state.parent.name
                shutil.unpack_archive(state, root, filter="data")
                found = next(root.rglob("state/sarah")).parents[1]
                os.chmod(found, 0o700)
                self.use(found)
                self.export(file=self.home / f"{state.parent.name}.tar")


if __name__ == "__main__":
    unittest.main()
