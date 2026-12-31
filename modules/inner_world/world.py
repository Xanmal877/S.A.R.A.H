"""World time, weather and object state. Pure functions of stored values."""
import hashlib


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


def _lookup(objects, key, weather, night):
    if key == "weather":
        return weather
    if key == "night":
        return night
    item, _, field = key.partition(".")
    return objects[item][field]


def holds(condition, objects, *, weather=None, night=None, now=0.0) -> bool:
    for key, expected in condition.items():
        value = _lookup(objects, key, weather, night)
        if not isinstance(expected, dict):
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


def apply_changes(objects, changes, now):
    for key, change in changes.items():
        item, _, field = key.partition(".")
        if change == "now":
            objects[item][field] = now
        elif isinstance(change, dict):
            objects[item][field] += change["add"]
        else:
            objects[item][field] = change


def fill(text, objects, weather) -> str:
    text = text.replace("{weather}", weather)
    for item, fields in objects.items():
        for field, value in fields.items():
            text = text.replace(f"{{{item}.{field}}}", str(value))
    return text


def current_facts(home, facts, now) -> dict:
    """What she knows that is not yet out of date."""
    result = {}
    for key, fact in facts.items():
        lasts = home["facts"][key]["holds"]
        if lasts is None or now - fact["at"] < lasts:
            result[key] = fact["value"]
    return result
