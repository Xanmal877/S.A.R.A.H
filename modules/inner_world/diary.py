"""Her history lines: what happened, then what the stored state says about it. Wording is `diary` in home.json."""
import hashlib

from modules.inner_world import experience

PLAIN = {"limit": 109, "hours": [[24, "day"]], "leave_out": {}, "say": {}, "tails": {},
         "talk": {"long_after": 600, "say": {"other": {"brief": ["He came by."], "long": ["He came by."]}}}}
SOON, LONG = 3 * 3600, 86400


def check(words) -> dict:
    """A home without a diary words nothing."""
    lists = [*words["say"].values(), *(texts for tail in words["tails"].values() for texts in tail.values())]
    talk = words.get("talk", PLAIN["talk"])
    lists += [sizes[size] for sizes in talk["say"].values() for size in ("brief", "long")]
    if "other" not in talk["say"] or type(talk["long_after"]) not in (int, float):
        raise ValueError("diary: talk needs long_after and texts for other")
    if not all(isinstance(texts, list) and texts and all(isinstance(t, str) for t in texts) for texts in lists):
        raise ValueError("diary: every entry needs texts")
    return words


def facts(home, state, action_id, succeeded, expected, around) -> dict:
    """Asked before this doing is added to her history and to `last_done`."""
    history, done_at = state["history"], state["last_done"].get(action_id)
    start, now = home["clock_start"], state["world_seconds"]
    hour = (start + now) % 86400 / 3600
    today = sum(row["action"] == action_id and int((start + row["at"]) // 86400) == around["day"]
                for row in history)
    gap = _gap(done_at, now)
    return {"after": history[-1]["action"] if history else None,
            "hour": next(name for until, name in home["diary"]["hours"] if hour < until),
            "weather": around["weather"], "season": around.get("season"),
            "today": None if gap else "0" if not today else "1" if today < 3 else "3",
            "gap": gap, "last": _last(state["tries"].get(action_id, []), succeeded),
            "hope": _hope(state["tries"].get(action_id, []), succeeded, expected)}


def _gap(done_at, now):
    if done_at is None:
        return "new"
    return "soon" if now - done_at < SOON else "long" if now - done_at > LONG else None


def _last(tries, succeeded):
    """`tries` ends with this one."""
    if len(tries) < 2:
        return None
    if succeeded:
        return None if tries[-2] else "better"
    return "worse" if tries[-2] else "no_luck"


def _hope(tries, succeeded, expected):
    """A big surprise has its own sentence; being sure is worth a word only where it has failed before."""
    if abs(succeeded - expected) > experience.SURPRISE:
        return None
    if succeeded:
        if expected < experience.PRIOR:
            return "lucky"
        return "sure" if expected >= 0.75 and not all(tries) else None
    return "let_down" if expected >= experience.PRIOR else None


def _picks(state, action_id):
    """Numbers fixed by her seed, the action and the moment."""
    return iter(hashlib.sha256(f"{state['seed']}:{action_id}:{int(state['world_seconds'])}".encode()).digest())


def line(home, state, action_id, notices, known, fill, room) -> str:
    """`notices` is the outcome's own text; `fill` puts the state into it. Every other line gets one remark, if it fits."""
    words, picks = home["diary"], _picks(state, action_id)
    texts = words["say"].get(notices, [notices])
    text = fill(texts[next(picks) % len(texts)])
    left_out = words["leave_out"].get(action_id, [])
    open_tails = [words["tails"][name][value] for name, value in known.items()
                  if name not in left_out and value in words["tails"].get(name, {})]
    if not open_tails or next(picks) % 2:
        return text
    texts = open_tails[next(picks) % len(open_tails)]
    remark = f"{text} {texts[next(picks) % len(texts)]}"
    return remark if len(remark) <= min(room, words["limit"]) else text


def talked(home, state, was, seconds) -> str:
    """The one line for a talk, by what he interrupted and how long it lasted; nothing said in it."""
    talk = home["diary"].get("talk", PLAIN["talk"])
    sizes = talk["say"].get(was or "idle", talk["say"]["other"])
    texts = sizes["long" if seconds >= talk["long_after"] else "brief"]
    action = home["actions"].get(was, {})
    text = texts[next(_picks(state, "talk")) % len(texts)]
    return text.replace("{what}", action.get("short") or action.get("label") or "her own affairs")
