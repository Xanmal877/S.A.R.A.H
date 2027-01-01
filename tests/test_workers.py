"""A worker on a job, with real short processes (#188)."""
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from modules import operator_stop
from modules.hive import config as hive_config
from modules.workers import config, runner, store

ROOT = Path(__file__).resolve().parents[1]
CHILDREN = ("import subprocess,sys,time\n"
            "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
            "print(p.pid,flush=True); time.sleep(60)")


def py(code, **more):
    return {"run": [sys.executable, "-c", code], "in": "/", "minutes": 1, "what": "a test", **more}


def wait(done, seconds=10.0):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if found := done():
            return found
        time.sleep(0.05)
    raise AssertionError("timed out")


def gone(pid):
    return runner.identity(pid).get("state") in (None, "Z")


class Workers(unittest.TestCase):
    def setUp(self):
        self.state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(mock.patch.dict(os.environ, SARAH_STATE_DIR=self.state))
        self.settings = {"workers": {
            "ok": py("print('fine')"), "bad": py("import sys; print('no'); sys.exit(3)"),
            "slow": py("import time; time.sleep(60)"), "family": py(CHILDREN),
            "loud": py("print('x'*100000+'END')")}}
        self.enterContext(mock.patch.object(hive_config, "load_config", lambda: self.settings))
        self.enterContext(mock.patch.object(store, "GRACE_S", 1.0))
        self.addCleanup(self.stop_all)

    def stop_all(self):
        for job in store.jobs():
            store.stop(job["id"])

    def ended(self, job):
        return wait(lambda: (found := store.find(job["id"]))["state"] not in store.LIVE and found)


class Jobs(Workers):
    def test_done_and_failed_come_from_the_exit_code(self):
        good, bad = self.ended(store.start("ok")), self.ended(store.start("bad"))
        self.assertEqual((good["state"], good["code"], store.output(good)), ("done", 0, "fine\n"))
        self.assertEqual((bad["state"], bad["code"]), ("failed", 3))
        self.assertEqual(len(good["sha256"]), 64)

    def test_the_deadline_ends_it(self):
        real = store._record
        with mock.patch.object(store, "_record", lambda *a: {**real(*a), "minutes": 0.01}):
            found = self.ended(store.start("slow"))
        self.assertEqual((found["state"], found["why"]), ("failed", "it ran out of time"))

    def family(self):
        job = store.start("family")
        grandchild = int(wait(lambda: store.output(store.find(job["id"])).strip()))
        return job, grandchild

    def test_stop_ends_the_children_too(self):
        job, grandchild = self.family()
        self.assertEqual(store.stop(job["id"])["state"], "stopped")
        wait(lambda: gone(grandchild))

    def test_the_operator_stop_ends_it_and_refuses_a_new_one(self):
        job = store.start("slow")
        operator_stop.stop("enough")
        self.assertEqual(self.ended(job)["state"], "stopped")
        with self.assertRaises(store.Refused):
            store.start("ok")

    def test_a_killed_runner_is_lost_and_its_processes_end(self):
        job, grandchild = self.family()
        os.kill(runner.read(job["folder"] / "runner.json")["pid"], signal.SIGKILL)
        wait(lambda: store.find(job["id"])["state"] == "lost")
        wait(lambda: gone(grandchild))

    def test_a_pid_used_again_is_not_the_job(self):
        job = store.start("slow")
        real = runner.read(job["folder"] / "runner.json")
        other = {**real, "start": real["start"] - 1}
        runner.write(job["folder"] / "runner.json", other)
        self.assertEqual(runner.state(job["folder"]), "lost")
        runner.end_group(other, 0.1)
        self.assertTrue(runner.alive(real), "another process with that number is left alone")
        runner.write(job["folder"] / "runner.json", real)

    def test_it_outlives_the_process_that_started_it(self):
        code = ("from unittest import mock\nfrom modules.hive import config\nfrom modules.workers import store\n"
                f"with mock.patch.object(config, 'load_config', lambda: {self.settings!r}):\n"
                "    print(store.start('slow')['id'])")
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(store.find(done.stdout.strip())["state"], "running", done.stderr)

    def test_two_starts_at_once_run_one_at_a_time(self):
        found = []
        threads = [threading.Thread(target=lambda: found.append(store.start("slow"))) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(len({j["id"] for j in found}), 2)
        wait(lambda: sorted(j["state"] for j in store.jobs()) == ["queued", "running"])
        time.sleep(0.5)
        self.assertEqual(sorted(j["state"] for j in store.jobs()), ["queued", "running"])
        first = next(j for j in store.jobs() if j["state"] == "running")
        store.stop(first["id"])
        wait(lambda: any(j["state"] == "running" for j in store.jobs()))

    def test_only_the_end_of_long_output_is_kept(self):
        found = self.ended(store.start("loud"))
        kept = store.output(found)
        self.assertEqual((len(kept), found["bytes"]), (runner.KEEP_BYTES, 100004))
        self.assertTrue(kept.endswith("END\n"))

    def test_only_the_newest_finished_jobs_are_kept(self):
        with mock.patch.object(store, "KEEP", 2):
            for _ in range(4):
                self.ended(store.start("ok"))
            store._prune()
        self.assertEqual(len(store.jobs()), 2)


class Settings(Workers):
    def test_none_by_default_and_what_is_refused(self):
        self.assertNotIn("workers", hive_config.DEFAULT_CONFIG)
        self.assertEqual(config.problem("t", py("pass")), "")
        for run in (["a", "x{task}"], ["a", "{task}"], ["{task}"]):
            self.assertTrue(config.problem("t", {**py(""), "run": run}), run)
        self.assertEqual(config.problem("t", {**py(""), "run": ["a", "--", "{task}"]}), "")
        for spec in ({**py(""), "in": "nowhere"}, {**py(""), "minutes": 0}, {**py(""), "sudo": True}, []):
            self.assertTrue(config.problem("t", spec), spec)

    def test_the_task_is_one_argument_or_stdin(self):
        self.settings["workers"]["read"] = {**py("import sys; print(sys.stdin.read())"), "task": "stdin"}
        found = self.ended(store.start("read", "--rm -rf; $(x)"))
        self.assertEqual(store.output(found), "--rm -rf; $(x)\n")
        for worker, task in (("read", ""), ("read", "x" * 2001), ("ok", "x"), ("nobody", "")):
            with self.assertRaises(store.Refused):
                store.start(worker, task)


if __name__ == "__main__":
    unittest.main()
