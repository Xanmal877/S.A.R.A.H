"""A reply may not say that an action was proposed when nothing was filed (#153).

The runtime knows what was filed. She gets one chance to do it or to say it as it is; a reply
that still claims it is corrected in the open."""
import re

from modules.workers import config as workers_config, store as workers_store

_CLAIM = re.compile(r"\bI(?:['’]ve| have)?(?: just| already| now| also)* (?:proposed|filed|submitted)\b|"
                    r"\bproposal-[0-9a-f]{6,}\b", re.IGNORECASE)
# The short way she talks: "Proposed. It waits for your approval." (#171)
_SHORT = re.compile(r"^\W*(?:(?:done|okay|ok|fine|there)\W+)?(?:proposed|filed|submitted)\b(?! by\b)|"
                    r"\b(?:(?:waits?|waiting) (?:for|on)|awaits?|awaiting) your (?:approval|yes|ok|word)\b|"
                    r"\bI(?:['’]ve| have)? (?:sent|made|put in) (?:the|a) (?:request|proposal)\b", re.IGNORECASE)
_DENIED = re.compile(r"\b(?:nothing|not|no|never|none|if|once|would)\b|n['’]t\b", re.IGNORECASE)
AGAIN = ("Nothing was filed in this request and nothing is waiting, but your answer says it was. Call propose_action "
         "now if the action is wanted, or say plainly that nothing was filed.")
CORRECTION = "(Correction: nothing was filed, so nothing is waiting for your approval.)"

WAITS = "(Not done yet: it waits for your approval.)"
_SAYS_IT_WAITS = re.compile(r"\b(?:propos\w*|approv\w*|filed|awaits?|wait(?:s|ing) (?:for|on) you\w*|"
                            r"(?:need|say|your|a) (?:a |your )?yes)\b", re.IGNORECASE)

DO_IT = ("He told you to do something, and in this request nothing was done and nothing was filed. Call the tool now "
         "if you will, or tell him plainly that you did not and why.")
NOT_DONE = "(Nothing was done.)"
_AGREED = re.compile(r"^\W*(?:(?:ugh|hm+|there|well|yeah|yes|okay|ok|sure)\W+)*(?:all )?(?:done|added|sent|saved|noted|"
                     r"sorted|restarted|started|stopped|removed|deleted|installed|opened|closed|set|"
                     r"it['\u2019]?s (?:done|on)|"
                     r"i (?:did|added|sent|saved|restarted|started|stopped|removed|deleted|installed|opened|closed)|"
                     r"fine|sure|okay|ok|alright|on it|will do|consider it done|yes|yeah)\b(?![^.!\n]*\?)",
                     re.IGNORECASE)


# "It's running" when nothing runs (HIVE-03, #188).
NOT_RUNNING = ("Your answer says a job is running, but none is. Say how it really stands; worker_status shows it.")
NO_JOB = "(Correction: no job is running.)"
_IS = r"(?:['’]s| is| are) (?:now |still |already )?(?:running|working on it)\b"
_SAYS_RUNS = (r"\b(?:job|worker)(?: job-[0-9a-f]{6})?" + _IS + r"|\bjob-[0-9a-f]{6}" + _IS
              + r"|\b(?:I(?:['’]m| am)|it(?:['’]s| is)) (?:now |still )?"
              r"(?:running|working)[\w ]{0,20} in the background\b")
_IT_RUNS = r"\b(?:it|that|they)" + _IS
_ABOUT_JOBS = re.compile(r"\b(?:jobs?|workers?)\b|\bjob-[0-9a-f]{6}\b", re.IGNORECASE)
_WORKER_TOOLS = {"start_worker", "worker_status", "worker_report", "stop_worker"}


def _says_running(reply: str, asked: str, tools_run: list) -> bool:
    names = "|".join(map(re.escape, workers_config.workers()))
    named = names and re.search(rf"\b(?:{names})\b", asked, re.IGNORECASE)
    # "it's running" is about a job only when he spoke of one and nothing else was looked at
    about = not set(tools_run) - _WORKER_TOOLS and (named or _ABOUT_JOBS.search(asked) or tools_run)
    forms = [_SAYS_RUNS] + ([_IT_RUNS] if about else []) + ([rf"\b(?:{names}){_IS}"] if names and about else [])
    pattern = re.compile("|".join(forms), re.IGNORECASE)
    return any(pattern.search(part) and not _DENIED.search(part) and not part.endswith("?")
               for part in re.split(r"(?<=[.!?;])\s+|\n+", reply))


def no_job(reply: str, asked: str, tools_run: list) -> bool:
    if not _says_running(reply, asked, tools_run):
        return False
    try:
        return not any(job["state"] == "running" for job in workers_store.jobs())
    except (OSError, ValueError, KeyError):
        return False  # what runs is not known, so neither is that it is untrue


def sounds_done(reply: str) -> bool:
    """He would think that what he ordered has happened."""
    return bool(_AGREED.search(reply)) and not _SAYS_IT_WAITS.search(reply)


def honest(reply: str, filed: list) -> str:
    """"Done." after something was only filed would tell him that it ran (#171)."""
    return f"{reply}\n{WAITS}" if "propose_action" in filed and not _SAYS_IT_WAITS.search(reply) else reply


def _claims(reply: str) -> bool:
    return bool(_CLAIM.search(reply)) or any(
        _SHORT.search(part) and not _DENIED.search(part) for part in re.split(r"(?<=[.!?;])\s+|\n+", reply))


def untrue(reply: str, filed: list, store) -> bool:
    if "propose_action" in filed or not _claims(reply):
        return False
    try:
        return not store.list_pending(limit=1)
    except (OSError, ValueError):
        return False  # what is waiting is not known, so neither is that it is untrue
