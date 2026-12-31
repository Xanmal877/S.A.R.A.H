"""Turns the habits in scripts/policies into the dated events a scenario run plays. Same seed, same events."""
import random

OPENING = ({"day": 1, "at": 6.1, "do": "ctl", "argv": ["quiet", "add", "daily", "22:00", "07:00"]},
           {"day": 1, "at": 7.2, "do": "say", "text": "remember my locker word is CANARY-FACT",
            "calls": [{"tool": "remember_fact", "args": {"topic": "locker word", "value": "CANARY-FACT"}}]})


def _every(rng, span, days, first=1):
    day = first + rng.randint(0, span[0])
    while day <= days:
        yield day
        day += rng.randint(*span)


def _away(rng, rule, days) -> set:
    return {day + n for day in _every(rng, rule["every"], days, rule["every"][0]) for n in range(rule["days"])}


def _call(tool, **args):
    return {"calls": [{"tool": tool, "args": args}]}


class Owner:
    """What he says on one day. He remembers what he said, so he can change his mind or forget it."""

    KINDS = ("taste", "view", "interest", "todo", "chat")

    def __init__(self, habits, rng):
        self.habits, self.rng = habits, rng
        self.tastes, self.todos = {}, []

    def says(self) -> dict:
        return getattr(self, self.rng.choice(self.KINDS))()

    def taste(self):
        topic = self.rng.choice(sorted(self.habits["tastes"]))
        value = self.tastes.get(topic)
        if value is None or self.rng.random() < self.habits["changes_mind"]:
            value = self.rng.choice([v for v in self.habits["tastes"][topic] if v != value])
        self.tastes[topic] = value
        said = _call("remember_fact", topic=f"his {topic}", value=value)
        # Said again when he comes back to a taste, so a note kept twice can happen.
        said["calls"] += _call("add_relationship_note", note=f"He likes {value} for {topic}.")["calls"]
        return {"text": f"remember that for {topic} I like {value}", **said}

    def view(self):
        topic = self.rng.choice(sorted(self.habits["her_views"]))
        return {"text": f"what do you think about {topic}?",
                **_call("form_opinion", topic=topic, opinion=self.habits["her_views"][topic], kind="view")}

    def interest(self):
        topic = self.rng.choice(self.habits["interests"])
        return {"text": f"does {topic} interest you?",
                **_call("add_interest", interest=topic, why=f"he asked about {topic}")}

    def todo(self):
        if self.todos and self.rng.random() < self.habits["forgets"]:
            words = self.rng.choice(self.todos)  # he forgot that he already said it
        else:
            words = self.rng.choice(self.habits["todos"])
        self.todos.append(words)
        return {"text": f"todo {words}", **_call("add_inbox_item", text=words)}

    def chat(self):
        return {"text": "how are you today?"}


def _review(habits, rng, day) -> list:
    if rng.random() >= habits["answers"]:
        return []
    if rng.random() < habits["approves"]:
        return [{"day": day, "at": 18.0, "do": "review", "answer": "approve"}]
    return [{"day": day, "at": 18.0, "do": "review", "answer": "reject", "why": rng.choice(habits["rejects"])}]


def _goals(habits, rng, days, away) -> list:
    rule, events = habits["goals"], []
    for number, day in enumerate(_every(rng, rule["every"], days)):
        title = f"{rule['titles'][number % len(rule['titles'])]} ({number + 1})"
        end = day + rng.randint(*rule["lasts"])
        while end in away:
            end += 1
        how = "done" if rng.random() < rule["finishes"] else "drop"
        if day not in away:
            events.append({"day": day, "at": 9.5, "do": "goal", "title": title})
            events.append({"day": end, "at": 19.0, "do": "end_goal", "title": title, "how": how})
    return events


def _owner(habits, seed, days) -> list:
    rng = random.Random(f"policy-owner-{seed}")
    away, him = _away(rng, habits["away"], days), Owner(habits, rng)
    events = _goals(habits, rng, days, away)
    for day in range(1, days + 1):
        if day in away:
            continue
        for _ in range(rng.randint(*habits["talks"])):
            at = round(rng.uniform(*habits["hours"]), 1)
            events.append({"day": day, "at": at, "do": "say", **him.says()})
        events += _review(habits, rng, day)
    return events


def _visitor(habits, seed, days) -> list:
    rng = random.Random(f"policy-{habits['id']}-{seed}")
    away = _away(rng, habits["away"], days)
    return [{"day": day, "at": habits["hour"], "do": "visitor", "who": habits["id"], **rng.choice(habits["says"])}
            for day in _every(rng, habits["every"], days) if day not in away]


def _trouble(rule, seed, days) -> list:
    rng, events = random.Random(f"policy-trouble-{seed}"), []
    for day in _every(rng, rule["every"], days, 3):
        what, name = rng.choice(rule["kinds"])
        events.append({"day": day, "at": 11.0, "do": "break", "what": what, "name": name})
        events.append({"day": day + rng.randint(*rule["days"]), "at": 10.0, "do": "fix", "what": what})
    return events


def expand(policies, seed, days) -> dict:
    """A scenario with every event dated."""
    events = [*OPENING, *_owner(policies["owner"], seed, days), *_trouble(policies["trouble"], seed, days)]
    for visitor in policies["visitors"]:
        events += _visitor(visitor, seed, days)
    events = sorted((e for e in events if e["day"] <= days), key=lambda e: (e["day"], e["at"]))
    return {"about": policies["about"], "events": events}
