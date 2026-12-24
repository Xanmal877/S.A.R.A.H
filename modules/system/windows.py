import logging
import shutil
import subprocess

logger = logging.getLogger("Windows")

XWAYLAND_ONLY = ("Partial list: X11/XWayland windows only. Native Wayland windows "
                 "(most KDE Plasma apps) are not shown.")


def list_windows():
    """Lists open windows (id, desktop, PID, host, title). Best-effort: KDE Wayland only
    exposes windows still running under XWayland this way; native-Wayland-only clients
    won't appear."""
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
