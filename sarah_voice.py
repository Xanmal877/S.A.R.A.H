"""
Fully hands-free entry point: say "Hey Jarvis" (see modules/audio/wake_word.py
for why not "Hey Sarah" yet), speak your request, and Sarah answers out loud.
No keyboard required.

Usage: python3 sarah_voice.py
"""
import asyncio
import logging
import sys
import time

from agents.sarah import SarahAgent
from modules import operator_stop, quiet_hours, recovery, usage
from modules.audio import private_audio
from modules.audio.keys import KeyPress
from modules.audio.notes import InboxNotes
from modules.audio.session import Session
from modules.audio.stt import SpeechToText
from modules.audio.tts import spoken_to, tts
from modules.audio.wake_word import DEFAULT_WAKE_WORD, WakeWordListener
from modules.context import assemble_character_context
from modules.llmClient import LLMClient
from modules.mind import talk
from modules.redaction import install_log_redaction
from modules.soul import attended
from modules.soul.identity_state.identity_state import active_person_id
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator
from sarah_cli import show_saved

logging.basicConfig(level=logging.INFO)
install_log_redaction()

MIC_RETRY_S = 5.0


def build_session() -> Session:
    agent = SarahAgent()
    llm_client = recovery.watch(LLMClient.from_node_config())
    orchestrator = ToolOrchestrator(llm_client, agent=agent)
    register_all_tools()
    stt = SpeechToText()

    async def think(text):
        active_person_id.set("local:operator")
        attended.message(agent)
        recovery.forget()
        with usage.purpose("chat"):
            reply = await talk.answer(
                agent, orchestrator, llm_client, text, assemble_character_context(
                    agent, local_model=orchestrator.local_data_allowed, request=text))
        show_saved(orchestrator)
        if under := getattr(orchestrator, "under", ""):
            print(under)
            reply = orchestrator.aloud
        if reply and getattr(orchestrator, "lost", False) is not True and not reply.startswith(operator_stop.PREFIX):
            return reply
        return recovery.explain(llm_client, reply=reply) or reply

    return Session(stt, stt, tts, time.monotonic, think=think, waker=WakeWordListener(),
                   stop_all=lambda reason: operator_stop.stop(reason, by="voice"),
                   notes=InboxNotes(agent.character_id), keys=KeyPress(), quiet=quiet_hours.quiet)


async def main():
    # Redirected stdout is otherwise block-buffered, so nothing reaches a log until exit.
    sys.stdout.reconfigure(line_buffering=True)
    print(f"=== S.A.R.A.H. Voice Mode === (say \"{DEFAULT_WAKE_WORD.replace('_', ' ').title()}\" to talk, Ctrl+C to quit)")
    print("Space or Enter interrupts her. The line '[microphone open ...]' shows when she listens.")
    private_audio.sweep()
    spoken_to.set(True)
    session = build_session()
    while True:
        try:
            await session.run_once()
            if session.mic_failed:
                await asyncio.sleep(MIC_RETRY_S)
        except KeyboardInterrupt:
            break
        except Exception as error:
            logging.error("Voice loop error: %s", type(error).__name__)


if __name__ == "__main__":
    asyncio.run(main())
