"""#193 acceptance: one day of his with no internet and no model, in two processes with a restart between.

Run as a program (`test_offline_day.py morning|evening FOLDERS`) it lives half of the day and prints what
happened as JSON. The state root is SARAH_STATE_DIR. SHOW_DAY=1 prints the day."""
import asyncio
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FILES = {
    "notes/boiler.md": "# Boiler\nThe boiler was serviced in May. Ada has the receipt.\n",
    "notes/winter.md": "Check the boiler pilot light before frost.\nBleed the radiators.\n",
    "notes/shopping.txt": "milk\nbread\nlamp oil\n",
    "notes/old.txt": "an old list nobody needs\n",
    "notes/plan.md": "Paint the shed.\nThen the gate.\n",
    "notes/kettle.md": "The blue kettle leaks.\n",
    "notes/budget.csv": "item,cost\nkettle,20\n",
    "notes/recipes.md": "Soup: leeks, potatoes.\n",
    "notes/garden.md": "Plant garlic in October.\n",
    "notes/books.txt": "Return the library books.\n",
    "notes/archive/2025.md": "Nothing of note.\n",
    "work/meeting.md": "Ada wants the draft on Friday.\n",
}
PROJECTS = {"lantern": "# TODO\n- [ ] fix the wick\n", "boat": "# TODO\n- [ ] caulk the hull\n"}
MORNING = (
    "good morning", "what's new in notes?", "find the file called boiler", "list my md files",
    "search my files for kettle", "which files mention Ada?", "read shopping.txt",
    "what do my notes say about the boiler?",
    "find everything about the boiler and write me a summary and save it in my notes folder",
    "how is lantern doing?", "which projects have uncommitted work?", "Add a goal: keep an eye on the disk space.",
    "add milk to my list", "run the tests worker", "is any job running?")
EVENING = (
    "how did the tests job go?", "read the report of the tests job", "what is on my list",
    "what are your goals", "how are you?", "please move plan.md to archive", "where is plan.md?", "undo the last move",
    "where is plan.md?", "bin old.txt", "look up the newest Blender version", "I read plan.md last night",
    "stop the tests job", "thanks", "good night")
APPROVE = ("please move plan.md to archive", "undo the last move")  # he says yes to these, at the command line
OUTPUT = "42 tests OK\n"
OWNER = "local:operator"


def refuse_the_network() -> list:
    """Every socket except AF_UNIX raises; returns what was tried."""
    tried = []

    def guarded(real):
        def connect(sock, address):
            if sock.family == socket.AF_UNIX:
                return real(sock, address)
            tried.append(str(address))
            raise OSError(101, "Network is unreachable")
        return connect

    def unresolved(host, *args, **kwargs):
        tried.append(str(host))
        raise socket.gaierror(-3, "Temporary failure in name resolution")

    for name in ("connect", "connect_ex"):
        setattr(socket.socket, name, guarded(getattr(socket.socket, name)))
    socket.getaddrinfo = unresolved
    return tried


async def ticks(agent, seconds):
    """The daemon's own tick loop on a clock that moves one second per tick."""
    from agents import baseAgent
    from modules.health import RuntimeHealth
    from modules.inner_world import daemon as inner_world_daemon
    from modules.system import notifications

    real_sleep, real_time, clock = asyncio.sleep, time.clock_gettime, [0.0]
    agent.watchdog = Mock()
    agent.inner_world = inner_world_daemon.start("sarah")
    agent.soul.mental_state.drives.purpose = 0.9

    async def next_second(delay):
        if delay != 1.0:
            return await real_sleep(delay)
        if others := asyncio.all_tasks() - {asyncio.current_task()}:
            await asyncio.wait(others, timeout=10)
        clock[0] += 1
        if clock[0] >= seconds:
            raise asyncio.CancelledError

    def boot_time(which):
        return 1000.0 + clock[0] if which == time.CLOCK_BOOTTIME else real_time(which)

    with patch.object(time, "clock_gettime", boot_time), patch.object(asyncio, "sleep", next_second), \
            patch.object(baseAgent, "cap_daemon_log"), patch.object(notifications, "send_notification"):
        agent.stateMachine._setup_scheduler()
        try:
            await baseAgent._tick_loop(agent, RuntimeHealth(agent.stateMachine.llm_client, "sarah"))
        except asyncio.CancelledError:
            pass


def approve() -> str:
    """His yes to what waits: `sarah_ctl.py approve` and `run`, as he types them."""
    import sarah_ctl
    from modules.soul.action_proposals import get_action_proposal_store

    pending, out = get_action_proposal_store("sarah").list_pending(), io.StringIO()
    if not pending:
        return "nothing waits"
    waiting = pending[-1]["id"]
    for command in ("approve", "run"):
        with patch("sys.argv", ["sarah_ctl", command, waiting]), patch("sys.stdout", out), \
                patch("sys.stderr", out):
            sarah_ctl.main()
    return out.getvalue()


def _say(agent, text: str) -> dict:
    from modules.context import character_scope
    from modules.mind import talk
    from modules.tools.tool_orchestrator import ToolOrchestrator

    hands = ToolOrchestrator(None, agent=agent)
    with character_scope("sarah", OWNER):
        reply = asyncio.run(talk.answer(agent, hands, None, text))
    exchange = hands.exchange or {"heard": [], "deeds": []}
    return {"said": text, "heard": [f"{h['kind']} {h['deed']}".strip() for h in exchange["heard"]],
            "deeds": [f"{tool} {state}" for tool, _, state, _ in exchange["deeds"]], "reply": reply}


def live(half: str) -> dict:
    tried = refuse_the_network()
    from agents.sarah import SarahAgent
    from modules import ollama_key
    from modules.llmClient import LLMClient
    from modules.soul.goals.goals import get_goal_store
    from modules.tools.init_tools import register_all_tools
    from modules.workers import store as jobs

    asked = []

    async def no_model(self, *args, **kwargs):
        asked.append("model")
        raise AssertionError("a model was asked")

    register_all_tools()
    agent, day = SarahAgent(), []
    with patch.object(LLMClient, "generate_response", no_model), \
            patch.object(LLMClient, "generate_decision", no_model), \
            patch.object(ollama_key, "read", return_value="no-such-key"):
        for text in MORNING if half == "morning" else EVENING:
            day.append(_say(agent, text))
            if text in APPROVE:
                day[-1]["then"] = approve()
            if text == "run the tests worker":
                until = time.monotonic() + 20
                while any(job["state"] in jobs.LIVE for job in jobs.jobs()) and time.monotonic() < until:
                    time.sleep(0.1)
        if half == "morning":
            asyncio.run(ticks(agent, 900))
    goals = get_goal_store("sarah").list_active(limit=None)
    return {"day": day, "asked": asked, "tried": tried,
            "goals": {goal["title"]: goal.get("origin") for goal in goals},
            "home": sorted(path.name for path in Path(os.environ["SARAH_STATE_DIR"]).rglob("inner_world.json")),
            "jobs": [(job["worker"], job["state"], job["code"]) for job in jobs.jobs()]}


def _prepare(root: Path) -> tuple:
    state, folders = root / "home" / ".sarah", root / "his"
    for name, text in FILES.items():
        path = folders / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C"]
    for name, todo in PROJECTS.items():
        project = folders / "work" / name
        project.mkdir()
        (project / "TODO.md").write_text(todo)
        for command in (["init", "-q"], ["add", "TODO.md"], ["commit", "-qm", "start"]):
            subprocess.run([*git, str(project), *command], check=True, timeout=30)
        (project / "draft.txt").write_text("not committed\n")
    state.mkdir(parents=True)
    worker = {"run": [sys.executable, "-c", f"print({OUTPUT.strip()!r})"], "in": str(folders), "minutes": 1,
              "what": "Runs the tests.", "changes": False}
    (state / "hive_config.json").write_text(json.dumps(
        {"model": "gemma4:e4b", "api_type": "ollama", "inner_world": {"enabled": True}, "workers": {"tests": worker}}))
    return state, folders


class OfflineDay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        state, cls.folders = _prepare(root)
        env = {**os.environ, "SARAH_STATE_DIR": str(state), "HOME": str(root / "home")}
        shared = ("from modules.files import shared; import sys; "
                  "[shared.share(p, False, write=True) for p in sys.argv[1:]]")
        cls.run_in(env, "-c", shared, str(cls.folders / "notes"), str(cls.folders / "work"))
        cls.halves = [json.loads(cls.run_in(env, __file__, half).splitlines()[-1]) for half in ("morning", "evening")]
        cls.day = [row for half in cls.halves for row in half["day"]]
        cls.state = state
        if os.environ.get("SHOW_DAY"):
            for number, row in enumerate(cls.day, 1):
                print(f"\n{number}. HIS: {row['said']}\n   heard: {row['heard']}\n   deeds: {row['deeds']}\n"
                      f"   READ: " + row["reply"].replace("\n", "\n         "), file=sys.stderr)

    @staticmethod
    def run_in(env, *args):
        done = subprocess.run([sys.executable, "-B", *args], env=env, capture_output=True, text=True, timeout=300,
                              cwd=Path(__file__).resolve().parents[1])
        if done.returncode:
            raise AssertionError(done.stderr[-4000:])
        return done.stdout

    def reply(self, said: str, nth: int = 0) -> str:
        return [row["reply"] for row in self.day if row["said"] == said][nth]

    def test_thirty_messages_are_answered_with_no_model_and_no_traceback(self):
        self.assertEqual(len(self.day), 30)
        for row in self.day:
            with self.subTest(said=row["said"]):
                self.assertTrue(row["reply"])
                self.assertNotIn("Traceback", row["reply"] + row.get("then", ""))
        self.assertEqual([half["asked"] for half in self.halves], [[], []])

    def test_search_and_read_show_what_the_files_hold(self):
        self.assertIn("kettle.md:1: The blue kettle leaks.", self.reply("search my files for kettle"))
        self.assertIn("meeting.md:1: Ada wants the draft", self.reply("which files mention Ada?"))
        self.assertIn("milk\nbread\nlamp oil", self.reply("read shopping.txt"))
        self.assertIn("lantern", self.reply("how is lantern doing?"))
        self.assertIn("fix the wick", self.reply("how is lantern doing?"))

    def test_every_line_of_the_written_report_stands_in_its_file(self):
        text = (self.folders / "notes" / "report-boiler.md").read_text()
        rows = re.findall(r"^\d{4}-\d\d-\d\d  (.+?):(\d+): (.+)$", text, re.MULTILINE)
        self.assertEqual(len(rows), 3)
        for path, number, sentence in rows:
            self.assertIn(sentence, Path(path).read_text().splitlines()[int(number) - 1])

    def test_the_worker_ran_and_its_receipt_is_of_what_it_printed(self):
        report = self.reply("read the report of the tests job")
        self.assertIn("exit code 0", report)
        self.assertIn(f"sha256 of the full output {hashlib.sha256(OUTPUT.encode()).hexdigest()}", report)
        self.assertIn("42 tests OK", report)

    def test_moved_and_taken_back_only_on_his_yes_and_nothing_else_touched(self):
        self.assertIn("approval", self.reply("please move plan.md to archive"))
        self.assertIn("notes/archive/plan.md", self.reply("where is plan.md?"))
        self.assertNotIn("archive", self.reply("where is plan.md?", 1))
        self.assertTrue((self.folders / "notes" / "plan.md").is_file())
        self.assertIn("approval", self.reply("bin old.txt"))
        self.assertTrue((self.folders / "notes" / "old.txt").is_file())

    def test_the_internet_is_named_only_where_it_is_needed(self):
        for row in self.day:
            with self.subTest(said=row["said"]):
                needed = row["said"].startswith("look up")
                self.assertEqual("internet" in row["reply"].casefold(), needed)

    def test_her_home_and_his_goal_went_on_and_outlived_the_restart(self):
        morning, evening = self.halves
        self.assertIn("inner_world.json", morning["home"])
        self.assertEqual(evening["jobs"], [["tests", "done", 0]])
        news = "\n".join(row["reply"] for row in evening["day"])
        self.assertIn("memory and disks are fine", news)  # she worked his goal while he was away
        title = next(title for title, origin in morning["goals"].items() if "disk space" in title and origin != "self")
        self.assertIn(title, evening["goals"])
        self.assertIn(title, self.reply("what are your goals"))
        self.assertIn("milk", self.reply("what is on my list"))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("morning", "evening"):
        print(json.dumps(live(sys.argv[1]), default=str))
    else:
        unittest.main()
