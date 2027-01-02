"""World time, weather and object state. Pure functions of stored values."""
import hashlib

BELIEVED = 0.5


def weather_at(home, seed, world_seconds) -> str:
    """The same seed and period always give the same weather."""
    period = int(world_seconds // home["weather"]["period_seconds"])
    digest = hashlib.sha256(f"{seed}:{period}".encode()).digest()
    kinds = home["weather"]["kinds"]
    return kinds[int.from_bytes(digest[:8], "big") % len(kinds)]


def clock_text(home, world_seconds) -> str:
    day, rest = divmod(int(home["clock_start"] + world_seconds), 86400)
    return f"day {day + 1} {rest // 3600:02d}:{rest % 3600 // 60:02d}"


def is_night(home, world_seconds) -> bool:
    hour = (home["clock_start"] + world_seconds) % 86400 / 3600
    return hour >= 20 or hour < 6


def season_of(home, day) -> str:
    seasons = home["seasons"]
    return seasons["names"][day // seasons["days"] % len(seasons["names"])]


def surroundings(home, seed, objects, world_seconds) -> dict:
    """Everything a condition or a notice can name besides object state: the weather, night,
    and one value from each list, picked by a counter or by the seed and the world day."""
    weather = weather_at(home, seed, world_seconds)
    day = int((home["clock_start"] + world_seconds) // 86400)
    around = {"weather": weather, "wet": weather in home["weather"].get("wet", []),
              "night": is_night(home, world_seconds), "day": day, "mood": "bright"}
    seasons = home.get("seasons")
    if seasons:
        around["season"] = season_of(home, day)
    for name, rule in home.get("lists", {}).items():
        if rule["by"] == "day":
            digest = hashlib.sha256(f"{seed}:{name}:{day // rule.get('days', 1)}".encode()).digest()
            index = int.from_bytes(digest[:8], "big")
        else:
            item, _, field = rule["by"].partition(".")
            index = objects[item][field]
        items = rule["items"]
        if isinstance(items, dict):
            later = seasons and day >= seasons["days"] * len(seasons["names"])  # she has seen a whole year
            items = (rule.get("then", {}) if later else {}).get(around["season"]) or items[around["season"]]
        around[name] = items[index % len(items)]
    return around


def mood_of(home, needs) -> str:
    """How she is, by the first need that has reached its mark in `moods`."""
    return next((name for name, need, mark in home.get("moods", []) if needs[need] >= mark), "bright")


def _lookup(objects, key, around):
    if key in around:
        return around[key]
    item, _, field = key.partition(".")
    return objects[item][field]


def holds(condition, objects, around, now=0.0) -> bool:
    for key, expected in condition.items():
        value = _lookup(objects, key, around)
        if isinstance(expected, list):
            if value not in expected:
                return False
        elif not isinstance(expected, dict):
            if value != expected:
                return False
        elif value is None or not all(_compare(op, value, limit, now) for op, limit in expected.items()):
            return False
    return True


def _compare(op, value, limit, now):
    if op == "below":
        return value < limit
    if op == "at_least":
        return value >= limit
    age = now - value
    return age >= limit if op == "older" else age < limit


def apply_changes(objects, changes, now, around=None):
    for key, change in changes.items():
        item, _, field = key.partition(".")
        if change == "now":
            objects[item][field] = now
        elif isinstance(change, dict) and "take" in change:
            objects[item][field] = around[change["take"]]
        elif isinstance(change, dict):
            objects[item][field] += change["add"]
        else:
            objects[item][field] = change


def renew(home, objects, facts, around, now):
    """Things that come back, wilt or move on to the next stage once enough time has passed."""
    for rule in home["renewals"]:
        if holds(rule["when"], objects, around, now):
            apply_changes(objects, rule["changes"], now, around)
            for key, value in rule.get("learns", {}).items():
                facts[key] = {"value": value, "at": now}


def fill(text, objects, around) -> str:
    for name, value in around.items():
        text = text.replace(f"{{{name}}}", str(value))
    for item, fields in objects.items():
        for field, value in fields.items():
            text = text.replace(f"{{{item}.{field}}}", str(value))
    return text


def confidence(home, facts, key, now, doubt=None) -> float:
    """1 when just seen. Halves each time the thing's `fades` passes, faster after surprises."""
    rule = home["facts"][key]
    fades = rule.get("fades", rule["holds"])
    if fades is None:
        return 1.0
    age = max(0.0, now - facts[key]["at"])
    return 0.5 ** (age * (1 + (doubt or {}).get(key, 0)) / fades)


def current_facts(home, facts, now, doubt=None) -> dict:
    """What she knows that is not yet out of date and that she still trusts."""
    result = {}
    for key, fact in facts.items():
        lasts = home["facts"][key]["holds"]
        if ((lasts is None or now - fact["at"] < lasts)
                and confidence(home, facts, key, now, doubt) >= BELIEVED):
            result[key] = fact["value"]
    return result
