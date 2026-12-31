"""The one shape the page draws: items of {key, title, hers, tag, fields: [(label, text, hers)],
facts: [(label, short text)], bars: [(name, value, baseline)], code, details, ref, actions, tool,
look: "" | plain | compact}."""


def item(key, title, *, hers=False, tag="", fields=(), code="", details=(), ref="", actions=(),
         tool="", facts=(), bars=(), look="") -> dict:
    return {"key": str(key), "title": str(title), "hers": hers, "tag": tag,
            "fields": [[label, str(text), who] for label, text, who in fields if text not in (None, "")],
            "facts": [[label, str(text)] for label, text in facts if text not in (None, "")],
            "bars": [list(bar) for bar in bars], "code": code, "details": [str(line) for line in details],
            "ref": str(ref), "actions": list(actions), "tool": tool, "look": look}


def action(label, do, *, confirm="", ask="", danger=False, **args) -> dict:
    return {"label": label, "do": do, "args": args, "confirm": confirm, "ask": ask, "danger": danger}
