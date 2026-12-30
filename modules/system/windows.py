import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time

logger = logging.getLogger("Windows")

XWAYLAND_ONLY = ("Partial list: X11/XWayland windows only. Native Wayland windows "
                 "(most KDE Plasma apps) are not shown.")

KWIN_HEADER = ("Windows (KWin, native and XWayland; no titles, because KWin can only "
               "hand them back through the system journal):")
KWIN_WAIT_SECONDS = 2.0

KWIN_SCRIPT = """for (const w of workspace.windowList()) {
    if (w.specialWindow || !w.normalWindow) continue;
    print(MARKER + JSON.stringify({resourceClass: w.resourceClass, pid: w.pid,
        desktop: (w.desktops || []).map(d => d.name), active: w === workspace.activeWindow}));
}
print(MARKER + "END");
"""

# Only the verdict is printed: KWin's print() lands in the user's journal, so no window or term may.
EXCLUDED_SCRIPT = """const terms = EXCLUDED_TERMS;
const excluded = workspace.windowList().some(w => !w.desktopWindow && !w.dock && w.minimized !== true &&
    [w.resourceClass, w.resourceName].some(name =>
        terms.some(term => String(name).toLowerCase().includes(term))));
print(MARKER + JSON.stringify({excluded: excluded}));
print(MARKER + "END");
"""


class KWinUnavailable(Exception):
    pass


def _command(argv):
    name = argv[0]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=5)
    except subprocess.TimeoutExpired:
        raise KWinUnavailable(f"{name} timed out")
    except OSError:
        raise KWinUnavailable(f"{name} could not be run")
    if result.returncode != 0:
        raise KWinUnavailable(f"{name} failed")
    return result.stdout


def _kwin_call(path, method, *args):
    return _command(["gdbus", "call", "--session", "--dest", "org.kde.KWin",
                     "--object-path", path, "--method", method, *args])


def _read_journal(marker, since):
    deadline = time.monotonic() + KWIN_WAIT_SECONDS
    while True:
        output = _command(["journalctl", "--user", "--since", since, "-o", "cat", "--no-pager"])
        # KWin's print() reaches the journal with a "js: " prefix.
        lines = [line.removeprefix("js: ") for line in output.split("\n")]
        found = [line[len(marker):] for line in lines if line.startswith(marker)]
        if "END" in found:
            return found[:found.index("END")]
        if time.monotonic() >= deadline:
            raise KWinUnavailable("no complete script output in the journal")
        time.sleep(0.1)


def _unload_script(plugin, script_path):
    calls = [("/Scripting", "org.kde.kwin.Scripting.unloadScript", plugin)]
    if script_path:
        calls.insert(0, (script_path, "org.kde.kwin.Script.stop"))
    for call in calls:
        try:
            _kwin_call(*call)
        except KWinUnavailable as e:
            logger.warning(f"KWin script cleanup failed: {e}")


def _run_kwin_script(source=KWIN_SCRIPT):
    token = secrets.token_hex(8)
    marker, plugin = f"SARAHWIN-{token} ", f"sarah-windows-{token}"
    descriptor, path = tempfile.mkstemp(prefix="sarah-kwin-", suffix=".js")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as script:
            script.write(source.replace("MARKER", json.dumps(marker)))
        since = f"@{int(time.time())}"
        script_path = None
        try:
            reply = _kwin_call("/Scripting", "org.kde.kwin.Scripting.loadScript", path, plugin)
            loaded = re.fullmatch(r"\((?:int32 )?(\d+),\)", reply.strip())
            if not loaded:
                raise KWinUnavailable("KWin did not load the script")
            script_path = f"/Scripting/Script{loaded[1]}"
            _kwin_call(script_path, "org.kde.kwin.Script.run")
            # run() returns before the script has executed, so read before unloading.
            return _read_journal(marker, since)
        finally:
            _unload_script(plugin, script_path)
    finally:
        os.remove(path)


def _format_window(record):
    try:
        window = json.loads(record)
        desktops = ", ".join(window["desktop"]) or "all"
        active = " [active]" if window["active"] else ""
        return f"{window['resourceClass']} pid={int(window['pid'])} desktop={desktops}{active}"
    except (ValueError, TypeError, KeyError, AttributeError):
        raise KWinUnavailable("malformed script output")


def _kwin_windows():
    if not shutil.which("gdbus"):
        raise KWinUnavailable("gdbus is not installed")
    lines = [_format_window(record) for record in _run_kwin_script()]
    return "\n".join([KWIN_HEADER, *(lines or ["none"])])


def excluded_window_open(terms) -> bool:
    """Whether a window that is not minimized, on any desktop, has a class or name
    containing one of `terms`. Raises KWinUnavailable when KWin cannot say."""
    if not shutil.which("gdbus"):
        raise KWinUnavailable("gdbus is not installed")
    # Lower-cased terms cannot contain MARKER, which is substituted afterwards.
    source = EXCLUDED_SCRIPT.replace("EXCLUDED_TERMS", json.dumps([t.lower() for t in terms]))
    try:
        records = _run_kwin_script(source)
    except OSError:
        raise KWinUnavailable("the KWin script could not be written")
    try:
        (record,) = records
        verdict = json.loads(record)
        if set(verdict) != {"excluded"} or not isinstance(verdict["excluded"], bool):
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise KWinUnavailable("malformed script output")
    return verdict["excluded"]


def list_windows():
    """Lists open windows. On Wayland, asks KWin for native and XWayland windows
    (class, PID, desktops, active; titles are left out so they never reach the system
    journal); otherwise, or if that fails, falls back to
    wmctrl (id, desktop, PID, host, title), which only sees X11/XWayland windows."""
    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("XDG_SESSION_TYPE") == "wayland"):
        return _wmctrl_windows()
    try:
        return _kwin_windows()
    except KWinUnavailable as e:
        reason = str(e)
    except Exception as e:
        reason = f"unexpected {type(e).__name__}"
    logger.warning(f"KWin window listing unavailable: {reason}")
    return f"{_wmctrl_windows()}\nKWin window listing unavailable: {reason}."


def _wmctrl_windows():
    if not shutil.which("wmctrl"):
        return "Error: wmctrl not available (install wmctrl)."
    try:
        result = subprocess.run(["wmctrl", "-l", "-x", "-p"], capture_output=True, text=True, timeout=5)
        if result.returncode != 0:
            return f"Error listing windows: {result.stderr.strip()}"
        listed = result.stdout.strip() or "none"
        return f"{XWAYLAND_ONLY}\n{listed}"
    except Exception as e:
        logger.error(f"wmctrl call failed: {e}")
        return f"Error listing windows: {e}"
