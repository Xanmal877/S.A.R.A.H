"""scripts/run_tests.py on small planted suites (#123): no fault may pass."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "run_tests.py"
HEAD = "import os, signal, socket, subprocess, sys, time, unittest\n"


def case(body):
    return HEAD + "class T(unittest.TestCase):\n    def test_it(self):\n" + "".join(
        f"        {line}\n" for line in body.split("\n"))


SWALLOWED = "try:\n    socket.create_connection(('192.0.2.1', 80), 1)\nexcept OSError:\n    pass"

PLANTED = {
    "assert": (case("self.assertEqual(1, 2)"), "AssertionError: 1 != 2"),
    "subtest": (case("with self.subTest(n=1):\n    self.fail('inside')"), "AssertionError: inside"),
    "import": ("import no_such_module\n", "No module named 'no_such_module'"),
    "empty": ("import unittest\n", "ran no test"),
    "exit": (case("os._exit(0)"), "died with exit code 0 before reporting"),
    "crash": (case("os.kill(os.getpid(), signal.SIGKILL)"), "died with exit code -9"),
    "late": (HEAD + "import atexit\natexit.register(os._exit, 3)\n" + case("pass"),
             "died with exit code 3 after reporting"),
    "setup": (case("pass") + "    @classmethod\n    def setUpClass(cls):\n        1 / 0\n",
              "ZeroDivisionError"),
    "network": (case(SWALLOWED), "tried the network: 192.0.2.1:80"),
    "lookup": (case("try:\n    socket.getaddrinfo('example.com', 80)\nexcept OSError:\n    pass"),
               "tried the network: lookup of example.com"),
    "model_port": (case(SWALLOWED.replace("192.0.2.1', 80", "127.0.0.1', 11434")),
                   "tried the network: 127.0.0.1:11434"),
    "child_network": (case(f"subprocess.run([sys.executable, '-c', 'import socket\\n' + "
                           f"{SWALLOWED!r}], check=True)"), "tried the network: 192.0.2.1:80"),
}


class RunTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "tests").mkdir()

    def plant(self, name, text):
        path = self.root / "tests" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)

    def command(self, *options):
        return [sys.executable, "-B", str(RUNNER), "--root", str(self.root), *options]

    def environment(self):
        return {**os.environ, "XDG_CACHE_HOME": str(self.root), "TMPDIR": str(self.root)}

    def run_suite(self, *options):
        return subprocess.run(self.command(*options), env=self.environment(),
                              capture_output=True, text=True, timeout=60)

    def assert_gone(self, pid):
        for _ in range(100):
            try:
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            except FileNotFoundError:
                return
            if state == "Z":
                return
            time.sleep(0.02)
        os.kill(pid, signal.SIGKILL)
        self.fail(f"process {pid} survived")

    def test_passing_files_are_counted_and_isolated(self):
        home = ("self.assertEqual(os.environ['SARAH_STATE_DIR'], os.environ['HOME'] + '/.sarah')\n"
                "open(os.environ['HOME'] + '/mine', 'x').close()\n"
                "socket.create_server(('127.0.0.1', 0)).close()")
        for name in ("a", "b"):
            self.plant(f"test_{name}.py", case(home))
        result = self.run_suite("--jobs", "2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"Ran 2 tests in [\d.]+ s\nOK\n$")

    def test_every_planted_fault_fails_the_run(self):
        def one(item):
            name, (text, expected) = item
            self.plant(f"test_{name}.py", text)
            return name, expected, self.run_suite("-p", f"test_{name}.py", "--jobs", "2")

        with ThreadPoolExecutor(4) as pool:
            for name, expected, result in pool.map(one, PLANTED.items()):
                with self.subTest(name):
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn(expected, result.stdout)
                    self.assertIn("\nFAILED (", result.stdout)

    def test_a_test_discovery_finds_but_no_file_run_reaches_fails(self):
        self.plant("test_top.py", case("pass"))
        self.plant("deeper/__init__.py", "")
        self.plant("deeper/test_below.py", case("pass"))
        result = self.run_suite()
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("test_below.T.test_it: not run", result.stdout)

    def test_no_matching_file_fails(self):
        result = self.run_suite("-p", "test_absent.py")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("discovery found no test", result.stdout)

    def hang(self):
        """A test that never ends, with a child in a session of its own."""
        self.plant("test_hang.py", case(
            "child = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"
            f"with open({str(self.root / 'pid')!r}, 'w') as handle:\n"
            "    handle.write(f'{child.pid}\\n')\n"
            "time.sleep(60)"))

    def test_a_hung_file_is_killed_with_its_children(self):
        self.hang()
        result = self.run_suite("--file-timeout", "1")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("test_hang.py: hung: killed after 1 s", result.stdout)
        self.assert_gone(int((self.root / "pid").read_text()))

    def test_stopping_the_runner_kills_what_it_started(self):
        self.hang()
        pid = self.root / "pid"
        with subprocess.Popen(self.command(), env=self.environment(),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as runner:
            self.addCleanup(runner.kill)
            deadline = time.monotonic() + 20
            while not (pid.exists() and pid.read_text().endswith("\n")):
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            runner.terminate()
            self.assertEqual(runner.wait(10), 128 + signal.SIGTERM)
        self.assert_gone(int(pid.read_text()))


if __name__ == "__main__":
    unittest.main()
