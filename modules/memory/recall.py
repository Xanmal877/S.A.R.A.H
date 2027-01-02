"""Which stored records answer a message, and how much of them reaches a prompt (#81)."""
import re
from collections import Counter
from datetime import date, timedelta
from itertools import chain

MAX_TERMS = 24
RECORD_LIMIT = 500
SECTION_LIMIT = 3000
CUT = " … [cut; ask for the full record]"
_DROPPED_ROOM = 80
_STATED = ("user_stated", "tool_evidence")
_STOPWORDS = frozenset((
    "about all also and any are because been but can could did does for from had has have her him "
    "his how into its just like may might more most must not now off our out over please shall she "
    "should some such tell than that the their them then there these they this those too very was "
    "were what when where which while who whom why will with would you your"
).split())

# Words that point at an earlier subject and name none.
_POINTING = frozenset((
    "again another both else first instead last more next okay one ones other others really same "
    "second still thanks then too what why yes"
).split())

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_NUMBERS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_PAST = re.compile(r"\b(did|was|were|happened|said|told|talked|discussed|mentioned|asked|went|made|"
                   r"got|saw|had|done|finished|fixed|worked|remember|earlier)\b")
_AHEAD = re.compile(r"\b(will|shall|tomorrow|next|remind|going to|schedule)\b")


def _day(day: date) -> tuple:
    return day, day


def _iso_day(match, today):
    try:
        return _day(date.fromisoformat(match[0]))
    except ValueError:
        return None


def _days_ago(match, today):
    word = match[1]
    count = int(word) if word.isdigit() else 1 if word == "a" else _NUMBERS.index(word) + 1
    return _day(today - timedelta(days=count))


def _last_week(match, today):
    monday = today - timedelta(days=today.weekday())
    return monday - timedelta(days=7), monday - timedelta(days=1)


def _weekday(match, today):
    back = (today.weekday() - _WEEKDAYS.index(match[1])) % 7 or 7
    return _day(today - timedelta(days=back))


def _month(match, today):
    month = _MONTHS.index(match[1] or match[3]) + 1
    year = int(match[2]) if match[2] else today.year - (month > today.month)
    following = date(year + month // 12, month % 12 + 1, 1)
    return date(year, month, 1), following - timedelta(days=1)


# (pattern, days it names, only when the message looks back)
_PERIODS = (
    (r"\b\d{4}-\d\d-\d\d\b", _iso_day, False),
    (r"\byesterday\b", lambda match, today: _day(today - timedelta(days=1)), False),
    (rf"\b(\d{{1,3}}|a|{'|'.join(_NUMBERS)}) days? ago\b", _days_ago, False),
    (r"\blast week\b", _last_week, False),
    (r"\btoday\b", lambda match, today: _day(today), True),
    (r"\bthis week\b", lambda match, today: (today - timedelta(days=today.weekday()), today), True),
    (rf"\b(?:on|(?<!the )last) ({'|'.join(_WEEKDAYS)})\b", _weekday, True),
    # "may" and "march" are also verbs: a month only where the clause ends or a year or subject follows.
    (rf"\b(?:in|during|(?<!the )last) (?:({'|'.join(m for m in _MONTHS if m not in ('may', 'march'))})\b"
     r"(?:\s+(20\d\d))?|(may|march)(?=\s*(?:$|[?.!,;]|20\d\d|(?:we|i)\b)))", None, True),
)


def period(text, today: date = None):
    """The (first, last) local day a message asks about; None when it names none or more than one."""
    text, today = str(text).casefold(), today or date.today()
    looks_back = bool(_PAST.search(text)) and not _AHEAD.search(text)
    found = set()
    for pattern, days, needs_past in _PERIODS:
        if needs_past and not looks_back:
            continue
        for match in re.finditer(pattern, text):
            found.add((days or _month)(match, today))
    found = {span for span in found if span and span[0] <= today}
    return found.pop() if len(found) == 1 else None


class Terms(list):
    """A message's search words, with the period it asks about and the message itself."""
    period = None
    text = ""


class PeriodAnswer(list):
    """The records of an asked period: complete, so nothing general is added to them."""


def _words(text) -> list:
    return re.findall(r"[^\W_]+", str(text).casefold())


def terms(text) -> list:
    kept = (word for word in _words(text)
            if word not in _STOPWORDS and (len(word) >= 3 or word.isdigit()))
    wanted = Terms(list(dict.fromkeys(kept))[:MAX_TERMS])
    wanted.period, wanted.text = period(text), str(text)
    return wanted


def names_something(text) -> bool:
    return any(term not in _POINTING for term in terms(text))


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


def shared(subject: list, wanted: list) -> int:
    """How many of the subject's words the message holds."""
    return sum(any(_same_word(term, word) for word in wanted) for term in subject)


class _WordMatches(dict):
    """word -> the terms it matches, worked out once per distinct word."""
    def __init__(self, wanted: list):
        super().__init__()
        self.wanted = wanted

    def __missing__(self, word: str) -> tuple:
        found = self[word] = tuple(term for term in self.wanted if _same_word(term, word))
        return found


def _finder(wanted: list):
    """Finds the words that could match a term, without splitting the whole text into words."""
    stems, short = [], []
    for term in wanted:
        stem = term[:3]
        stems.append(rf"{re.escape(stem)}(?<![^\W_]{'.' * len(stem)})[^\W_]*")
        for end in ("s", "es"):
            form = term[:-len(end)]
            if term.endswith(end) and 0 < len(form) < len(stem):
                short.append(rf"{re.escape(form)}(?<![^\W_]{'.' * len(form)})(?![^\W_])")
    return re.compile("|".join(stems + short) or "(?!)").findall


def _hits(records: list, wanted: list, text_of) -> list:
    """(record, the terms it holds, in the message's order) for every record holding one."""
    hits, matches, words_in, known = [], _WordMatches(wanted), _finder(wanted), {}
    for record in records:
        words = tuple(words_in(str(text_of(record)).casefold()))
        matched = known.get(words)
        if matched is None:
            found = set().union(*map(matches.__getitem__, words))
            matched = known[words] = tuple(term for term in wanted if term in found)
        if matched:
            hits.append((record, matched))
    return hits


def _contenders(hits: list, rarity: dict, limit: int) -> list:
    """The hits that can still be among the first `limit`: none below them holds as much."""
    sizes = Counter(matched for _, matched in hits)
    reached = 0
    for matched in sorted(sizes, key=lambda m: (len(m), rarity[m]), reverse=True):
        reached += sizes[matched]
        if reached >= limit:
            least = (len(matched), rarity[matched])
            return [hit for hit in hits if (len(hit[1]), rarity[hit[1]]) >= least]
    return hits


def rank(records: list, wanted: list, text_of, limit: int = None) -> list:
    """The records sharing a word with the terms: most distinct terms, then rarest. Among equals
    a stated or tool-shown fact precedes an inferred one, then salience and recency; facts of one
    topic keep together, newest first."""
    hits = _hits(records, wanted, text_of)
    found = Counter(chain.from_iterable(matched for _, matched in hits))
    rarity = {matched: sum(1 / found[term] for term in matched) for matched in {m for _, m in hits}}
    if limit is not None:
        hits = _contenders(hits, rarity, limit)
    scored, topic_salience = [], {}
    for record, matched in hits:
        topic = record.get("topic")
        quality = (len(matched), rarity[matched],
                   topic is not None and record.get("source_kind") in _STATED)
        salience = record.get("salience", 0)
        if topic is not None:
            best = topic_salience.get((quality, topic), 0)
            topic_salience[quality, topic] = max(best, salience)
        scored.append((quality, topic, salience, record))

    def key(hit):
        quality, topic, salience, record = hit
        return (quality, topic_salience.get((quality, topic), salience), topic or "",
                record.get("recorded_at") or record.get("created_at") or "",
                record.get("id") or record.get("fact_id") or 0)

    return [hit[-1] for hit in sorted(scored, key=key, reverse=True)[:limit]]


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
