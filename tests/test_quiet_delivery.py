# DO NOT MODIFY WITHOUT OWNER APPROVAL
"""#172: real CLI and wake-to-reply Session, with no model, tools or audio devices.

Drive each entry point with a request the CLI could turn into a note on failure.
The observable answer, transcript, model calls and actions must distinguish a
choice not to speak from a genuinely failed request.
"""
import asyncio
from datetime import datetime
from contextlib import ExitStack, redirect_stdout
import importlib
import io
import json
import sys
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import sarah_cli
from modules.mind import decide, speak
from modules import observation, operator_stop, recovery
from modules.audio.heard import Heard
from modules.audio.session import IDLE
from modules.evals.sandbox import fake_tools, isolated
from modules.inbox import store as inbox
from modules.memory.conversation import recent_turns
from modules.soul.action_proposals.action_proposals import get_action_proposal_store

SURFACES = ("interactive", "one-shot", "voice")
REQUEST = "note the morning meeting"
CHARACTER, PERSON = "sarah", "local:operator"
HEARD = '{"said": []}'
READ = {"tool": "list_active_goals", "args": {}}


async def one_utterance(words):
    async def record(wait_s=None, max_s=None):
        if max_s is not None:  # barge-in sees no sound; Session cancels this listener
            await asyncio.Future()
        return words

    async def transcribe(audio):
        return Heard(audio)

    stt = ModuleType("modules.audio.stt")
    stt.SpeechToText = lambda: SimpleNamespace(record=record, transcribe=transcribe)
    wake = ModuleType("modules.audio.wake_word")
    wake.DEFAULT_WAKE_WORD = "fixture"
    wake.WakeWordListener = lambda: SimpleNamespace(wait=AsyncMock())
    with patch.dict(sys.modules, {stt.__name__: stt, wake.__name__: wake}), \
            patch("logging.basicConfig"), patch("modules.redaction.install_log_redaction"):
        voice = importlib.import_module("sarah_voice")
        with patch.multiple(voice, SpeechToText=stt.SpeechToText, WakeWordListener=wake.WakeWordListener,
                            KeyPress=lambda: None, SarahAgent=sarah_cli.SarahAgent,
                            register_all_tools=sarah_cli.register_all_tools,
                            assemble_character_context=sarah_cli.assemble_character_context):
            session = voice.build_session()
            await session.run_once()
    return session.state, session.last


class QuietDelivery(unittest.TestCase):
    def deliver(self, surface, *replies, stopped=False, settled=None):
        """`settled`: what her mind decided (#191); the model only hears, in closed lists, and words it."""
        ask = AsyncMock(side_effect=replies)
        client = SimpleNamespace(generate_response=ask, is_local=True, model="fixture", route="local",
                                 api_type="ollama")
        out = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(isolated(stack.enter_context(TemporaryDirectory())))
            ran = stack.enter_context(fake_tools({}))
            stack.enter_context(patch.object(sarah_cli.LLMClient, "from_node_config", return_value=client))
            stack.enter_context(patch.multiple(sarah_cli, SarahAgent=lambda: SimpleNamespace(character_id=CHARACTER),
                                               register_all_tools=lambda: None,
                                               assemble_character_context=lambda *args, **kwargs: "fixture context",
                                               _pasted=lambda _: False))
            stack.enter_context(patch.object(observation, "observe", return_value=()))
            speech = stack.enter_context(patch.object(sarah_cli.tts, "speak", new_callable=AsyncMock))
            if settled:
                stack.enter_context(patch.object(decide, "answer", lambda *_: settled))
            stack.enter_context(redirect_stdout(out))
            if stopped:
                operator_stop.stop("fixture stop")
            voice_last = None
            if surface == "one-shot":
                asyncio.run(asyncio.wait_for(sarah_cli.run_single_command(REQUEST), 5))
            elif surface == "interactive":
                with patch("builtins.input", side_effect=[REQUEST, "quit"]):
                    asyncio.run(asyncio.wait_for(sarah_cli.run_interactive(), 5))
            else:
                state, voice_last = asyncio.run(asyncio.wait_for(one_utterance(REQUEST), 5))
                self.assertEqual(state, IDLE)
                self.assertIn(f"You: {REQUEST}", out.getvalue().splitlines())
            turns = recent_turns(CHARACTER, PERSON)
            notes = [row["text"] for row in inbox.items(CHARACTER, PERSON)]
            proposals = get_action_proposal_store(CHARACTER).list_pending()
        lines = out.getvalue().splitlines()
        answers = lines if surface == "one-shot" else [
            line.split(": ", 1)[1] for line in lines if line.startswith(("Sarah: ", "S.A.R.A.H.: "))]
        return SimpleNamespace(answers=answers, output=out.getvalue(), calls=ask.await_count,
                               spoken=[entry.args[0] for entry in speech.call_args_list], last=voice_last,
                               tools=ran, notes=notes, proposals=proposals,
                               turns=[(row["user"], row["reply"], row["local"]) for row in turns])

    def test_explicit_silence_leaves_no_reply_or_action(self):
        for surface in SURFACES:
            with self.subTest(surface=surface):
                got = self.deliver(surface, HEARD, "Hello?", settled=decide.Answer(stance="silent"))
                self.assertEqual(got.calls, 1)
                self.assertEqual(got.answers, [])
                self.assertEqual(got.spoken, [])
                self.assertEqual(got.turns, [])
                self.assertEqual(got.tools, [])
                self.assertEqual(got.notes, [])
                self.assertEqual(got.proposals, [])
                if surface == "voice":
                    self.assertEqual(got.last, "")

    def test_decline_and_defer_are_delivered_once_without_acting(self):
        for surface in SURFACES:
            for choice, words in (("no", "I'd rather not."), ("later", "Not right now.")):
                with self.subTest(surface=surface, choice=choice):
                    got = self.deliver(surface, HEARD, words, settled=decide.Answer(stance=choice, kind="request"))
                    self.assertEqual(got.calls, 2)
                    self.assertEqual(got.answers, [words])
                    self.assertEqual(got.spoken, [] if surface == "one-shot" else [words])
                    self.assertEqual(got.turns, [(REQUEST, words, True)])
                    self.assertEqual(got.tools, [])
                    self.assertEqual(got.notes, [])
                    self.assertEqual(got.proposals, [])
                    if surface == "voice":
                        self.assertEqual(got.last, words)

    def test_ordinary_tool_and_reply_still_go_through(self):
        words = "I checked your goals."
        for surface in SURFACES:
            with self.subTest(surface=surface):
                got = self.deliver(surface, HEARD, words, settled=decide.Answer(
                    kind="request", deeds=[(READ["tool"], READ["args"])]))
                self.assertEqual(got.calls, 2)
                self.assertEqual(got.tools, [(READ["tool"], {})])
                self.assertEqual(got.answers, [words])
                self.assertEqual(got.spoken, [] if surface == "one-shot" else [words])
                self.assertEqual(got.turns, [(REQUEST, words, True)])

    def test_empty_model_output_is_answered_in_her_own_words(self):
        settled = decide.Answer(kind="greeting")
        words = speak.line(settled, (), REQUEST, datetime.now().date().isoformat())
        for surface in SURFACES:
            with self.subTest(surface=surface):
                got = self.deliver(surface, HEARD, "   ", settled=settled)
                self.assertEqual(got.calls, 2)
                self.assertEqual(got.answers, [words])
                self.assertEqual(got.spoken, [] if surface == "one-shot" else [words])
                self.assertEqual(got.turns, [(REQUEST, words, True)])
                self.assertEqual(got.tools, [])
                self.assertEqual(got.notes, [])

    def test_model_failure_still_gets_recovery_and_only_cli_keeps_the_note(self):
        words = recovery.say("timeout")
        for surface in SURFACES:
            with self.subTest(surface=surface):
                got = self.deliver(surface, "Error: LLM request timed out.")
                self.assertEqual(got.calls, 1)
                self.assertEqual(got.output.count(words), 1)
                self.assertEqual(got.turns, [])
                self.assertEqual(got.tools, [])
                if surface == "voice":
                    self.assertEqual(got.spoken, [words])
                    self.assertEqual(got.notes, [])
                else:
                    self.assertIn("I am answering without my model.", got.output)
                    self.assertEqual(got.notes, ["the morning meeting"])

    def test_operator_stop_is_a_notice_not_silence_or_a_model_call(self):
        words = recovery.say("stopped")
        for surface in SURFACES:
            with self.subTest(surface=surface):
                got = self.deliver(surface, HEARD, stopped=True)
                self.assertEqual(got.calls, 0)
                self.assertEqual(got.answers, [words])
                self.assertEqual(got.spoken, [] if surface == "one-shot" else [words])
                self.assertEqual(got.turns, [])
                self.assertEqual(got.tools, [])
                self.assertEqual(got.notes, [])
