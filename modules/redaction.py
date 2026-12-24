import logging
import re

REDACTED = "[REDACTED]"

_TOKENS = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
    r"(?s:.*?)(?:-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|\Z)"
    r"|(?<![A-Za-z0-9_-])(?:"
    r"sk-[A-Za-z0-9_-]{20,}"
    r"|gh[posu]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}"
    r"|AKIA[0-9A-Z]{16}(?![0-9A-Z])"
    r"|AIza[0-9A-Za-z_-]{35}"
    r"|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+"
    r")"
)
_AUTHORIZATION = re.compile(
    r"""(\bAuthorization(?:\\?["'])?\s*[:=]\s*(?:\\?["'])?(?:Bearer|Basic)\s+)[A-Za-z0-9._~+/=-]+""",
    re.IGNORECASE,
)
# The keyword must end the key, so max_tokens and token_count stay readable.
_ASSIGNMENT = re.compile(
    r"""((?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)(?:\\?["'])?[ \t]*[:=](?!=)[ \t]*)"""
    r"""(?P<quote>\\?["'])?(?(quote)(?:(?!(?P=quote))[^\n])+|[^\s,;&"'\\]+)""",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    text = _TOKENS.sub(REDACTED, text)
    text = _AUTHORIZATION.sub(lambda m: m[1] + REDACTED, text)
    return _ASSIGNMENT.sub(lambda m: m[1] + (m["quote"] or "") + REDACTED, text)


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = redact(record.getMessage())
            trace = record.exc_text
            if record.exc_info and not trace:
                trace = logging.Formatter().formatException(record.exc_info)
            record.msg, record.args = message, None
            if trace:
                record.exc_text = redact(trace)
        except Exception:
            pass
        return True


_FILTER = RedactingFilter()


def install_log_redaction() -> None:
    root = logging.getLogger()
    # Root's own filters skip propagated records, so every handler needs it too.
    for target in (root, logging.lastResort, *root.handlers):
        if target is not None:
            target.addFilter(_FILTER)
