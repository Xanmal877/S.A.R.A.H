"""In-memory wire validation and attachment math; no GTK or D-Bus dependency."""

from dataclasses import dataclass
import json

MARKER_WIDTH = 41
MARKER_HEIGHT = 21

# Exactly the same integer-pixel silhouette is used for paint and pointer input.
MARKER_ROWS = tuple(
    (20 - half, y, 2 * half + 1, 1)
    for y in range(MARKER_HEIGHT)
    for half in (2 * min(y, MARKER_HEIGHT - 1 - y),)
)


@dataclass(frozen=True)
class Event:
    kind: str
    target: int | None = None
    rect: tuple[float, float, float, float] | None = None


def decode_event(sender, owner, raw):
    if not owner or not owner.startswith(":") or sender != owner or len(raw) > 256:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    kind = data.get("event")
    if kind == "ready" and data.keys() == {"event"}:
        return Event(kind)
    target = data.get("id")
    if type(target) is not int or not 1 <= target <= 2**31 - 1:
        return None
    if kind in ("hidden", "lost") and data.keys() == {"event", "id"}:
        return Event(kind, target)
    rect = data.get("rect")
    if kind == "frame" and data.keys() == {"event", "id", "rect"}:
        if (isinstance(rect, list) and len(rect) == 4
                and all(type(n) in (int, float) and abs(n) <= 32768 for n in rect)
                and rect[2] > 0 and rect[3] > 0):
            return Event(kind, target, tuple(rect))
    return None


class Attachment:
    """A vanished selection never transfers to the next fixture automatically."""

    def __init__(self):
        self.target = None
        self.selected = None
        self.rect = None

    def update(self, event):
        if event.kind == "frame" and event.target != self.target:
            self.target = event.target
            self.selected = None
        if self.target is None or event.target != self.target:
            return
        self.rect = event.rect
        if event.kind == "lost":
            self.target = self.selected = None

    def position(self, width, height):
        if self.selected is None or self.selected != self.target or self.rect is None:
            return None
        x, y, w, _ = self.rect
        left = round(x + (w - MARKER_WIDTH) / 2)
        top = round(y)
        if 0 <= left <= width - MARKER_WIDTH and 0 <= top <= height - MARKER_HEIGHT:
            return left, top
        return None
