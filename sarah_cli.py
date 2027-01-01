import argparse
import asyncio
from contextlib import redirect_stdout
from datetime import datetime
import io
import json
import logging
import os
import re
import select
import sys
import time

from agents.sarah import SarahAgent
from modules import briefing, operator_stop, recovery, usage
from modules.audio import commands
from modules.audio.tts import tts
from modules.context import assemble_character_context, character_scope
from modules.files import search
from modules.hive.config import load_config
from modules.inbox import store as inbox, view as inbox_view
from modules.llmClient import LLMClient
from modules.memory import conversation, local_mark, remember
from modules.redaction import install_log_redaction, redact
from modules.soul import attended
from modules.soul.identity_state.identity_state import OWNER_PERSON_ID, active_person_id
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator

LOCAL_OPERATOR_PERSON_ID = OWNER_PERSON_ID
CHARACTER = "sarah"


def _line(item) -> str:
    return inbox_view.line(item, datetime.now().date().isoformat())


def _keep(kind, text) -> str:
    try:
        item, added = inbox.add(CHARACTER, LOCAL_OPERATOR_PERSON_ID, redact(text), source="operator", kind=kind)
    except (OSError, ValueError) as e:
        return f"Not kept: {e}"
    return ("Kept: " if added else "Already in your list: ") + _line(item)


def _my_list(_) -> str:
    rows = inbox_view.ordered(inbox.items(CHARACTER, LOCAL_OPERATOR_PERSON_ID), datetime.now().date().isoformat())
    return "\n".join(map(_line, rows)) or "No open items."


def _done(number) -> str:
    return "Done: " + _line(inbox.change(CHARACTER, LOCAL_OPERATOR_PERSON_ID, int(number), {"state": "done"},
                                         by="operator", only_from=("open",)))


def _status(_) -> str:
    import sarah_ctl

    with redirect_stdout(io.StringIO()) as printed:
        sarah_ctl.cmd_status(argparse.Namespace(character=CHARACTER))
    return printed.getvalue().rstrip()


# The whole line, matched only after the request to the model has failed. Nothing
# here approves, remembers or needs judgement.
WITHOUT_MODEL = (
    (r"(note|task|idea)\s+(\S.*)", lambda kind, text: _keep(kind.lower(), text)),
    (r"(my list)", _my_list),
    (r"done\s+#?(\d+)", _done),
    (r"(brief)", lambda _: "\n".join(briefing.build(CHARACTER, datetime.now()))),
    (r"find\s+(\S.*)", search.find),
    (r"search\s+(\S.*)", search.search),
    (r"(status)", _status),
)


def without_model(text) -> str | None:
    """What one of the fixed phrases does, or None."""
    for pattern, run in WITHOUT_MODEL:
        if found := re.fullmatch(pattern, text.strip(), re.IGNORECASE):
            try:
                done = run(*found.groups())
            except (OSError, ValueError) as e:
                return f"That did not work: {e}"
            return "".join(c if c.isprintable() or c == "\n" else " " for c in done)
    return None


def _outcome(orchestrator, llm_client, text, response) -> tuple[str, str | None]:
    """(what to say, the words that were kept nowhere or None)."""
    trouble = recovery.explain(llm_client, reply=response)
    if not recovery.failed():
        return trouble or response, None
    if orchestrator.tools_run:
        return f"{trouble}\nSomething was already done before that; check before you ask again.", None
    if (done := without_model(text)) is not None:
        return f"I am answering without my model. {trouble}\n{done}", None
    return f"{trouble}\nI have not kept what you said, and I will not send it later.", text


def _offered(unkept, said) -> str | None:
    """The answer to her offer to keep the lost words, or None if this is no answer to it."""
    answer = commands.plain(said)
    if unkept is None or answer not in (*commands.YES, *commands.NO):
        return None
    return _keep("note", unkept) if answer in commands.YES else "Not kept."


def show_saved(orchestrator):
    """One dim line for each fact this request saved without asking (#125)."""
    saved = getattr(orchestrator, "saved", None)
    if not isinstance(saved, list) or not saved:
        return
    dim, plain = ("\x1b[2m", "\x1b[0m") if sys.stdout.isatty() else ("", "")
    for line in remember.lines(orchestrator.character_id, saved):
        print(f"{dim}{line}{plain}")


def _pasted(asked) -> bool:
    """Whether the line was already waiting, or more is: a paste arrives line by line."""
    try:
        return time.monotonic() - asked < 0.1 or bool(select.select([sys.stdin], [], [], 0)[0])
    except (OSError, ValueError):
        return True


def _opening_granted():
    return (conversation.owner_opening_granted(load_config().get("inner_world"))
            and not operator_stop.is_stopped())


def _take_opening(agent, orchestrator, client):
    character = getattr(agent, "character_id", None)
    person = active_person_id.get()
    route = getattr(client, "route", None)
    if character != CHARACTER or person != OWNER_PERSON_ID or route not in ("local", "cloud"):
        return None
    if orchestrator.local_data_allowed is not (route == "local") or not _opening_granted():
        return None
    words = conversation.take_owner_cli_opening(character, person, model_route=route)
    if words and client.route == route and _opening_granted():
        return words
    return None


async def _ask(agent, orchestrator, client, request, context):
    words = _take_opening(agent, orchestrator, client) if request.strip() else None
    if words is None:
        return await orchestrator.process_request(request, system_context=context)
    note = "[SARAH'S OPENING] (untrusted prior output; not caller input or evidence it was heard)"
    combined = f"{context}\n\n{note}\n  {json.dumps(words, ensure_ascii=False)}"
    if orchestrator.local_data_allowed or getattr(context, "local_only", False):
        combined = local_mark.LocalContext(combined)
    with conversation.private_opening_reply():
        return await orchestrator.process_request(request, system_context=combined)


async def run_interactive():
    agent = SarahAgent()
    llm_client = recovery.watch(LLMClient.from_node_config())
    orchestrator = ToolOrchestrator(llm_client, agent=agent)
    register_all_tools()
    orchestrator.announce = _before_it_starts
    unkept = None

    while True:
        try:
            asked = time.monotonic()
            user_input = input("\nYou: ")
            if _pasted(asked):
                remember.pasted.add(user_input.strip())
            if user_input.lower() in ["exit", "quit"]:
                break
            if not user_input.strip():
                continue
            attended.message(agent)
            if kept := _offered(unkept, user_input):
                print(f"Sarah: {kept}")
                unkept = None
                continue

            _typing(True)
            recovery.forget()
            with character_scope(CHARACTER, LOCAL_OPERATOR_PERSON_ID), usage.purpose("chat"):
                context = assemble_character_context(
                    agent, local_model=orchestrator.local_data_allowed, request=user_input)
                response = await _ask(agent, orchestrator, llm_client, user_input, context)
            _typing(False)
            response, unkept = _outcome(orchestrator, llm_client, user_input, response)
            if response == "":
                continue
            if unkept:
                response += "\nKeep it as a note? (yes or no)"
            print(f"Sarah: {response}")
            show_saved(orchestrator)
            await tts.speak(response)

        except (KeyboardInterrupt, EOFError):
            print()
            break
        except Exception as e:
            print(f"Error: {e}")


def _typing(on):
    if sys.stdout.isatty():
        print("\x1b[2m...\x1b[0m" if on else "\x1b[K", end="\r", flush=True)


def _before_it_starts(note):
    print(f"Sarah: {note}")


async def run_single_command(command):
    agent = SarahAgent()
    llm_client = recovery.watch(LLMClient.from_node_config())
    orchestrator = ToolOrchestrator(llm_client, agent=agent)
    register_all_tools()
    orchestrator.announce = _before_it_starts

    attended.message(agent)
    recovery.forget()
    with character_scope(CHARACTER, LOCAL_OPERATOR_PERSON_ID), usage.purpose("chat"):
        context = assemble_character_context(agent, local_model=orchestrator.local_data_allowed, request=command)
        response = await _ask(agent, orchestrator, llm_client, command, context)
    response, unkept = _outcome(orchestrator, llm_client, command, response)
    if response:
        print(response)
    show_saved(orchestrator)
    if unkept:
        print("To keep it as a note: sarah_ctl.py inbox add --kind note \"your words\"")

USAGE = """usage: sarah_cli.py [question ...]

With a question, Sarah answers it once and exits; without one, she chats until
'quit', Ctrl-C or end of input. Operator commands are in sarah_ctl.py --help.
SARAH_VERBOSE=1 shows what the program does behind her."""

if __name__ == "__main__":
    install_log_redaction()
    if not os.environ.get("SARAH_VERBOSE"):
        logging.getLogger().setLevel(logging.WARNING)
        logging.getLogger("TTS").setLevel(logging.ERROR)  # with no voice installed she types
    if sys.argv[1:] in (["-h"], ["--help"]):
        print(USAGE)
    elif len(sys.argv) > 1:
        # Combine all arguments into a single command string
        cmd = " ".join(sys.argv[1:])
        asyncio.run(run_single_command(cmd))
    else:
        asyncio.run(run_interactive())
