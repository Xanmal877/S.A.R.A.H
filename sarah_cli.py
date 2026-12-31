import asyncio
import sys

from agents.sarah import SarahAgent
from modules import usage
from modules.audio.tts import tts
from modules.context import assemble_character_context
from modules.llmClient import LLMClient
from modules.memory import remember
from modules.redaction import install_log_redaction
from modules.soul.identity_state.identity_state import active_person_id
from modules.tools.init_tools import register_all_tools
from modules.tools.tool_orchestrator import ToolOrchestrator

LOCAL_OPERATOR_PERSON_ID = "local:operator"


def show_saved(orchestrator):
    """One dim line for each fact this request saved without asking (#125)."""
    saved = orchestrator.saved
    if not isinstance(saved, list) or not saved:
        return
    dim, plain = ("\x1b[2m", "\x1b[0m") if sys.stdout.isatty() else ("", "")
    for line in remember.lines(orchestrator.character_id, saved):
        print(f"{dim}{line}{plain}")


async def run_interactive():
    print("=== S.A.R.A.H. Resident AI System ===")
    print("Type 'exit' or 'quit' to leave.")

    # Initialize Agent and LLM
    agent = SarahAgent()
    llm_client = LLMClient.from_node_config()
    orchestrator = ToolOrchestrator(llm_client, agent=agent)
    register_all_tools()

    while True:
        try:
            user_input = input("\nYou: ")
            if user_input.lower() in ["exit", "quit"]:
                break
            if not user_input.strip():
                continue

            print("S.A.R.A.H. is thinking...", end="\r")
            active_person_id.set(LOCAL_OPERATOR_PERSON_ID)
            with usage.purpose("chat"):
                response = await orchestrator.process_request(
                    user_input, system_context=assemble_character_context(
                        agent, local_model=orchestrator.local_data_allowed, request=user_input)
                )
            print(f"S.A.R.A.H.: {response}")
            show_saved(orchestrator)
            await tts.speak(response)

        except (KeyboardInterrupt, EOFError):
            print()
            break
        except Exception as e:
            print(f"Error: {e}")

async def run_single_command(command):
    agent = SarahAgent()
    llm_client = LLMClient.from_node_config()
    orchestrator = ToolOrchestrator(llm_client, agent=agent)
    register_all_tools()

    active_person_id.set(LOCAL_OPERATOR_PERSON_ID)
    with usage.purpose("chat"):
        response = await orchestrator.process_request(command, system_context=assemble_character_context(
            agent, local_model=orchestrator.local_data_allowed, request=command))
    print(response)
    show_saved(orchestrator)

USAGE = """usage: sarah_cli.py [question ...]

With a question, Sarah answers it once and exits; without one, she chats until
'quit', Ctrl-C or end of input. Operator commands are in sarah_ctl.py --help."""

if __name__ == "__main__":
    install_log_redaction()
    if sys.argv[1:] in (["-h"], ["--help"]):
        print(USAGE)
    elif len(sys.argv) > 1:
        # Combine all arguments into a single command string
        cmd = " ".join(sys.argv[1:])
        asyncio.run(run_single_command(cmd))
    else:
        asyncio.run(run_interactive())
