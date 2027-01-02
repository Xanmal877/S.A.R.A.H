import contextlib
import importlib.util
import logging
import os
import subprocess
import sys


# ── Bootstrap: keep Discord dependencies isolated from system Python ───
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV_DIR = os.path.join(REPO_DIR, ".venv")
VENV_PYTHON = os.path.join(VENV_DIR, "bin", "python")
REQUIREMENTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "requirements.txt")


def _ensure_deps():
    """Refuse to start without the bot's dependencies; installing them is the operator's step."""
    required = ("discord", "dotenv", "ollama", "yt_dlp", "pytz")
    missing = [module for module in required if importlib.util.find_spec(module) is None]
    if missing:
        raise RuntimeError(
            "Discord dependencies are missing: "
            f"{', '.join(missing)}. "
            f"Create the venv with: {sys.executable} -m venv {VENV_DIR}, then install them with: "
            f"{VENV_PYTHON} -m pip install -r {REQUIREMENTS_PATH} (interpreter: {sys.executable})"
        )


_ensure_deps()


# ── Logging setup ─────────────────────────────────────────────────────
def _setup_logging():
    """Configure console + file logging (bot.log / bot-error.log)."""
    formatter = logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")

    root = logging.getLogger()
    root.setLevel(logging.INFO)

    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)

    normal = logging.FileHandler("bot.log", encoding="utf-8")
    normal.setFormatter(formatter)
    root.addHandler(normal)

    error = logging.FileHandler("bot-error.log", encoding="utf-8")
    error.setLevel(logging.ERROR)
    error.setFormatter(formatter)
    root.addHandler(error)


logger = logging.getLogger(__name__)
_setup_logging()

# ── Interactive .env setup ────────────────────────────────────────────
ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
if not os.path.exists(ENV_PATH) and not os.getenv("BotToken"):
    print("\n=== First-time setup ===")
    print("Create a Discord bot at https://discord.com/developers/applications\n")

    bot_token = input("Bot token: ").strip()
    chat_channel = input("Chat channel name [general]: ").strip() or "general"
    default_personality = input("Default personality [tama]: ").strip() or "tama"

    lines = []
    if bot_token:
        lines.append(f"BotToken={bot_token}")
    lines.append(f"ChatChannel={chat_channel}")
    lines.append(f"DefaultPersonality={default_personality}")

    with open(ENV_PATH, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[Bootstrap] Created {ENV_PATH}\n")

# ── Third-party imports (safe now that deps are guaranteed) ──────────
import asyncio
import json
import math
import random
import time
from collections import deque

import discord
import ollama
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv(ENV_PATH)

# S.A.R.A.H's Python package root (this file lives at <repo>/discord/main.py) -
# added so this bot can import the same soul/tool-orchestrator machinery
# Sarah's own daemon uses, rather than talking to Ollama directly with no
# identity/tools at all.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from modules import operator_stop, usage
from modules.llmClient import LLMClient
from modules.redaction import install_log_redaction
install_log_redaction()
usage.set_default_purpose("chat")
from modules.avatar.avatar_tools import avatar_move_to, avatar_play, avatar_say
from modules.memory.goal_tools import add_active_goal, complete_goal_titled
from modules.memory.identity_tools import (
    add_relationship_note,
    get_identity_summary,
    get_opinion,
)
from modules.context import character_scope
from modules.mind import speak, talk, who
from modules.inbox.tools import add_inbox_item, complete_inbox_item, list_inbox
from modules.soul.action_proposals.action_proposal_tools import list_pending_actions, propose_action
from modules.soul.person_profiles import get_person_profile_store
from modules.system.system_info import get_system_info
from modules.system.services import list_failed_services, restart_service, service_status
from modules.web.tools import look_up
from modules.tools.tool_orchestrator import ToolOrchestrator
from modules.tools.tool_registry import registry


# For him alone, in a private message. What changes his machine is only filed here and waits for his yes at home.
HIS_TOOLS = {tool.__name__: tool for tool in (
    add_inbox_item, complete_inbox_item, list_inbox, look_up, get_system_info, service_status,
    list_failed_services, restart_service, propose_action, list_pending_actions)}


def _register_discord_tools():
    """Register only the safe tools exposed to Discord.

    Importing the full system registry also imports optional desktop, audio,
    browser, and hive dependencies that Discord does not need.
    """
    tools = {
        "get_opinion": get_opinion,
        "add_relationship_note": add_relationship_note,
        "add_goal": add_active_goal,
        "complete_goal": complete_goal_titled,
        "get_identity_summary": get_identity_summary,
        "avatar_move_to": avatar_move_to,
        "avatar_say": avatar_say,
        "avatar_play": avatar_play,
        **HIS_TOOLS,
    }
    for name, function in tools.items():
        registry.register(name, function, function.__doc__ or "")


_register_discord_tools()

# Explicit allowlist for Discord - this bot is reachable by anyone in the
# server, not just a trusted local operator, so it gets the same treatment
# as modules/hive/server.py's SUPPORTED_TYPES: a small, deliberate subset of
# the tool registry, never run_command/install_package/browser/containers/etc.
# Enforced in ToolOrchestrator itself (allowed_tools=...), not just by what's
# imported here.
DISCORD_ALLOWED_TOOLS = {
    "get_opinion",
    "add_relationship_note", "add_goal", "complete_goal", "get_identity_summary",
    "avatar_move_to", "avatar_say", "avatar_play",
}


# ── External dependency health checks ─────────────────────────────────
def _check_ollama():
    """Check if Ollama is running locally."""
    import urllib.request

    try:
        urllib.request.urlopen("http://localhost:11434", timeout=2)
        return True
    except Exception:
        return False


def _check_ffmpeg():
    """Check if ffmpeg is installed on the system."""
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True, timeout=10)
        return True
    except Exception:
        return False


def _offer_open(url: str, name: str):
    """Ask user if they want to open a download page."""
    try:
        response = input(f"Open {name} download page in browser? [y/N]: ").strip().lower()
        if response in ("y", "yes"):
            import webbrowser

            webbrowser.open(url)
            print(f"[Bootstrap] Opened {url}")
    except (EOFError, KeyboardInterrupt):
        pass


# Replies use this node's configured model (~/.sarah/hive_config.json), like
# every other entry point; OllamaModel names a local Ollama model instead.
DEFAULT_MODEL = os.getenv("OllamaModel") or None

if DEFAULT_MODEL and not _check_ollama():
    print("\n⚠️  Ollama is not running on http://localhost:11434")
    print(f"   OllamaModel={DEFAULT_MODEL} needs Ollama for AI responses.")
    _offer_open("https://ollama.com/download", "Ollama")
    print("   Start Ollama and try again.\n")

if not _check_ffmpeg():
    print("\n⚠️  ffmpeg is not installed or not in PATH")
    print("   The MusicCog needs ffmpeg for voice channel audio playback.")
    _offer_open("https://ffmpeg.org/download.html", "ffmpeg")
    print("   Install ffmpeg and try again.\n")

# ── Ollama model bootstrap ─────────────────────────────────────────────
def _ensure_ollama_model(model_name: str):
    """Report whether the model is installed. Downloading one is the operator's decision."""
    try:
        response = ollama.list()
        models = []
        if hasattr(response, "models"):
            models = [getattr(m, "model", str(m)) for m in response.models]
        elif isinstance(response, dict):
            models = [m.get("model", m.get("name", "")) for m in response.get("models", [])]

        if any(model_name == m or model_name in m for m in models):
            print(f"[Bootstrap] Ollama model '{model_name}' is available")
            return
        print(f"[Bootstrap] Ollama model '{model_name}' is not installed. Replies will fail until "
              f"the operator installs it: ollama pull {model_name}")
    except Exception as e:
        print(f"[Bootstrap] Warning: could not check for '{model_name}': {e}")


def reply_client(model_name):
    if model_name:
        return LLMClient(model=model_name, api_type="ollama")
    return LLMClient.from_node_config()


if DEFAULT_MODEL:
    _ensure_ollama_model(DEFAULT_MODEL)
else:
    print(f"[Bootstrap] {reply_client(None).describe_runtime()}")

# ── Personality Configuration ────────────────────────────────────────
PERSONALITIES = {
    "tama": {
        "model": DEFAULT_MODEL,
        "names": ["tama", "tamaneko"],
    },
    "saki": {
        "model": DEFAULT_MODEL,
        "names": ["saki", "autumn"],
    },
    # No name calls her: she answers only his private messages until she gets her own place here.
    "sarah": {
        "model": DEFAULT_MODEL,
        "names": [],
    },
}


# ── Reply budget ─────────────────────────────────────────────────────
class ReplyBudget:
    WINDOW = 3600

    def __init__(self, per_member, per_server, concurrent, clock=time.monotonic):
        self.per_member, self.per_server, self.concurrent = per_member, per_server, concurrent
        self.clock = clock
        self.in_flight = 0
        self.used, self.told = {}, {}

    def admit(self, member, server):
        """(True, None) takes a slot that release() returns; (False, notice or None) refuses."""
        now = self.clock()
        records, waits = [], []
        for key, limit in ((("member", member), self.per_member), (("server", server), self.per_server)):
            used = self.used.setdefault(key, deque())
            while used and now - used[0] >= self.WINDOW:
                used.popleft()
            if len(used) >= limit:
                waits.append(used[0] + self.WINDOW - now)
            records.append(used)
        if waits:
            if now - self.told.get(member, float("-inf")) < self.WINDOW:
                return False, None
            self.told[member] = now
            minutes = math.ceil(max(waits) / 60)
            logger.info("Reply limit reached for member %s; about %d min left", member, minutes)
            return False, f"I've reached my reply limit for now. I can answer again in about {minutes} min."
        if self.in_flight >= self.concurrent:
            return False, None
        self.in_flight += 1
        for used in records:
            used.append(now)
        return True, None

    def release(self):
        self.in_flight -= 1


def _positive_env(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value > 0:
        return value
    logger.warning("%s must be a positive whole number; using %d", name, default)
    return default


reply_budget = ReplyBudget(
    _positive_env("SARAH_DISCORD_MEMBER_PER_HOUR", 20),
    _positive_env("SARAH_DISCORD_SERVER_PER_HOUR", 100),
    _positive_env("SARAH_DISCORD_CONCURRENT", 2),
)


# ── Utility: Generate AI response via the real S.A.R.A.H brain ────────
async def GenerateResponse(message, personality_id: str, model_name: str):
    """
    This character's own mind (modules/mind) hears the message, decides and acts
    through the gated tool registry (see DISCORD_ALLOWED_TOOLS); the model only
    translates and speaks. personality_id is the character_id, so "tama" and
    "saki" keep their own mood and records.

    The *caller's* identity (active_person_id) is bound from message.author.id
    (trusted application boundary) as "discord:{message.author.id}", or as the owner
    for the account in BotOwnerId in a private message to Sarah. The model
    never selects it, and message.author.display_name is presentation metadata
    only, never an identity key. A message in a server is public: nothing is
    told there that is kept about a person.
    """
    author = getattr(message, "author", None)
    author_id = getattr(author, "id", None)
    guild = getattr(message, "guild", None)
    admitted, notice = reply_budget.admit(author_id, guild.id if guild else author_id)
    if not admitted:
        return notice
    try:
        from modules import recovery
        llm_client = recovery.watch(reply_client(model_name))
        recovery.forget()
        person_id = who.on_discord(personality_id, author_id, guild is None, os.getenv("BotOwnerId"))
        him = person_id == who.OWNER_PERSON_ID
        orchestrator = ToolOrchestrator(
            llm_client,
            character_id=personality_id,
            character_name=personality_id.capitalize(),
            allowed_tools=DISCORD_ALLOWED_TOOLS | (set(HIS_TOOLS) if him else set()),
            leaves_machine=True,
        )
        with character_scope(personality_id, person_id):
            if person_id and not him:
                try:
                    get_person_profile_store(personality_id).upsert_profile(
                        person_id, display_name=getattr(author, "display_name", None) or "",
                        source="discord-author", confidence=0.8,
                    )
                except (OSError, ValueError):
                    logger.warning("Could not save the caller's profile; replying without it")
            reply = await talk.answer(None, orchestrator, llm_client, message.content, public=guild is not None)
        # The stop's reason is the operator's own text and stays with him.
        return recovery.say("stopped", False) if reply.startswith(operator_stop.PREFIX) else reply
    except Exception:
        logger.exception("Error in GenerateResponse")
        return random.choice(speak.RULES["broke"])
    finally:
        reply_budget.release()


# ── Utility: Build game list for Discord activity ─────────────────────
def GenerateGameList():
    bot_directory = os.path.dirname(os.path.abspath(__file__))
    game_list_file = os.path.join(bot_directory, "DataFiles", "GameList.json")
    games = []

    try:
        with open(game_list_file) as file:
            gamelist = json.load(file)["games"]
            games.extend(gamelist)
    except FileNotFoundError:
        logger.warning("GameList.json not found: %s", game_list_file)
    except (json.JSONDecodeError, KeyError) as e:
        logger.warning("Error parsing GameList.json: %s", e)

    steam_directory = r"C:\Program Files (x86)\Steam\steamapps\common"
    if os.path.isdir(steam_directory):
        try:
            steam_games = [name for name in os.listdir(steam_directory) if os.path.isdir(os.path.join(steam_directory, name))]
            games.extend(steam_games)
        except Exception as e:
            logger.warning("Error accessing Steam directory: %s", e)

    return games


# ── Background task: Rotate Discord presence every 12 hours ──────────
async def SetActivity(client):
    while True:
        try:
            games = GenerateGameList()
            if not games:
                logger.info("No games found for activity rotation.")
                return

            game = random.choice(games)
            await client.change_presence(
                status=discord.Status.online,
                activity=discord.Game(name=game),
            )
            logger.info("Activity set to: %s", game)
            await asyncio.sleep(43200)  # 12 hours
        except Exception:
            logger.exception("Error in SetActivity")
            await asyncio.sleep(300)  # Retry in 5 min on error


DISCORD_LIMIT = 2000
MAX_REPLY_MESSAGES = 4


def reply_chunks(text: str, limit: int = DISCORD_LIMIT, most: int = MAX_REPLY_MESSAGES) -> list:
    """Discord refuses messages over 2000 characters: split at the last line
    break (or space) before the limit, and keep a long reply to a few messages."""
    chunks = []
    while text and len(chunks) < most:
        cut = len(text)
        if cut > limit:
            window = text[:limit + 1]
            cut = next((i for i in (window.rfind("\n", 1), window.rfind(" ", 1)) if i > 0), limit)
        chunks.append(text[:cut])
        text = text[cut:].lstrip()
    if text:
        chunks[-1] = chunks[-1][:limit - 20].rstrip() + "\n(reply shortened)"
    return chunks


async def send_reply(channel, text: str):
    for chunk in reply_chunks(text):
        await channel.send(chunk, allowed_mentions=discord.AllowedMentions.none())


# ── Unified bot class ────────────────────────────────────────────────────
class EchoBot:
    def __init__(self, token, chatChannel, default_personality):
        self.client = commands.Bot(
            command_prefix=["!"],
            case_insensitive=True,
            intents=discord.Intents.all(),
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False),
        )
        self.token = token
        self.chatChannel = chatChannel
        self.default_personality = default_personality
        self.current_personality = default_personality
        self._activity_task = None
        self._answering = set()
        self.his_id = (os.getenv("BotOwnerId") or "").strip() or None
        self.cog_manager = CogManager(self.client)

        self.client.event(self.on_ready)
        self.client.event(self.on_message)

        @self.client.tree.error
        async def _on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
            await self._handle_app_command_error(interaction, error)

    async def _handle_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        """Friendly user-facing message for slash command failures."""
        if isinstance(error, app_commands.CommandNotFound):
            return

        if isinstance(error, app_commands.MissingPermissions):
            message = f"❌ You need the {', '.join(error.missing_permissions)} permission to use this."
        elif isinstance(error, app_commands.MissingRole):
            message = "❌ You don't have the required role to use this."
        elif isinstance(error, app_commands.CommandOnCooldown):
            message = f"⏳ Command on cooldown. Try again in {error.retry_after:.1f}s."
        elif isinstance(error, app_commands.CheckFailure):
            message = "❌ You do not have permission to use this command."
        elif isinstance(error, app_commands.CommandInvokeError):
            logger.error("Command %r raised: %s", interaction.command, error.original)
            message = "❌ Something went wrong while running this command."
        else:
            logger.error("Unhandled command error for %r: %s", interaction.command, error)
            message = "❌ Something went wrong while running this command."

        try:
            if not interaction.response.is_done():
                await interaction.response.send_message(message, ephemeral=True)
            else:
                await interaction.followup.send(message, ephemeral=True)
        except (discord.HTTPException, discord.NotFound):
            logger.exception("Could not send error response for command %r", interaction.command)

    def _detect_personality(self, text: str) -> str:
        """Return personality ID if text contains a personality trigger word."""
        text_lower = text.lower()
        for pid, config in PERSONALITIES.items():
            if any(name in text_lower for name in config["names"]):
                return pid
        return self.current_personality

    async def setup_hook(self):
        """Load cogs and sync commands after Discord authentication is ready."""
        await self.cog_manager.load_cogs()
        synced = await self.client.tree.sync()
        logger.info("Synced %d application commands", len(synced))

    async def on_ready(self):
        if self._activity_task is None or self._activity_task.done():
            self._activity_task = asyncio.create_task(SetActivity(self.client))
        logger.info("EchoBot logged in as %s", self.client.user)
        logger.info("Default personality: %s", self.default_personality)

    async def on_message(self, message):
        if message.author.bot or message.content.startswith("!"):
            return

        channel_name = message.channel.name if hasattr(message.channel, "name") else None
        content_lower = message.content.lower()

        # Detect which personality is being addressed
        personality_id = self._detect_personality(content_lower)
        # Only which character answers; GenerateResponse decides who he is (modules/mind/who.py).
        him = getattr(message, "guild", None) is None and str(message.author.id) == getattr(self, "his_id", None)
        if him and not any(name in content_lower for row in PERSONALITIES.values() for name in row["names"]):
            personality_id = "sarah"  # his private messages are hers unless he calls another
        model_name = PERSONALITIES[personality_id]["model"]

        # The chat channel always gets an answer, a named personality anywhere,
        # and other channels one message in six.
        if (him or channel_name == self.chatChannel or personality_id != self.current_personality
                or random.randrange(0, 6) == 0):
            await self._answer(message, personality_id, model_name)

    async def _answer(self, message, personality_id, model_name):
        """One reply at a time per person: what they send while theirs is still
        being written is skipped, so one member cannot queue up model calls."""
        author = message.author.id
        if author in self._answering:
            return
        self._answering.add(author)
        try:
            response = await GenerateResponse(message, personality_id, model_name)
            if response:
                await send_reply(message.channel, response)
        finally:
            self._answering.discard(author)


# ── Cog manager ───────────────────────────────────────────────────────
ALL_COGS = [
    "Cogs.ModerationCog",
    "Cogs.MusicCog",
    "Cogs.RPGCog",
    "Cogs.QuizCog",
]


class CogManager:
    def __init__(self, client):
        self.client = client

    async def load_cogs(self):
        await self.remove_cogs()

        # Load all cogs for the unified bot
        loaded = []
        for cog in ALL_COGS:
            try:
                await self.client.load_extension(cog)
                loaded.append(cog.split(".")[-1])
            except Exception as e:
                logger.warning("Failed to load %s: %s", cog, e)

        logger.info("Loaded cogs: %s", ", ".join(loaded) if loaded else "none")

    async def remove_cogs(self):
        for cog in ALL_COGS:
            with contextlib.suppress(commands.ExtensionNotLoaded):
                await self.client.unload_extension(cog)


# ── Entry point ───────────────────────────────────────────────────────
async def main():
    token = os.getenv("BotToken")
    chat_channel = os.getenv("ChatChannel", "general")
    default_personality = os.getenv("DefaultPersonality", "tama")

    if not token:
        print("❌ BotToken not found in .env")
        print("   Run the bot once interactively to create .env, or add BotToken=... manually")
        sys.exit(1)

    if default_personality not in PERSONALITIES:
        logger.warning("Unknown default personality '%s'. Falling back to 'tama'.", default_personality)
        default_personality = "tama"

    bot = EchoBot(token=token, chatChannel=chat_channel, default_personality=default_personality)
    logger.info("EchoBot starting. Default personality: %s", default_personality)
    await bot.client.start(bot.token)


if __name__ == "__main__":
    asyncio.run(main())
