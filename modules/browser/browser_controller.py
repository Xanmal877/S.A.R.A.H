import ipaddress
import logging
import os
import socket
import time
from urllib.parse import urlsplit

from modules.memory.json_file_store import private_dirs

logger = logging.getLogger("BrowserController")

NETWORK_LOG_CAP = 300

PROFILE_DIR = os.path.expanduser("~/.sarah/browser_profile")

# Cheap, honest signal - not an attempt to beat these systems (see
# BrowserController's docstring), just to stop Sarah from burning reasoning
# cycles clicking around a challenge page as if it were normal content.
_BOT_CHECK_MARKERS = [
    "checking your browser", "just a moment", "attention required",
    "verify you are human", "unusual traffic", "captcha",
    "cf-turnstile", "datadome", "please verify you are a human",
]


_LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".home.arpa", ".internal")


def is_local_url(url: str) -> bool:
    """True for a page on this machine or its private network (loopback, LAN,
    link-local, Tailscale's 100.64/10, single-label or .local names, non-web
    schemes). about:blank is nothing. A name that does not resolve is not local:
    the browser cannot open it either."""
    url = (url or "").strip()
    if url in ("", "about:blank"):
        return False
    target = url if "://" in url else "https://" + url
    try:
        parts = urlsplit(target)
        host = (parts.hostname or "").rstrip(".").lower()
    except ValueError:
        return True
    if parts.scheme not in ("http", "https") or not host:
        return True
    if host == "localhost" or host.endswith(_LOCAL_SUFFIXES) or ("." not in host and ":" not in host):
        return True
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {ipaddress.ip_address(info[4][0].split("%")[0]) for info in socket.getaddrinfo(host, None)}
        except (OSError, ValueError, UnicodeError):
            return False
    return any(not address.is_global for address in addresses)


class BrowserController:
    """
    Sarah's own browser, driven via Playwright (Firefox) rather than
    OS-level clicking (xdotool/X11) - CDP/Playwright automation works
    correctly on Wayland, where raw X11 window automation does not, and
    doesn't depend on window-manager/compositor quirks at all.

    Uses a dedicated, persistent profile (~/.sarah/browser_profile) that is
    separate from the operator's real browser - per the operator's explicit
    choice, this starts logged out of everything. It can only act on sites
    where the operator has deliberately logged in *within this profile*,
    not the operator's real day-to-day sessions/cookies.

    Launched lazily on first use and kept open across calls so navigation
    state persists between tool calls in the same conversation.
    """

    def __init__(self):
        self._playwright = None
        self._context = None
        self._page = None
        self._network_log = []
        self._tracing_active = False

    @property
    def current_url(self) -> str:
        return getattr(self._page, "url", "") or ""

    async def _ensure_started(self):
        if self._page is not None:
            return
        from playwright.async_api import async_playwright
        from playwright_stealth import Stealth

        private_dirs(PROFILE_DIR)
        self._playwright = await async_playwright().start()
        self._context = await self._playwright.firefox.launch_persistent_context(
            PROFILE_DIR, headless=False
        )
        # Patches the common automation tells (navigator.webdriver, plugin
        # list, etc.) - helps against basic bot checks. Not a guarantee
        # against real anti-bot systems (Cloudflare/DataDome/Turnstile) -
        # see read_page()'s bot-check detection below for what to do when
        # she hits one of those instead of fighting it.
        await Stealth().apply_stealth_async(self._context)
        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
        self._page.on("response", self._on_response)
        logger.info(f"Browser started (Firefox, profile={PROFILE_DIR}, stealth applied)")

    def _on_response(self, response):
        try:
            entry = {
                "method": response.request.method,
                "url": response.url,
                "status": response.status,
                "resource_type": response.request.resource_type,
            }
        except Exception:
            return
        self._network_log.append(entry)
        if len(self._network_log) > NETWORK_LOG_CAP:
            self._network_log.pop(0)

    async def _debug_screenshot(self) -> str:
        """Best-effort screenshot taken when a browser action fails, so the failure
        report includes what the page actually looked like."""
        try:
            path = os.path.expanduser(f"~/.sarah/browser_error_{int(time.time())}.png")
            await self._page.screenshot(path=path)
            return path
        except Exception:
            return ""

    async def _bot_check_notice(self) -> str:
        try:
            title = (await self._page.title()).lower()
            body = (await self._page.inner_text("body"))[:500].lower()
        except Exception:
            return ""
        haystack = title + " " + body
        if any(marker in haystack for marker in _BOT_CHECK_MARKERS):
            return (
                " [BOT CHECK DETECTED: this page looks like an anti-bot challenge "
                "(Cloudflare/DataDome/captcha-style), not real content. Don't try to "
                "click through it or guess at solving it - report this to the user "
                "instead of continuing to act on this page.]"
            )
        return ""

    async def navigate(self, url: str) -> str:
        await self._ensure_started()
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            await self._page.goto(url, wait_until="domcontentloaded", timeout=20000)
        except Exception as e:
            shot = await self._debug_screenshot()
            return f"Error navigating to {url}: {e}" + (f" (screenshot: {shot})" if shot else "")
        return f"Navigated to {self._page.url}{await self._bot_check_notice()}"

    async def click(self, text: str) -> str:
        """Clicks the first visible element matching `text` (link, button, etc.)."""
        await self._ensure_started()
        try:
            locator = self._page.get_by_text(text, exact=False).first
            await locator.click(timeout=10000)
        except Exception as e:
            shot = await self._debug_screenshot()
            return f"Error clicking '{text}': {e}" + (f" (screenshot: {shot})" if shot else "")
        return f"Clicked element matching '{text}'"

    async def type_text(self, text: str, selector: str = None) -> str:
        """Types into the currently focused element, or into `selector` if given."""
        await self._ensure_started()
        try:
            if selector:
                await self._page.fill(selector, text, timeout=10000)
            else:
                await self._page.keyboard.type(text)
        except Exception as e:
            shot = await self._debug_screenshot()
            return f"Error typing text: {e}" + (f" (screenshot: {shot})" if shot else "")
        return f"Typed text ({len(text)} chars)"

    async def accessibility_tree(self, selector: str = "body", max_chars: int = 4000) -> str:
        """Returns the accessibility (ARIA) tree for `selector` - roles and accessible
        names of what's on the page, useful for finding what's clickable without a
        screenshot. Args: selector (str, optional CSS selector, defaults to the whole
        page), max_chars (int, optional)."""
        await self._ensure_started()
        try:
            snapshot = await self._page.locator(selector).aria_snapshot()
        except Exception as e:
            return f"Error reading accessibility tree: {e}"
        return snapshot[:max_chars]

    def network_log(self, resource_type: str = None, limit: int = 50) -> str:
        """Returns recently observed network responses on the current page (method, URL,
        status, resource type). Args: resource_type (str, optional filter e.g. 'xhr',
        'fetch', 'document', 'image'), limit (int, optional, most recent first)."""
        entries = self._network_log
        if resource_type:
            entries = [e for e in entries if e["resource_type"] == resource_type]
        if not entries:
            return "No matching network activity recorded yet."
        recent = entries[-limit:]
        lines = [f"{e['status']} {e['method']} [{e['resource_type']}] {e['url']}" for e in recent]
        return "\n".join(reversed(lines))

    def clear_network_log(self) -> str:
        count = len(self._network_log)
        self._network_log.clear()
        return f"Cleared {count} network log entries."

    async def start_trace(self) -> str:
        """Starts a Playwright trace (screenshots + DOM snapshots + network) of the
        current browser session, for post-mortem debugging with `stop_trace`."""
        await self._ensure_started()
        if self._tracing_active:
            return "A trace is already running."
        await self._context.tracing.start(screenshots=True, snapshots=True, sources=True)
        self._tracing_active = True
        return "Trace started."

    async def stop_trace(self, path: str = None) -> str:
        """Stops the running trace and saves it as a .zip viewable at
        https://trace.playwright.dev. Args: path (str, optional)."""
        await self._ensure_started()
        if not self._tracing_active:
            return "No trace is currently running."
        path = os.path.expanduser(path or f"~/.sarah/browser_trace_{int(time.time())}.zip")
        await self._context.tracing.stop(path=path)
        self._tracing_active = False
        return f"Trace saved to {path}"

    async def read_page(self, max_chars: int = 3000) -> str:
        """Returns the visible text content of the current page."""
        await self._ensure_started()
        text = await self._page.inner_text("body")
        text = " ".join(text.split())
        return text[:max_chars]

    async def screenshot(self, path: str = None) -> str:
        await self._ensure_started()
        path = path or os.path.expanduser("~/.sarah/browser_screenshot.png")
        await self._page.screenshot(path=path)
        return f"Screenshot saved to {path}"

    async def close(self):
        if self._context:
            await self._context.close()
        if self._playwright:
            await self._playwright.stop()
        self._context = None
        self._page = None
        self._playwright = None


browser = BrowserController()
