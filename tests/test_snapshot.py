from contextlib import closing, redirect_stderr, redirect_stdout
import ast
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

import sarah_ctl
from agents.sarah import SarahAgent
from modules import backup, upgrade
from modules.context import assemble_character_context
from modules.inner_world import store as inner_store
from modules.inner_world.home import load_home
from modules.inner_world.life import InnerLife
from modules.memory.semantic_memory import SemanticMemoryStore
from modules.snapshot import Refused, actions, archive, install, parts
from modules.snapshot import content as snapshot_content
from modules.soul import personality_growth as growth
from modules.soul.goals.goals import GoalStore
from modules.soul.identity_state.identity_state import active_person_id

REPO = Path(__file__).resolve().parents[1]
STOPPED = (1, "not running", "none recorded")


def fill(root):
    """Made-up data in every store, written by the current code (tests/fixtures/fill_state.py)."""
    env = {**os.environ, "HOME": str(root.parent), "SARAH_STATE_DIR": str(root)}
    subprocess.run([sys.executable, "-B", str(REPO / "tests/fixtures/fill_state.py"),
                    str(root.parent / "kept.json")],
                   cwd=REPO, env=env, check=True, capture_output=True, timeout=120)


def members(path):
    with open(path, "rb") as stream:
        return archive.read(stream)


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.filled = Path(folder.name).resolve() / ".sarah"
        fill(cls.filled)

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.file = self.home / "she.tar"
        self.use(self.filled)

    def use(self, root):
        self.root = root
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "SARAH_STATE_DIR": str(root)}))

    def export(self, *without, file=None):
        return actions.export(file or self.file, growth, without)


class Export(Case):
    def test_holds_her_and_no_setting_proposal_or_conversation(self):
        manifest = self.export()
        names = {name.rsplit("/", 1)[-1] for name in members(self.file) if not name.startswith("schema/")}
        self.assertEqual(names, {"MANIFEST.json", "identity_state.json", "mental_state.json",
                                 "person_profiles.json", "semantic_memory.jsonl", "episodes.jsonl", "README.txt",
                                 "memory.json", "history.json", "reflection_log.json", "lessons.json",
                                 "goals.json", "inbox.json", "inner_world.json", growth.path_of("sarah").name})
        why = {row["name"] for row in manifest["left_out"]}
        self.assertLessEqual({"conversations.json", "action_proposals.json", "hive_config.json",
                              "screen_grant.json", "shared_folders.json", "usage.json"}, why)
        self.assertEqual(manifest["format"], 2)

    def test_is_private_and_never_replaces_a_file(self):
        self.addCleanup(os.umask, os.umask(0))
        self.export()
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        before = self.file.read_bytes()
        with self.assertRaisesRegex(Refused, "exists already"):
            self.export()
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(os.listdir(self.home), ["she.tar"])

    def test_without_drops_the_named_parts(self):
        manifest = self.export("memories,people", "home")
        self.assertEqual(manifest["parts"], ["goals", "identity", "inbox", "mood", "personality"])
        identity = json.loads(members(self.file)["state/sarah/identity_state.json"])
        self.assertNotIn("relationship_notes", identity)
        with self.assertRaisesRegex(ValueError, "unknown part"):
            self.export("nonsense", file=self.home / "other.tar")


class Forgotten(Case):
    def setUp(self):
        super().setUp()
        self.use(Path(shutil.copytree(self.filled, self.home / ".sarah")))

    def database(self, name):
        return self.root / "state/sarah" / name

    def test_no_free_page_and_no_forgotten_row_carries_old_text(self):
        for name, table, column in (("semantic_memory.sqlite", "facts", "value"),
                                    ("episodes.sqlite", "episodes", "content")):
            with closing(sqlite3.connect(self.database(name))) as conn:
                conn.execute("PRAGMA secure_delete=OFF")
                conn.execute("CREATE TABLE junk (text)")
                conn.execute("INSERT INTO junk VALUES (?)", ("CANARY-FREE-PAGE " * 2000,))
                conn.commit()
                conn.execute("DROP TABLE junk")
                conn.commit()
            self.assertIn(b"CANARY-FREE-PAGE", self.database(name).read_bytes(), name)
        store = SemanticMemoryStore("sarah")
        store.forget_fact(store.add_fact("password_hint", "CANARY-FORGOTTEN blue heron"), "asked")
        self.export()
        self.assertNotIn(b"CANARY", self.file.read_bytes())

    def test_local_only_marks_stay(self):
        with closing(sqlite3.connect(self.database("semantic_memory.sqlite"))) as conn, conn:
            conn.execute("UPDATE facts SET local_only=1 WHERE topic='favourite_tea'")
        (self.database("memory.json.local_only")).write_text('{"made_up_key": true}')
        self.export()
        inside = members(self.file)
        self.assertEqual(json.loads(inside["state/sarah/memory.json.local_only"]), {"made_up_key": True})
        rows = [json.loads(line) for line in inside["state/sarah/semantic_memory.jsonl"].splitlines()]
        self.assertEqual({row["topic"] for row in rows if row["local_only"]}, {"favourite_tea"})


def tree(base):
    return {p.relative_to(base).as_posix(): p.read_bytes() if p.is_file() else None
            for p in base.rglob("*")}


def ctl(*words):
    out = io.StringIO()
    with redirect_stdout(out), redirect_stderr(out), patch.object(sys, "argv", ["sarah_ctl", *words]):
        code = sarah_ctl.main()
    return code, out.getvalue()


class Show(Case):
    def test_says_what_is_in_it_and_changes_nothing(self):
        self.export()
        self.use(self.home / "clean")
        before = tree(self.home)
        code, said = ctl("snapshot", "show", str(self.file))
        self.assertEqual(code, 0, said)
        self.assertIn("A snapshot of sarah", said)
        self.assertIn(" facts", said)
        self.assertIn("hive_config.json: model and network settings", said)
        self.assertNotIn("green tea", said)
        self.assertEqual(tree(self.home), before)


class Import(Case):
    def setUp(self):
        super().setUp()
        source = Path(shutil.copytree(self.filled, self.home / "source"))
        self.use(source)
        store = GoalStore("sarah")
        self.own = store.create_goal("Look at the made-up stars", origin="self")
        self.export()
        self.use(self.home / "target")

    def state(self):
        return tree(self.root / "state")

    def test_into_a_clean_root_with_her_own_goals_paused(self):
        with patch("sarah_ctl._daemon_status", return_value=STOPPED):
            code, said = ctl("snapshot", "import", str(self.file))
        self.assertEqual(code, 0, said)
        goals = {goal["goal_id"]: goal for goal in GoalStore("sarah").list_goals()}
        self.assertTrue(goals[self.own]["paused"])
        self.assertEqual([g for g in goals.values() if g["goal_id"] != self.own and g.get("paused")], [])
        self.assertFalse((self.root / "state/sarah/action_proposals.json").exists())
        for path in (self.root / "state").rglob("*"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700 if path.is_dir() else 0o600, path)
        self.assertEqual(list(self.root.glob(".import-*")), [])

    def test_refused_while_the_daemon_runs(self):
        with patch("sarah_ctl._daemon_status", return_value=(0, "running", "ok")):
            code, said = ctl("snapshot", "import", str(self.file))
        self.assertEqual(code, 1)
        self.assertIn("stop the daemon", said)
        self.assertFalse(self.root.exists())

    def test_her_own_data_needs_replace_which_backs_it_up_first(self):
        SemanticMemoryStore("sarah").add_fact("only_here", "the old computer")
        before = self.state()
        with self.assertRaisesRegex(Refused, "--replace"):
            install.install(self.file, growth)
        self.assertEqual(self.state(), before)
        done = install.install(self.file, growth, replace=True)
        self.assertEqual(backup.verify_backup(done["backup"]), [])
        self.assertEqual(tree(done["previous"]), before)
        self.assertNotIn("only_here", [f["topic"] for f in SemanticMemoryStore("sarah").retrieve(limit=50)])

    def test_an_interruption_leaves_the_old_state_or_the_new_one(self):
        SemanticMemoryStore("sarah").add_fact("only_here", "the old computer")
        old = self.state()
        for broken in ("_write_synced", "_sync_folder", "_exchange"):
            with self.subTest(broken), patch.object(install, broken, side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    install.install(self.file, growth, replace=True)
                self.assertEqual(self.state(), old)
                self.assertEqual(list(self.root.glob(".import-*")), [])
                time.sleep(0.01)
        with patch.object(install.os, "rename", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                install.install(self.file, growth, replace=True)
        self.assertNotEqual(self.state(), old)
        self.assertIn("sarah/goals.json", self.state())
        self.assertEqual([tree(p / "state") for p in self.root.glob(".import-*")], [old])


    def test_a_real_kill_leaves_the_old_state_or_the_new_one(self):
        SemanticMemoryStore("sarah").add_fact("only_here", "the old computer")
        script = ("import os, signal, sys\n"
                  "from modules.snapshot import install\n"
                  "from modules.soul import personality_growth\n"
                  "name, after = sys.argv[2], sys.argv[3] == 'after'\n"
                  "owner = install.os if name == 'rename' else install\n"
                  "real = getattr(owner, name)\n"
                  "def killed(*args):\n"
                  "    after and real(*args)\n"
                  "    os.kill(os.getpid(), signal.SIGKILL)\n"
                  "setattr(owner, name, killed)\n"
                  "install.install(sys.argv[1], personality_growth, replace=True)\n")
        for name, when, old in (("_write_synced", "after", True), ("_exchange", "before", True),
                                ("_exchange", "after", False), ("rename", "after", False)):
            with self.subTest(name=name, when=when):
                before = self.state()
                done = subprocess.run([sys.executable, "-B", "-c", script, str(self.file), name, when],
                                      cwd=REPO, timeout=120, capture_output=True, text=True)
                self.assertEqual(done.returncode, -9, done.stderr)
                self.assertEqual(self.state() == before, old)
                if not old:
                    self.assertNotIn("only_here", [f["topic"] for f in SemanticMemoryStore("sarah").retrieve(limit=50)])
                    aside = [*self.root.glob(".import-*/state"), *self.root.glob("state.before-import-*")]
                    self.assertIn(before, [tree(path) for path in aside])
        self.assertIsNotNone(install.install(self.file, growth, replace=True)["previous"])


SARAH = "state/sarah/"
FACTS_DB = SARAH + "semantic_memory.sqlite"
FORMAT_1 = REPO / "tests/fixtures/snapshot_format1.tar"  # the last one with databases inside


def resealed(inside, change=None):
    """What a careful attacker writes: every hash, size and the seal fit the content."""
    manifest = json.loads(inside["MANIFEST.json"])
    for entry in manifest["files"]:
        data = inside.get(entry["path"])
        if data is not None:
            entry.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
    if change:
        change(manifest)
    manifest["seal"] = actions._seal(manifest)
    return {**inside, "MANIFEST.json": json.dumps(manifest).encode()}


def tar(members, *extra, form=tarfile.USTAR_FORMAT):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=form) as made:
        for name, data in [*members.items(), *extra]:
            info = name if isinstance(name, tarfile.TarInfo) else tarfile.TarInfo(name)
            info.size = len(data)
            made.addfile(info, io.BytesIO(data))
    return out.getvalue()


def special(name, kind, link=""):
    info = tarfile.TarInfo(name)
    info.type, info.linkname = kind, link
    return info, b""


def renamed(inside, old, new):
    moved = {new if name == old else name: data for name, data in inside.items()}
    return resealed(moved, lambda m: [e.update(path=new) for e in m["files"] if e["path"] == old])


def with_sql(sql):
    inside = members(FORMAT_1)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "db")
        path.write_bytes(inside[FACTS_DB])
        with closing(sqlite3.connect(path)) as conn:
            conn.executescript(sql)
        return tar(resealed({**inside, FACTS_DB: path.read_bytes()}))


def with_file(inside, name, content):
    """A file of the wrong shape, listed with the record count it would be given."""
    data = content if isinstance(content, bytes) else json.dumps(content).encode()
    try:
        records = snapshot_content.count(name, content)
    except (AttributeError, KeyError, TypeError):
        records = 0

    def fit(manifest):
        for entry in manifest["files"]:
            if entry["path"] == SARAH + name:
                entry["records"] = records
    return tar(resealed({**inside, SARAH + name: data}, fit))


def huge_header():
    info = tarfile.TarInfo("MANIFEST.json")
    info.size = 1 << 40
    return info.tobuf(tarfile.GNU_FORMAT) + bytes(1024)


def edited(inside, **fields):
    return tar(resealed(inside, lambda m: m.update(fields)))


def hostile(inside):
    """name -> file content."""
    good, identity = tar(inside), SARAH + "identity_state.json"
    plain = json.loads(inside["MANIFEST.json"])
    yield "not a tar", b"hello" * 300
    yield "empty", b""
    yield "cut off", good[:1500]
    yield "data after the end", good + b"more"
    yield "path up", tar(inside, ("../escape", b"x"))
    yield "absolute path", tar(inside, ("/tmp/escape", b"x"))
    yield "listed path up", tar(renamed(inside, identity, "state/../identity_state.json"))
    yield "listed key file", tar(renamed(inside, identity, SARAH + "ollama_api_key"))
    yield "symlink", tar(inside, special(SARAH + "x", tarfile.SYMTYPE, "/etc/passwd"))
    yield "hard link", tar(inside, special(SARAH + "x", tarfile.LNKTYPE, identity))
    yield "device", tar(inside, special(SARAH + "x", tarfile.CHRTYPE))
    yield "folder member", tar(inside, special("state", tarfile.DIRTYPE))
    yield "pax header", tar({"x" * 200: b""}, form=tarfile.PAX_FORMAT)
    yield "same file twice", tar(inside, (identity, inside[identity]))
    yield "huge member", huge_header()
    yield "many members", tar({f"m{n}": b"" for n in range(501)})
    yield "wrong hash", tar({**inside, identity: inside[identity] + b" "})
    yield "changed manifest", tar({**inside, "MANIFEST.json": json.dumps({**plain, "at": "then"}).encode()})
    yield "no manifest", tar({identity: inside[identity]})
    yield "manifest a list", tar({**inside, "MANIFEST.json": b"[1]"})
    yield "manifest too deep", tar({**inside, "MANIFEST.json": b"[" * 100000})
    yield "unlisted file", tar(inside, (SARAH + "extra.json", b"{}"))
    yield "listed file missing", tar({k: v for k, v in inside.items() if k != identity})
    yield "newer format", edited(inside, format=3)
    yield "format zero", edited(inside, format=0)
    yield "entry not a record", edited(inside, files=[1])
    yield "wrong record count", tar(resealed(inside, lambda m: m["files"][0].update(records=99)))
    yield "trigger", with_sql("CREATE TRIGGER t AFTER INSERT ON facts BEGIN DELETE FROM facts; END;")
    yield "view", with_sql("CREATE VIEW v AS SELECT * FROM facts;")
    yield "table is a view", with_sql("ALTER TABLE facts RENAME TO t; CREATE VIEW facts AS SELECT * FROM t;")
    yield "generated column", with_sql("ALTER TABLE facts ADD COLUMN g AS (value || 'x');")
    yield "blob value", with_sql("UPDATE facts SET value=x'00ff';")
    yield "another character", with_sql("UPDATE facts SET character_id='tama';")
    yield "not a database", with_file(members(FORMAT_1), "semantic_memory.sqlite", b"nonsense" * 100)
    yield "mood words", with_file(inside, "mental_state.json", {"needs": {"hunger": "much"}})
    yield "opinions a list", with_file(inside, "identity_state.json", {"opinions": []})
    yield "goals a list", with_file(inside, "goals.json", {"version": 1, "goals": []})
    yield "newer goals", with_file(inside, "goals.json", {"version": 9, "goals": {}})
    yield "broken goal", with_file(inside, "goals.json", {"version": 1, "goals": {"g": {}}})
    yield "bad inbox item", with_file(inside, "inbox.json", {"version": 1, "people": {"p": {"items": [{}]}}})
    yield "notes a word", with_file(inside, "person_profiles.json", {"version": 1, "people": {"p": {
        "person_id": "p", "display_name": "P", "relationship_notes": "no"}}})
    yield "memory a list", with_file(inside, "memory.json", [1])
    yield "not JSON", with_file(inside, "lessons.json", b"{")
    yield "too deep", with_file(inside, "history.json", b"[" * 100000)


class Hostile(Case):
    def test_each_is_refused_with_one_line_and_nothing_written(self):
        self.export()
        inside = members(self.file)
        self.use(self.home / "target")
        bad, seen = self.home / "bad.tar", []
        for name, content in hostile(inside):
            with self.subTest(name):
                bad.write_bytes(content)
                before = tree(self.home)
                with self.assertRaises(Refused) as caught:
                    install.install(bad, growth, replace=True)
                self.assertNotIn("\n", str(caught.exception))
                self.assertEqual(tree(self.home), before)
                seen.append(f"{name}: {caught.exception}")
        if os.environ.get("SNAPSHOT_SHOW_REFUSALS"):
            print("\n".join(seen))

    def test_a_pipe_or_a_missing_file_is_refused_without_waiting(self):
        pipe = self.home / "pipe"
        os.mkfifo(pipe)
        for path in (pipe, self.home, self.home / "none"):
            code, said = ctl("snapshot", "show", str(path))
            self.assertEqual((code, said.count("\n")), (1, 1), said)


class SamePerson(Case):
    def who(self):
        """Her prompt for one question, her next choices at home and what she holds."""
        active_person_id.set("local:operator")
        self.addCleanup(active_person_id.set, None)
        agent = SarahAgent()
        home = load_home()
        life = InnerLife(home, inner_store.read_state("sarah", home))
        goals = GoalStore("sarah").list_goals()
        return {
            "prompt": assemble_character_context(agent, local_model=True,
                                                 request="Which tea and which hobby do I like?"),
            "choices": life.rank(agent.soul.mental_state),
            "seed": life.state["seed"],
            "facts": SemanticMemoryStore("sarah").retrieve(active_only=False, limit=50),
            "opinions": agent.soul.identity.to_dict(),
            "goals": goals,
            "traits": growth.read("sarah"),
        }

    def test_after_the_move_into_a_clean_installation(self):
        source = Path(shutil.copytree(self.filled, self.home / "source"))
        (source / "state/sarah/conversations.json").unlink()  # not carried, by design
        self.use(source)
        before, files = self.who(), tree(source / "state/sarah")
        self.assertIn("green tea", before["prompt"])
        self.export()
        self.use(self.home / "target")
        install.install(self.file, growth)
        self.assertEqual(self.who(), before)
        arrived = tree(self.root / "state/sarah")
        for name, data in arrived.items():
            if name.endswith(".json"):
                self.assertEqual(data, files[name], name)


class Lists(unittest.TestCase):
    NOT_STORES = {"home.json", "auth.json", "model_capabilities.json", "tasks.json", "talks.json", "rounds.json"}

    def known(self):
        return set(parts.table(growth)) | set(parts.OUT)

    def test_every_store_the_code_names_is_in_one_list(self):
        named = set()
        for path in (REPO / "modules").rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                        and re.fullmatch(r"(state/)?[a-z][a-z_]*\.(json|sqlite|jsonl|pem)", node.value):
                    named.add(node.value.removeprefix("state/"))
        named |= {row[0] for row in (*upgrade.CHARACTER_FILES, *upgrade.ROOT_FILES)}
        named |= {*backup.TOP_FILES, *backup.EXCLUDED}
        self.assertEqual(named - self.known() - self.NOT_STORES - {"MANIFEST.json"}, set())
        self.assertEqual(set(parts.table(growth)) & set(parts.OUT), set())
        self.assertEqual(set(parts.table(growth).values()), set(parts.PARTS))


if __name__ == "__main__":
    unittest.main()
