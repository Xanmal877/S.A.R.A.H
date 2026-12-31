"""Kept talk passages, moments of decided actions, and both in a snapshot (#157)."""
import asyncio
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sarah_ctl
from modules.context import character_scope
from modules.memory import conversation
from modules.memory.episodic_memory import _clear_episodic_store_cache, get_episodic_store
from modules.memory.semantic_memory import _clear_semantic_store_cache
from modules.soul.identity_state.identity_state import _clear_identity_state_cache
from modules.tools.executor import executor
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator

ME = "local:operator"
CANARY = "quokkaflute"
SAID = f"Remember that the {CANARY} pump was fixed today"


class Model(ToolOrchestrator):
    """One real request whose stand-in model records some memories."""

    def __init__(self, episodes):
        self.character_id, self.observe_only, self.local_data_allowed = "sarah", False, True
        self.agent, self.episodes = None, episodes

    async def _process_in_scope(self, request, context, person_id):
        with character_scope("sarah", person_id):
            for number in range(self.episodes):
                await executor.execute("record_episode", kind="task", content=f"Pump work {number}")
        return "Noted."


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        env = patch.dict(os.environ, {"SARAH_STATE_DIR": str(self.root / "state-root"),
                                      "HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        for clear in (_clear_identity_state_cache, _clear_semantic_store_cache, _clear_episodic_store_cache):
            clear()
            self.addCleanup(clear)
        register_all_tools()
        self.episodes = get_episodic_store("sarah")

    def ctl(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["sarah_ctl.py", *argv]), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = sarah_ctl.main()
        return code, out.getvalue() + err.getvalue()

    def turn(self, words=SAID, episodes=1):
        async def run():
            with character_scope("sarah", ME):
                return await Model(episodes).process_request(words)

        return asyncio.run(run())

    def on_disk(self) -> bytes:
        folder = Path(self.episodes.storage_path).parent
        return b"".join(path.read_bytes() for path in folder.glob("episodes.sqlite*"))

    def source(self, number=1):
        return self.ctl("episodes", "source", str(number))


class Kept(Case):
    def test_the_passage_outlives_the_talk_and_is_kept_once(self):
        self.turn(episodes=2)
        later = conversation.time.time() + 10 ** 7
        with patch.object(conversation, "now", return_value=later):
            for number in (1, 2):
                code, out = self.source(number)
                self.assertEqual(code, 0, out)
                self.assertIn(SAID, out)
        with contextlib.closing(self.episodes._connect()) as conn:
            self.assertEqual(tuple(conn.execute("SELECT COUNT(*), MAX(person_id) FROM passages").fetchone()),
                             (1, ME))

    def test_nothing_is_kept_without_an_episode_and_it_is_never_searched(self):
        self.turn(episodes=0)
        self.assertNotIn(CANARY.encode(), self.on_disk())
        self.turn()
        self.assertEqual(list(self.episodes.retrieve(CANARY)), [])
        self.assertNotIn(CANARY, self.ctl("episodes")[1])

    def test_it_is_redacted_and_bounded(self):
        self.turn(SAID + " password=hunter2hunter2 " + "x" * 5000)
        out = self.source()[1]
        self.assertNotIn("hunter2", out)
        self.assertIn("[cut]", out)


class Forgotten(Case):
    def setUp(self):
        super().setUp()
        self.turn()
        self.assertIn(CANARY.encode(), self.on_disk())

    def assert_gone(self):
        self.assertNotIn(CANARY.encode(), self.on_disk())
        code, out = self.source()
        self.assertEqual(code, 1, out)
        self.assertNotIn(CANARY, out)

    def test_forgetting_the_episode(self):
        self.assertEqual(self.ctl("forget-episode", "1", "--reason", "private")[0], 0)
        self.assert_gone()

    def test_forgetting_words_it_holds(self):
        from modules.memory.forget_quotes import erase_quotes

        erase_quotes("sarah", [f"the {CANARY} pump"])
        self.assert_gone()

    def test_expiry(self):
        with contextlib.closing(self.episodes._connect()) as conn, conn:
            conn.execute("UPDATE episodes SET recorded_at='2020-01-01T00:00:00'")
        self.assertEqual(self.ctl("expire", "--older-than", "30", "--yes")[0], 0)
        self.assert_gone()

    def test_forget_person(self):
        code, out = self.ctl("profiles", "--person", ME, "--forget")
        self.assertEqual(code, 0, out)
        self.assertIn("1 kept passage", out)
        self.assert_gone()

    def test_forget_conversation(self):
        self.assertEqual(self.ctl("forget-conversation")[0], 0)
        self.assert_gone()


class Moments(Case):
    def setUp(self):
        super().setUp()
        from modules.soul.action_proposals.action_proposals import ActionProposalStore

        self.store = ActionProposalStore("sarah")

    def propose(self, **kwargs):
        return self.store.propose("restart_service", {"service": "nginx", "note": "sekretvalue"}, **kwargs)

    def run_it(self, pid, success=True):
        args = {"service": "nginx", "note": "sekretvalue"}
        self.assertNotIn("error", self.store.validate_and_consume(pid, "restart_service", args))
        self.store.record_outcome(pid, "raw sekretoutput", success, verification="confirmed")

    def rows(self, **kwargs):
        return list(self.episodes.retrieve(**kwargs))

    def test_one_memory_per_proposal_goes_on_without_raw_arguments(self):
        pid = self.propose()
        self.assertEqual(self.rows(), [])
        self.store.approve(pid, decision="sekretnote")
        self.assertIn("approved", self.rows(kinds=["decision"])[0]["content"])
        self.assertEqual(self.rows(kinds=["attempt"]), [])
        self.run_it(pid)
        row, = self.rows()
        for word in ("'restart_service' on nginx", "approved", "run ", "succeeded (check: confirmed)"):
            self.assertIn(word, row["content"])
        self.assertNotIn("sekret", str(row))
        self.assertEqual((row["person_id"], row["goal_id"]), (ME, None))
        for kind in ("decision", "attempt", "outcome"):
            self.assertEqual([r["id"] for r in self.rows(kinds=[kind], about=ME)], [row["id"]])

    def test_action_memories_take_no_number_from_the_others(self):
        for _ in range(2):
            self.store.approve(self.propose())
        self.assertEqual(self.episodes.record("note", "his own"), 1)
        self.assertEqual(sorted(row["id"] for row in self.rows()), [-2, -1, 1])

    def test_a_rejection_is_a_decision_and_no_attempt(self):
        self.store.reject(self.propose())
        self.assertIn("rejected", self.rows(kinds=["decision"])[0]["content"])
        self.assertEqual(self.rows(kinds=["attempt"]) + self.rows(kinds=["outcome"]), [])

    def test_the_operator_searches_by_stage_date_and_project(self):
        from modules.files import shared

        (self.root / "work" / "heron" / ".git").mkdir(parents=True)
        shared.share(str(self.root / "work"))
        args = {"command": f"git -C {self.root / 'work' / 'heron'} status"}
        pid = self.store.propose("run_command", args)
        with patch("modules.soul.action_proposals.action_proposals._now_iso",
                   return_value="2026-03-01T10:00:00.000000"):
            self.store.reject(pid)
        for extra, found in ((["--until", "2026-03-01"], True), (["--since", "2026-03-02"], False)):
            out = self.ctl("episodes", "--kind", "decision", "--project", "heron", "--person", ME, *extra)[1]
            self.assertEqual("run_command" in out, found, out)

    def test_a_forgotten_memory_does_not_come_back_and_its_passage_is_the_proposal(self):
        pid = self.propose()
        self.store.approve(pid)
        self.assertIn("nginx", self.source(-1)[1])
        self.assertEqual(self.ctl("forget-episode", "-1", "--reason", "private")[0], 0)
        self.run_it(pid, success=False)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.episodes.count(), 1)

    def test_forgetting_the_subject_rewrites_the_memory(self):
        from modules.memory.forget_quotes import erase_quotes

        pid = self.store.propose("restart_service", {"service": CANARY})
        self.store.approve(pid)
        erase_quotes("sarah", [CANARY])
        self.assertNotIn(CANARY, str(self.rows()))


class Snapshot(Case):
    def setUp(self):
        super().setUp()
        from modules.memory import episode_source
        from modules.soul import personality_growth

        self.growth, self.file = personality_growth, self.root / "her.tar"
        self.turn()
        sha = episode_source.digest("kept elsewhere")
        for kind, ref in (("action", "p1"), ("archive", '{"index": "/nowhere", "rowid": 1}'),
                          ("file", '{"path": "/home/x/private.md", "start": 1, "count": 1}')):
            self.episodes.record("note", f"from {kind}", origin=(kind, ref, sha))

    def move(self):
        from modules.snapshot import actions, install

        actions.export(self.file, self.growth)
        os.environ["SARAH_STATE_DIR"] = str(self.root / "other")
        _clear_episodic_store_cache()
        install.install(self.file, self.growth)
        self.episodes = get_episodic_store("sarah")

    def members(self, file=None):
        import tarfile

        with tarfile.open(file or self.file) as tar:
            return {m.name: tar.extractfile(m).read() for m in tar.getmembers()}

    def test_passages_and_links_move_and_a_file_link_is_cleared_and_named(self):
        from modules.snapshot import actions

        self.move()
        self.assertIn(SAID, self.source()[1])
        kinds = [row["origin_kind"] for row in sorted(self.episodes.retrieve(), key=lambda row: row["id"])]
        self.assertEqual(kinds, ["talk", "action", "archive", None])
        first = self.members()
        self.assertNotIn(b"private.md", b"".join(first.values()))
        self.assertIn(b"links from episodes to files on this computer", first["MANIFEST.json"])
        again = self.root / "again.tar"
        actions.export(again, self.growth)
        second = self.members(again)
        for name in set(first) - {"MANIFEST.json"}:
            self.assertEqual(first[name], second[name], name)
        with actions.opened(again, self.growth) as (manifest, _):
            self.assertIn("  1 passages of talks behind those memories", actions.described(manifest))

    def test_a_forgotten_passage_is_not_in_a_later_snapshot(self):
        from modules.snapshot import actions

        self.assertEqual(self.ctl("forget-episode", "1", "--reason", "private")[0], 0)
        actions.export(self.file, self.growth)
        members = self.members()
        self.assertNotIn("state/sarah/passages.jsonl", members)
        self.assertNotIn(CANARY.encode(), b"".join(members.values()))

    def test_a_passage_that_is_not_the_hashed_one_is_refused(self):
        import hashlib
        import json
        from modules.snapshot import Refused, actions, archive

        actions.export(self.file, self.growth)
        members = self.members()
        name = "state/sarah/passages.jsonl"
        members[name] = members[name].replace(CANARY.encode(), b"changedwords")
        manifest = json.loads(members["MANIFEST.json"])
        for entry in manifest["files"]:
            if entry["path"] == name:
                entry.update(bytes=len(members[name]), sha256=hashlib.sha256(members[name]).hexdigest())
        manifest["seal"] = actions._seal(manifest)
        members["MANIFEST.json"] = json.dumps(manifest).encode()
        with open(self.root / "bad.tar", "wb") as stream:
            archive.write(stream, members)
        with self.assertRaisesRegex(Refused, "hash"), actions.opened(self.root / "bad.tar", self.growth):
            pass


if __name__ == "__main__":
    unittest.main()
