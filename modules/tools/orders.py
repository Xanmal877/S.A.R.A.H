"""Whether he told her to do something, by the verb his sentence starts with (#182).

It opens the manual, and an order that changes something may not be answered as if it were done."""
import re

_LEAD = (r"^\W*(?:(?:please|hey|ok|okay|sarah|and|also|now|then|just|quickly|go|can you|could you|would you|will you|"
         r"i want you to|i need you to)\W+)*")
_CHANGES = (r"restart|start|stop(?! (?:it|that|this|being|talking|saying|laughing|teasing|calling)\b)|close|open|"
            r"install|uninstall|remove|delete|add|put|save|send|move|copy|run|launch|kill|turn|switch|"
            r"play(?! with)|pause|skip|mute|update|upgrade|set|remind|create|download|upload|commit|push|pull|rename|"
            r"write (?:down|this|that)|note|remember|schedule|cancel|enable|disable|mark")
_LOOKS = (r"check|search|look (?:up|for|at)|find|list|show|read|tell me (?:if|whether|how many|how much)|"
          r"see (?:if|whether)|(?:reply|answer|respond) (?:with|in|only)|return|give me (?:the|a list)|translate|"
          r"summari[sz]e|convert|explain|quote")
_CHANGE = re.compile(rf"{_LEAD}(?:{_CHANGES})\b\W+\w", re.IGNORECASE)
_ANY = re.compile(rf"{_LEAD}(?:{_CHANGES}|{_LOOKS})\b\W+\w", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n+")


def given(text) -> bool:
    return any(_ANY.match(part) for part in _SENTENCE.split(str(text)))


def to_change(text) -> bool:
    return any(_CHANGE.match(part) for part in _SENTENCE.split(str(text)))
