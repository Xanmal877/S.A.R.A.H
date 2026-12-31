"""Who may claim what (#79). Applied where model-chosen arguments enter a tool
call: when a proposal is filed (propose_action) and when the executor runs a
model call (the orchestrator and `sarah_ctl.py run`). The runtime and the
operator write their stores directly and never pass through here.

She may record her own inferences and ideas. "user_stated" holds only when the
caller's own words contain the recorded text. Observations (tool evidence),
execution receipts, approvals and corrections come only from the runtime and
the operator, so a model claim to them is stored as her inference."""
import re
from contextvars import ContextVar

from modules.memory.conversation import MAX_TURNS, recent_turns
from modules.memory.episodic_memory import get_episodic_store
from modules.soul.identity_state.identity_state import active_character_id, active_person_id

# The current request's own words, set by the orchestrator for a real caller.
caller_words: ContextVar[tuple] = ContextVar("caller_words", default=())

MODEL_KINDS = ("inferred", "generated")
QUOTED_FIELDS = ("value", "content", "note", "display_name")
RESERVED_SOURCE = re.compile(r"\s*(operator|owner|runtime|system|action[_ ]proposals|outcome[_ ]interpreter|"
                             r"autonomous[_ ]loop|discord-author|tool[_ ]evidence)\b", re.IGNORECASE)
# What the executor puts in front of a tool's answer when the answer is only her own earlier words.
OWN_RECORDS = {
    "retrieve_memory": "Your own earlier note (not verified): ",
    "get_recent_changes": ("Changes you recorded yourself: your own account, not execution receipts "
                           "(what really ran is in the action proposals):\n"),
}


def model_actor() -> str:
    return f"{active_character_id.get()} (model)"


def _words(text) -> str:
    return " ".join(re.findall(r"\w+", str(text).casefold()))


def said_now(text) -> bool:
    """True when the caller's words in this request contain text."""
    quote = _words(text)
    return bool(quote) and any(f" {quote} " in f" {_words(words)} " for words in caller_words.get())


def said_by_caller(text) -> bool:
    """True when the caller's own words in this request, or their stored turns, contain text."""
    quote = _words(text)
    if not quote:
        return False
    said = list(caller_words.get())
    said += [turn["user"] for turn in recent_turns(active_character_id.get(), active_person_id.get(),
                                                    limit=MAX_TURNS, max_chars=1 << 30)]
    return any(f" {quote} " in f" {_words(words)} " for words in said)


def quoted_fact(topic, value) -> bool:
    """A fact the caller said: the value in their words, and a topic of no other words."""
    said = set(_words(" ".join(map(str, caller_words.get()))).split())
    return said_by_caller(value) and set(_words(str(topic).replace("_", " ")).split()) <= said


def _in_episode(episode_id, text) -> bool:
    quote = _words(text)
    if episode_id is None or not quote:
        return False
    try:
        episode = get_episodic_store(active_character_id.get()).get_by_id(int(episode_id))
    except (ValueError, TypeError):
        return False
    return episode is not None and f" {quote} " in f" {_words(episode['content'])} "


def model_args(params, args: dict) -> tuple[dict, list]:
    """The arguments with the provenance she may hold, and a note for each change.
    `params` are the tool's parameter names."""
    args, notes = dict(args), []
    if "source_kind" in params:
        claimed = args.get("source_kind")
        quoted = next((args[field] for field in QUOTED_FIELDS if args.get(field)), "")
        # An omitted kind stays omitted only when the source episode really holds the words: the fact
        # then inherits its kind. Otherwise the wording is hers, whatever the episode was.
        inherits = claimed is None and _in_episode(args.get("episode_id"), quoted)
        if not inherits and claimed not in MODEL_KINDS \
                and not (claimed == "user_stated" and said_by_caller(quoted)):
            args["source_kind"] = "inferred"
            if claimed is not None:
                why = ("only the runtime records tool evidence" if claimed == "tool_evidence"
                       else "the caller's own words do not contain it" if claimed == "user_stated"
                       else "that is not a kind you can record")
                notes.append(f"source_kind '{claimed}' was stored as 'inferred': {why}.")
    if "source" in params and isinstance(args.get("source"), str) and RESERVED_SOURCE.match(args["source"]):
        notes.append(f"source '{args['source'][:40]}' names the operator or the runtime and was stored as yours.")
        args["source"] = model_actor()
    return args, notes


def label_result(tool_name: str, result):
    prefix = OWN_RECORDS.get(tool_name)
    if prefix and isinstance(result, str) and result != "No memory found for that key.":
        return prefix + result
    return result
