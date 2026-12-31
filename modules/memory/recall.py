"""Which stored records answer a message, and how much of them reaches a prompt (#81)."""
import re
from collections import Counter

MAX_TERMS = 24
RECORD_LIMIT = 500
SECTION_LIMIT = 3000
CUT = " … [cut; ask for the full record]"
_DROPPED_ROOM = 80
_STOPWORDS = frozenset((
    "about all also and any are because been but can could did does for from had has have her him "
    "his how into its just like may might more most must not now off our out over please shall she "
    "should some such tell than that the their them then there these they this those too very was "
    "were what when where which while who whom why will with would you your"
).split())


def _words(text) -> list:
    return re.findall(r"[^\W_]+", str(text).casefold())


def terms(text) -> list:
    kept = (word for word in _words(text)
            if word not in _STOPWORDS and (len(word) >= 3 or word.isdigit()))
    return list(dict.fromkeys(kept))[:MAX_TERMS]


def like_clause(wanted: list, columns: tuple) -> tuple:
    """SQL condition and parameters for rows that could match any term; rank() decides."""
    patterns = []
    for term in wanted:
        # Three characters also reach the shorter word of a match ("cats" finds "cat").
        stem = term[:3]
        # LIKE folds case for ASCII only.
        spellings = [stem] if stem.isascii() else dict.fromkeys((stem, stem.upper(), stem.capitalize()))
        for spelling in spellings:
            patterns.append("%" + re.sub(r"([%_\\])", r"\\\1", spelling) + "%")
    tests = [f"{column} LIKE ? ESCAPE '\\'" for _ in patterns for column in columns]
    params = [pattern for pattern in patterns for _ in columns]
    return "(" + (" OR ".join(tests) or "0") + ")", params


def _same_word(term: str, word: str) -> bool:
    shorter, longer = sorted((term, word), key=len)
    return longer in (shorter, shorter + "s", shorter + "es") or (
        len(shorter) >= 4 and longer.startswith(shorter))


def rank(records: list, wanted: list, text_of) -> list:
    """The records sharing a word with the terms: most distinct terms, then rarest, salience, recency."""
    hits = []
    for record in records:
        words = set(_words(text_of(record)))
        matched = [term for term in wanted if any(_same_word(term, word) for word in words)]
        if matched:
            hits.append((record, matched))
    found = Counter(term for _, matched in hits for term in matched)

    def key(hit):
        record, matched = hit
        return (len(matched), sum(1 / found[term] for term in matched), record.get("salience", 0),
                record.get("recorded_at") or record.get("created_at") or "",
                record.get("id") or record.get("fact_id") or 0)

    return [record for record, _ in sorted(hits, key=key, reverse=True)]


def _one_line(text: str) -> str:
    return " ".join(text.splitlines())


def _record_line(body: str, tail: str) -> str:
    body, tail = _one_line(body), _one_line(tail)[:RECORD_LIMIT // 2]
    if len(body) + len(tail) > RECORD_LIMIT:
        body = body[:RECORD_LIMIT - len(tail) - len(CUT)] + CUT
    return body + tail


def bounded(entries: list) -> str:
    """A prompt section from (content, label tail) records and plain heading strings."""
    lines, used, dropped, heading = [], 0, 0, False
    for entry in entries:
        is_heading = isinstance(entry, str)
        line = entry if is_heading else _record_line(*entry)
        if dropped or used + len(line) + 1 > SECTION_LIMIT - _DROPPED_ROOM:
            dropped += not is_heading
            continue
        lines.append(line)
        used += len(line) + 1
        heading = is_heading
    if heading:
        lines.pop()
    if dropped:
        lines.append(f"({dropped} more not shown; ask for them)")
    return "\n".join(lines)
