"""Hive, model route, clock, screen grant and code version."""
import asyncio
from datetime import datetime, timedelta
import os
import subprocess
import time

from modules import ollama_key, recovery
from modules.doctor.finding import note, ok, plain_name, problem, warning
from modules.hive import config
from modules.llmClient import LLMClient, codex_sign_in, hermes_sign_in_status
from modules.perception import screen_grant

OLDEST_SANE_YEAR = 2026
SKEW_S = 300


def hive(env):
    parts = {"shared secret": config.SECRET_PATH, "certificate": config.TLS_CERT_PATH,
             "certificate key": config.TLS_KEY_PATH}
    present = [name for name, path in parts.items() if os.path.isfile(path)]
    if not present:
        return ok("The hive is off: no shared secret or certificate, so no peer can connect.")
    exposed = [name for name in present if name != "certificate" and os.stat(parts[name]).st_mode & 0o077]
    if exposed:
        return problem(f"Others can read the hive {' and '.join(exposed)}.",
                       "chmod 600 on hive_secret and hive_key.pem")
    missing = [name for name in parts if name not in present]
    if missing or not config.load_secret():
        return warning(f"The hive is half set up and stays off: missing {', '.join(missing) or 'a usable secret'}.",
                       "python3 sarah_hive_setup.py --help")
    return note("The hive is on: peers with the shared secret can connect.")


def _failure(kind, before=""):
    row = recovery.ROWS[kind]
    return problem(before + row.sentence, row.step or "sarah_ctl.py doctor --live")


def _sign_in(client):
    if client.api_type == "ollama-cloud":
        if ollama_key.read():
            return ok("An Ollama Cloud key is saved.")
        return _failure("ollama_key")
    ask = {"openai-codex": codex_sign_in, "hermes": hermes_sign_in_status}.get(client.api_type)
    if ask is None:
        return None
    state = ask()
    if state.startswith(("missing", "expired (")):
        return _failure(recovery.state(client, state))
    return ok("An OpenAI sign-in is saved.")


def model_route(env):
    client = LLMClient.from_node_config()
    if client.route == "unsupported":
        return _failure(recovery.state(client))
    where = "on this machine" if client.route == "local" else "a cloud model"
    found = [ok(f"Her voice is the model {plain_name(client.model.replace(':', '-'))} via {client.api_type}, {where}.")]
    if gaps := client.capability_gaps("decide"):
        found.append(warning(f"This model cannot make structured decisions: missing {', '.join(gaps)}."))
    if signed := _sign_in(client):
        found.append(signed)
    return found


def live_model(env):
    if not env.live:
        return []
    client = LLMClient.from_node_config()
    reply = asyncio.run(client.generate_response("Reply with the single word ok."))
    asked = "Because of --live, her voice (the configured model) was asked one request"
    if reply and not reply.startswith("Error"):
        return ok(f"{asked} and it answered.")
    return _failure(recovery.classify(reply or "Error:", client), f"{asked} and did not answer. ")


def _newest_change(env) -> float:
    return max((path.lstat().st_mtime for path in env.root.glob("state/*/*")), default=0.0)


def clock(env):
    now = datetime.now().astimezone()
    if now.year < OLDEST_SANE_YEAR:
        return problem(f"The clock says {now.year}, which cannot be right.", "timedatectl set-ntp true")
    if _newest_change(env) > time.time() + SKEW_S:
        return warning("Stored files are dated in the future, so the clock may be behind.",
                       "timedatectl set-ntp true")
    return ok(f"The clock reads {now:%Y-%m-%d %H:%M} in time zone {now.tzname()} (UTC{now:%z}).")


def screen(env):
    until = screen_grant.expires_at()
    if until is None:
        if os.path.lexists(env.root / "screen_grant.json"):
            return warning("The screen grant file is unreadable; nothing is captured.",
                           "sarah_ctl.py screen revoke")
        return ok("No screen grant: nothing on the screen is captured.")
    if until <= datetime.now():
        return note("The screen grant has expired; nothing is captured.", "sarah_ctl.py screen revoke")
    if until > datetime.now() + timedelta(hours=screen_grant.MAX_HOURS):
        return warning("The screen grant lasts longer than a grant can.", "sarah_ctl.py screen revoke")
    return note(f"Screen capture is allowed until {until:%Y-%m-%d %H:%M}, for a local model only.",
                "sarah_ctl.py screen revoke")


def _git(env, *args) -> str:
    return subprocess.run(["git", "--no-optional-locks", "-C", str(env.checkout), *args], check=True,
                          capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL).stdout


def code_version(env):
    if not (env.checkout / ".git").exists():
        return note("This copy of the code is not a git checkout, so its version is unknown.")
    version = _git(env, "rev-parse", "--short", "HEAD").strip()
    changed = len(_git(env, "status", "--porcelain").splitlines())
    if changed:
        return note(f"Code version {version}, with {changed} local changes.", "git status")
    return ok(f"Code version {version}, with no local changes.")


CHECKS = (hive, model_route, live_model, clock, screen, code_version)
