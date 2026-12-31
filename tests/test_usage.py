"""Model usage is counted, shown and limited; a usage limit makes autonomous use back off (#101)."""
import asyncio
import contextlib
from datetime import date, timedelta
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

from mainAgent import SarahStateMachine
from modules import llmClient
from modules.llmClient import LLMClient

try:
    from modules import usage
except ImportError:  # The old-behaviour test must run on code without the module.
    usage = None

ROOT = Path(__file__).resolve().parents[1]
ANSWER = '{"final_answer": "ready"}'


def _refused(status=429, headers=None):
    response = SimpleNamespace(status_code=status, headers=headers or {})
    return requests.exceptions.HTTPError(f"{status} Client Error", response=response)


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, SARAH_STATE_DIR=str(self.root)))
        self.sent = 0
        self.reply = {"response": ANSWER, "done": True, "prompt_eval_count": 11, "eval_count": 7}
        self.enterContext(patch.object(LLMClient, "_request_local", side_effect=self.answer))
        self.client = LLMClient(model="gemma4:31b-cloud")

    def answer(self, *args, **kwargs):
        self.sent += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def ask(self, purpose="autonomous", client=None, prompt="x"):
        with usage.purpose(purpose):
            return (client or self.client)._sync_generate(prompt)

    def saved(self):
        return json.loads((self.root / "usage.json").read_text(encoding="utf-8"))

    def rows(self):
        return self.saved()["days"][date.today().isoformat()]

    def row(self, purpose="autonomous"):
        (found,) = [row for key, row in self.rows().items() if key.endswith("|" + purpose)]
        return found


class _Clock(_Fixture):
    def setUp(self):
        super().setUp()
        self.now = time.time()
        clock = SimpleNamespace(time=lambda: self.now, monotonic=time.monotonic,
                                sleep=time.sleep, time_ns=time.time_ns)
        self.enterContext(patch.object(usage, "time", clock))

    def later(self, minutes):
        self.now += minutes * 60


def _machine(client):
    machine = SarahStateMachine.__new__(SarahStateMachine)
    machine.llm_client = client
    machine.agent = SimpleNamespace(characterName="Sarah", character_id="sarah")
    machine.reflection_scheduler = None
    machine.orchestrator_timeout_s = 30
    machine._goal_focus = lambda: (None, "")
    machine._autonomous_world_state = lambda request=None: "context"
    machine._report_reflection = lambda text, goal: None
    return machine


class OldBehaviour(_Fixture):
    def test_ten_refused_rounds_do_not_send_ten_requests(self):
        self.reply = _refused()
        machine = _machine(self.client)

        async def rounds():
            for _ in range(10):
                await machine._do_reflection()

        asyncio.run(rounds())
        self.assertEqual(self.sent, 1)


class Counting(_Fixture):
    def test_each_route_reports_its_own_token_fields(self):
        llama = {"choices": [{"message": {"content": ANSWER}}],
                 "usage": {"prompt_tokens": 3, "completion_tokens": 4}}
        codex = ["data: " + json.dumps({"type": "response.output_text.done", "text": ANSWER}),
                 "data: " + json.dumps({"type": "response.completed",
                                        "response": {"usage": {"input_tokens": 5, "output_tokens": 6}}})]
        cases = (("ollama", "gemma4:31b-cloud", "_request_local", self.reply, (11, 7)),
                 ("ollama", "gemma4:e4b", "_request_local", self.reply, (11, 7)),
                 ("openai", "local.gguf", "_request_local", llama, (3, 4)),
                 ("ollama-cloud", "gemma4:31b", "_request_ollama_cloud", self.reply, (11, 7)),
                 ("openai-codex", "luna", "_request_codex", codex, (5, 6)),
                 ("hermes", "luna", "_request_codex", codex, (5, 6)))
        for api_type, model, request, body, tokens in cases:
            with self.subTest(api_type=api_type, model=model), patch.object(LLMClient, request, return_value=body):
                client = LLMClient(model=model, api_type=api_type)
                self.ask("chat", client)
                row = self.rows()[f"{api_type}:{client.route}|{model}|chat"]
                self.assertEqual((row["requests"], row["input_tokens"], row["output_tokens"]), (1, *tokens))

    def test_vision_is_its_own_purpose(self):
        LLMClient(model="gemma4:e4b")._sync_generate_vision("describe", "aW1n")
        self.assertEqual((self.row("vision")["input_tokens"], self.row("vision")["output_tokens"]), (11, 7))

    def test_a_missing_or_strange_usage_field_counts_no_tokens(self):
        for strange in ({}, {"prompt_eval_count": "9", "eval_count": True},
                        {"prompt_eval_count": -1, "eval_count": [2]}, {"eval_count": 10 ** 30}):
            self.reply = {"response": ANSWER, **strange}
            self.assertEqual(self.ask("chat"), ANSWER)
        llama = {"choices": [{"message": {"content": ANSWER}}], "usage": "none"}
        with patch.object(LLMClient, "_request_local", return_value=llama):
            self.assertEqual(self.ask("chat", LLMClient(model="m.gguf", api_type="openai")), ANSWER)
        self.assertEqual(sum(row["input_tokens"] + row["output_tokens"] for row in self.rows().values()), 0)

    def test_failures_are_counted_by_kind(self):
        for reply in (_refused(429), _refused(401), _refused(500), requests.exceptions.Timeout(),
                      requests.exceptions.ConnectionError()):
            self.reply = reply
            self.ask("chat")
        self.assertEqual(self.row("chat")["failures"],
                         {"limit": 1, "auth": 1, "other": 1, "timeout": 1, "connect": 1})

    def test_an_unknown_caller_is_other_and_the_autonomous_round_says_so(self):
        self.client._sync_generate("x")
        asyncio.run(_machine(self.client)._do_reflection())
        self.assertEqual({key.rsplit("|", 1)[1] for key in self.rows()}, {"other", "autonomous"})

    def test_an_async_call_keeps_the_callers_purpose(self):
        with usage.purpose("chat"):
            asyncio.run(self.client.generate_decision("x"))
        self.assertEqual(self.row("chat")["requests"], 1)

    def test_the_estimate_is_a_quarter_of_the_characters(self):
        self.ask(prompt="x" * 400)
        self.assertEqual(self.row()["estimated_input_tokens"], 100)

    def test_no_text_or_key_reaches_the_file(self):
        self.reply = {"response": "SECRET-REPLY", "done": True}
        with patch("modules.ollama_key.read", return_value="SECRET-KEY"), \
                patch.object(LLMClient, "_request_ollama_cloud", return_value=self.reply):
            self.ask("chat", LLMClient(model="gemma4:31b", api_type="ollama-cloud"), "SECRET-PROMPT")
        self.assertNotIn("SECRET", (self.root / "usage.json").read_text())

    def test_each_day_is_separate_and_sixty_are_kept(self):
        start = date.today()
        for offset in (-61, -60, -59, 0):
            day = start + timedelta(days=offset)
            fake = type("Day", (date,), {"today": classmethod(lambda cls, d=day: d)})
            with patch.object(usage, "date", fake):
                self.ask()
        self.assertEqual(sorted(self.saved()["days"]),
                         [(start - timedelta(days=59)).isoformat(), start.isoformat()])

    def test_a_broken_file_is_set_aside_and_replies_go_on(self):
        for content in (b"{not json", b"[1]", b"\xff\xfe"):
            (self.root / "usage.json").write_bytes(content)
            self.assertEqual(self.ask("chat"), ANSWER)
            self.assertEqual(self.row("chat")["requests"], 1)
        self.assertEqual(len(list(self.root.glob("usage.json.unreadable-*"))), 3)

    def test_wrong_shapes_inside_the_file_are_ignored(self):
        (self.root / "usage.json").write_text(json.dumps(
            {"days": {date.today().isoformat(): {"a|b|chat": "text"}, "x": 3}, "pauses": {"r": {"until": "z"}}}))
        self.assertEqual(self.ask("chat"), ANSWER)
        self.assertEqual(usage.report()[-1], "limits: none")

    def test_a_stuck_writer_does_not_hold_back_a_reply(self):
        with open(self.root / "usage.json.lock", "w") as lock, patch.object(usage, "LOCK_WAIT_S", 0.05):
            fcntl.flock(lock, fcntl.LOCK_EX)
            started = time.monotonic()
            self.assertEqual(self.ask("chat"), ANSWER)
        self.assertLess(time.monotonic() - started, 2)

    def test_a_set_limit_that_cannot_be_counted_stops_the_request(self):
        usage.set_limits({"autonomous_requests": 5})
        (self.root / "usage.json").mkdir()
        self.assertEqual(self.ask(), usage.NOT_COUNTABLE)
        self.assertEqual(self.ask("chat"), ANSWER)

    def test_two_processes_lose_no_count_and_share_a_limit(self):
        code = ("from modules import usage\n"
                "from modules.llmClient import LLMClient\n"
                "usage.LOCK_WAIT_S = 30\n"
                "for _ in range(20):\n"
                "    usage.metered(usage.Call(LLMClient(), 'x'), lambda: 'ok', lambda reply: None)\n")
        for limit, expected in ((None, 40), (50, 50)):
            if limit:
                usage.set_limits({"all_requests": limit})
            both = [subprocess.Popen([sys.executable, "-B", "-c", code], cwd=ROOT) for _ in range(2)]
            self.assertEqual([child.wait(timeout=90) for child in both], [0, 0])
            self.assertEqual(sum(row["requests"] for row in self.rows().values()), expected)


class Limits(_Fixture):
    def test_the_autonomous_limit_stops_autonomous_only(self):
        usage.set_limits({"autonomous_requests": 2})
        replies = [self.ask() for _ in range(4)]
        self.assertEqual(replies, [ANSWER, ANSWER, usage.AUTONOMOUS_LIMIT, usage.AUTONOMOUS_LIMIT])
        self.assertEqual([self.ask("chat"), self.sent], [ANSWER, 3])

    def test_the_token_limit_counts_what_the_server_reported(self):
        usage.set_limits({"autonomous_tokens": 18})
        self.assertEqual([self.ask(), self.ask()], [ANSWER, usage.AUTONOMOUS_LIMIT])

    def test_only_the_all_limit_stops_chat_and_says_why(self):
        usage.set_limits({"all_requests": 1})
        self.ask("chat")
        from modules.tools.tool_orchestrator import ToolOrchestrator
        with usage.purpose("chat"):
            reply = asyncio.run(ToolOrchestrator(self.client).process_request("hello"))
        self.assertIn("daily request limit set by the operator", reply)
        self.assertEqual([self.ask(), self.sent], [usage.ALL_LIMIT, 1])

    def test_the_next_day_starts_again(self):
        usage.set_limits({"all_requests": 1})
        self.ask()
        next_day = date.today() + timedelta(days=1)
        tomorrow = type("Day", (date,), {"today": classmethod(lambda cls: next_day)})
        with patch.object(usage, "date", tomorrow):
            self.assertEqual(self.ask(), ANSWER)

    def test_a_round_at_the_limit_reports_limit_which_is_not_broken(self):
        usage.set_limits({"autonomous_requests": 0})
        machine = _machine(self.client)
        machine.reflection_scheduler = SimpleNamespace(_reflection_status="ok")
        self.assertIsNone(asyncio.run(machine._do_reflection()))
        self.assertEqual((machine.reflection_scheduler._reflection_status, self.sent), ("limit", 0))
        from modules.watchdog import component_outcomes
        self.assertFalse(component_outcomes({"reflection_status": "limit"})[0])

    def test_a_broken_limits_file_stops_autonomous_use_only(self):
        for content in ("{no", '{"all_requests": "5"}'):
            (self.root / "usage_limits.json").write_text(content)
            self.assertEqual([self.ask(), self.ask("chat")], [usage.NOT_COUNTABLE, ANSWER])
            self.assertIn("unreadable", usage.limit_line())


class Pauses(_Clock):
    def refuse(self, headers=None, purpose="autonomous"):
        self.reply = _refused(headers=headers)
        return self.ask(purpose)

    def waits(self, minutes):
        """Nothing is sent just before `minutes` are over."""
        before = self.sent
        self.later(minutes - 0.1)
        self.assertEqual(self.ask(), usage.PAUSED)
        self.assertEqual(self.sent, before)
        self.later(0.2)

    def test_the_pauses_grow_and_allow_one_try_each(self):
        self.refuse()
        for minutes in (15, 30, 60, 60):
            self.waits(minutes)
            self.assertEqual(self.refuse(), llmClient.USAGE_LIMIT)
        self.assertEqual(self.sent, 5)

    def test_a_second_request_waits_for_the_one_try(self):
        self.refuse()
        self.later(16)

        def during(*args, **kwargs):
            self.assertEqual(self.ask(), usage.PAUSED)
            return {"response": ANSWER}

        with patch.object(LLMClient, "_request_local", side_effect=during):
            self.assertEqual(self.ask(), ANSWER)

    def test_chat_may_try_and_a_success_clears_the_pause(self):
        self.refuse()
        self.assertEqual(self.refuse(purpose="chat"), llmClient.USAGE_LIMIT)
        self.assertEqual(next(iter(self.saved()["pauses"].values()))["strikes"], 1)
        self.reply = {"response": ANSWER}
        self.ask("chat")
        self.assertEqual([self.ask(), self.saved()["pauses"]], [ANSWER, {}])

    def test_the_server_may_ask_for_longer_up_to_six_hours(self):
        for headers, minutes in (({"Retry-After": "7200"}, 120), ({"Retry-After": "999999"}, 360),
                                 ({"Retry-After": "5"}, 15), ({"Retry-After": "soon"}, 15),
                                 ({"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}, 15)):
            with self.subTest(headers=headers):
                (self.root / "usage.json").unlink(missing_ok=True)
                self.refuse(headers)
                self.waits(minutes)

    def test_another_route_is_not_paused(self):
        self.refuse()
        self.reply = {"response": ANSWER}
        self.assertEqual(self.ask(client=LLMClient(model="gemma4:e4b")), ANSWER)

    def test_the_pause_is_kept_across_a_restart_and_shown(self):
        self.refuse()
        code = ("from modules import usage\nfrom modules.llmClient import LLMClient\n"
                "print(usage.held(LLMClient(model='gemma4:31b-cloud')))")
        child = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, capture_output=True,
                               text=True, timeout=60)
        self.assertIn("paused", child.stdout)
        self.assertIn("pause: autonomous requests on ollama:cloud until", "\n".join(usage.report()))

    def test_the_round_that_meets_the_limit_reports_limit(self):
        self.reply = _refused()
        machine = _machine(self.client)
        machine.reflection_scheduler = SimpleNamespace(_reflection_status="ok")
        self.assertIsNone(asyncio.run(machine._do_reflection()))
        self.assertEqual(machine.reflection_scheduler._reflection_status, "limit")


class Priority(_Fixture):
    def run_both(self, wait_s, stop=None):
        order = []

        async def scenario():
            release = asyncio.Event()

            async def chat():
                with usage.purpose("chat"):
                    await release.wait()
                    order.append("chat")

            async def autonomous():
                with usage.purpose("autonomous"):
                    order.append(await self.client.generate_decision("x"))

            first = asyncio.create_task(chat())
            await asyncio.sleep(0)
            second = asyncio.create_task(autonomous())
            await asyncio.sleep(0.4)
            order.append(f"sent {self.sent}")
            release.set()
            await asyncio.wait_for(asyncio.gather(first, second), 5)

        with patch.object(usage, "CHAT_WAIT_S", wait_s), \
                patch("modules.operator_stop.refusal", return_value=stop):
            asyncio.run(scenario())
        return order

    def test_autonomous_waits_until_the_chat_is_done(self):
        self.assertEqual(self.run_both(30), ["sent 0", "chat", ANSWER])

    def test_it_waits_only_so_long(self):
        self.assertEqual(self.run_both(0.1), [ANSWER, "sent 1", "chat"])

    def test_a_stop_during_the_wait_sends_nothing(self):
        self.assertEqual(self.run_both(30, "Stopped by operator: test")[-1], "Stopped by operator: test")
        self.assertEqual(self.sent, 0)


class Operator(_Fixture):
    def ctl(self, *argv):
        import sarah_ctl
        out = io.StringIO()
        with patch.object(sys, "argv", ["sarah_ctl", *argv]), contextlib.redirect_stdout(out):
            self.assertEqual(sarah_ctl.main(), 0)
        return out.getvalue()

    def test_limits_are_off_until_the_operator_sets_them(self):
        self.assertEqual(usage.limits(), {})
        self.assertIn("autonomous requests 3, all requests 9",
                      self.ctl("usage", "limit", "--autonomous-requests", "3", "--all-requests", "9"))
        self.assertIn("autonomous tokens 100", self.ctl("usage", "limit", "--autonomous-tokens", "100"))
        self.assertIn("limits: none", self.ctl("usage", "limit", "--clear"))

    def test_the_table_is_by_day_and_purpose(self):
        self.ask(prompt="x" * 80)
        self.ask("chat")
        lines = self.ctl("usage", "--days", "1").splitlines()
        self.assertEqual(lines[1].split()[:6], [date.today().isoformat(), "autonomous", "1", "11", "20", "7"])
        self.assertEqual(lines[2].split()[1], "chat")

    def test_backups_carry_the_counts_and_limits(self):
        from modules import backup
        self.assertLessEqual({"usage.json", "usage_limits.json"}, set(backup.TOP_FILES))


if __name__ == "__main__":
    unittest.main()
