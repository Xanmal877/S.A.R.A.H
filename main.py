# ===============================
# DEMO USAGE
# ===============================

import asyncio
import signal
import sys

from agents.sarah import SarahAgent
from modules.llmClient import LLMClient
from modules.memory.json_file_store import StateBusy, daemon_lock
from modules.redaction import install_log_redaction
# Register the tool layer before the loop starts. modules/tools/init_tools.py
# auto-registers all 88 tools on import - but nothing in the daemon's import
# chain ever imported it, so the daemon's registry was EMPTY and every tool
# call the autonomous loop made failed with "Tool not found in registry."
# She could observe nothing and act on nothing. (The CLI and voice
# entrypoints call register_all_tools() explicitly; the daemon never did.)
import modules.tools.init_tools  # noqa: F401 - import side effect registers all tools


async def main():
    install_log_redaction()
    # Create S.A.R.A.H agent
    sarah = SarahAgent()

    # Startup diagnostic: configure reasoning runtime + whether its model
    # tag is cloud-routed. Pure config inspection - no network calls, no
    # prompt content (see LLMClient.describe_runtime).
    print("=== S.A.R.A.H Agent System Demo ===")
    print(LLMClient.from_node_config().describe_runtime())
    print(f"Personality: {sarah.personalityModule.personalityType}")
    print(f"Role: {sarah.personalityModule.role}")
    print(f"Strategy: {sarah.personalityModule.strategy}")
    print("=" * 40)
    
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, task.cancel)
    try:
        await sarah.Run()
    except asyncio.CancelledError:
        print(f"\n{sarah.characterName} shutting down...")

if __name__ == "__main__":
    try:
        with daemon_lock():
            asyncio.run(main())
    except StateBusy as e:
        print(f"Not starting: {e}.", file=sys.stderr)
        sys.exit(1)