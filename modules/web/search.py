"""Ollama's web search (#186): one POST to one address with his saved key, and only a small answer back."""
import json
import re
import time

import requests

from modules import ollama_key, usage
from modules.memory.json_file_store import state_root
from modules.ollama_key import OLLAMA_CLOUD_URL, OLLAMA_KEY_REFUSED

URL = OLLAMA_CLOUD_URL + "/api/web_search"
TIMEOUT_S = 15
REPLY_BYTES = 200_000
RESULTS = 3
TEXT_CHARS = 1200
TITLE_CHARS, URL_CHARS = 200, 300
LEAD_CHARS = 200
ASKED, ALONE = usage.SEARCHES
NO_KEY = "Error: there is no Ollama key yet (run `sarah_ctl.py ollama-key`)."
LIMIT = "Error: the web search limit is reached. Try again later."
OFFLINE = "Error: no internet: ollama.com could not be reached."
BROKEN = "Error: the web search gave no usable answer."
HOLD_S = 300  # after the internet was not there, it is not knocked on again for this long
_down_until = {}  # state root: monotonic time
_BY_STATUS = {401: (OLLAMA_KEY_REFUSED, "auth"), 403: (OLLAMA_KEY_REFUSED, "auth"), 429: (LIMIT, "limit")}


class SearchError(Exception):
    """The sentence she is told; `kind` is what usage counts."""
    def __init__(self, text: str, kind: str = "other"):
        super().__init__(text)
        self.kind = kind


def _body(response) -> bytes:
    body, deadline = b"", time.monotonic() + TIMEOUT_S
    for chunk in response.iter_content(8192):
        body += chunk
        if len(body) > REPLY_BYTES or time.monotonic() > deadline:
            raise SearchError(BROKEN)
    return body


def _post(query: str, key: str) -> list:
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.post(URL, json={"query": query, "max_results": RESULTS}, timeout=TIMEOUT_S, stream=True,
                              headers={"Authorization": f"Bearer {key}", "User-Agent": "SARAH/1.0"},
                              allow_redirects=False) as response:
                if response.status_code != 200:
                    raise SearchError(*_BY_STATUS.get(response.status_code, (BROKEN, "other")))
                return json.loads(_body(response))["results"]
    except requests.exceptions.Timeout:
        raise SearchError(OFFLINE, "timeout") from None
    except requests.exceptions.ConnectionError:
        raise SearchError(OFFLINE, "connect") from None
    except (requests.exceptions.RequestException, ValueError, LookupError, TypeError, RecursionError):
        raise SearchError(BROKEN) from None


def _clean(value) -> str:
    text = value if isinstance(value, str) else ""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _cut(text: str, query: str) -> str:
    """The part that holds most of the query's words."""
    if len(text) <= TEXT_CHARS:
        return text
    words = {word for word in re.findall(r"\w+", query.lower()) if len(word) > 2}
    low = text.lower()
    found = [match.start() for word in words for match in list(re.finditer(re.escape(word), low))[:40]]

    def held(start):
        part = low[start:start + TEXT_CHARS]
        return sum(word in part for word in words), -start

    start = max((max(0, place - LEAD_CHARS) for place in found), key=held, default=0)
    return text[start:start + TEXT_CHARS]


def _rows(found, query: str) -> list:
    rows = []
    for row in found if isinstance(found, list) else []:
        url = _clean(row.get("url")) if isinstance(row, dict) else ""
        if url.startswith(("https://", "http://")):
            rows.append({"title": _clean(row.get("title"))[:TITLE_CHARS], "url": url[:URL_CHARS],
                         "text": _cut(_clean(row.get("content")), query)})
    return rows[:RESULTS]


def search(query: str, purpose: str = ASKED, most: int = None) -> list:
    """[{title, url, text}]. `most` is the day's limit for this purpose, counted before sending."""
    if time.monotonic() < _down_until.get(state_root(), 0):
        raise SearchError(OFFLINE, "connect")
    key = ollama_key.read()
    if key is None:
        raise SearchError(NO_KEY, "auth")
    if not usage.claim_search(purpose, most):
        raise SearchError(LIMIT, "limit")
    try:
        return _rows(_post(query, key), query)
    except SearchError as error:
        if str(error) == OFFLINE:
            _down_until[state_root()] = time.monotonic() + HOLD_S
        usage.note_search_failure(purpose, error.kind)
        raise
