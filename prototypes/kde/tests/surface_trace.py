"""Protected #179 regression: one isolated WAYLAND_DEBUG=client stdin stream.

Checks client requests and keyboard enter events, not pointer delivery.
"""

from collections import Counter
from dataclasses import dataclass
import re
import sys

from protocol import MARKER_ROWS


CALL = re.compile(
    r"^\s*(?:(?:\[\s*[0-9]+(?:\.[0-9]+)?\s*\]|[0-9]+\.[0-9]+)\s*)?"
    r"(?:\{[^}\n]*\}\s*)?(?:->\s*)?([a-z0-9_]+)[#@]([0-9]{1,10})\.([a-z_]+)\b"
)
LAYER = "zwlr_layer_surface_v1"
INTEGER = r"(-?[0-9]{1,10})"
NIL = r"(?:nil|\(nil\))"
SEP = r"\s*,\s*"


def object_id(interface):
    return rf"{interface}[#@]([0-9]{{1,10}})"


SURFACE = object_id("wl_surface")
REGION = object_id("wl_region")
RECT = SEP.join([INTEGER] * 4)
ARGUMENTS = {
    ("wl_compositor", "create_surface"): rf"new id\s+{SURFACE}",
    ("wl_compositor", "create_region"): rf"new id\s+{REGION}",
    ("xdg_wm_base", "get_xdg_surface"): (
        rf"new id\s+{object_id('xdg_surface')}{SEP}{SURFACE}"
    ),
    ("zwlr_layer_shell_v1", "get_layer_surface"): (
        rf"new id\s+{object_id(LAYER)}{SEP}{SURFACE}{SEP}.+"
    ),
    (LAYER, "set_keyboard_interactivity"): INTEGER,
    (LAYER, "destroy"): "",
    ("xdg_surface", "destroy"): "",
    ("wl_surface", "attach"): (
        rf"(?:{object_id('wl_buffer')}|{NIL}){SEP}{INTEGER}{SEP}{INTEGER}"
    ),
    ("wl_surface", "set_input_region"): rf"(?:{REGION}|{NIL})",
    ("wl_surface", "commit"): "",
    ("wl_surface", "destroy"): "",
    ("wl_region", "add"): RECT,
    ("wl_region", "subtract"): RECT,
    ("wl_region", "destroy"): "",
    ("wl_keyboard", "enter"): rf"{INTEGER}{SEP}{SURFACE}{SEP}array\[[0-9]+\]",
}
OBSERVATIONS = ("mapped_lifetimes", "buffered_commits", "xdg_enters")
VIOLATIONS = ("bad_regions", "bad_keyboard", "layer_enters", "malformed")


@dataclass
class Surface:
    role: str = ""
    role_live: bool = False
    early_enters: int = 0
    keyboard_none: bool = False
    mapped: bool = False
    buffered: bool = False
    pending_buffer: bool | None = None
    # Read only at commit. The immutable snapshot survives wl_region.destroy().
    region: frozenset | None = None


class Trace:
    def __init__(self, exercise):
        self.minimum = 2 if exercise else 1
        self.expected = frozenset(MARKER_ROWS) if exercise else frozenset()
        self.count = Counter()
        self.surfaces = {}
        self.regions = {}
        self.roles = {}

    def read(self, line):
        call = CALL.match(line)
        if call is None:
            return
        interface, object_number, event = call.groups()
        pattern = ARGUMENTS.get((interface, event))
        if pattern is None:
            return
        args = re.fullmatch(rf"\(\s*{pattern}\s*\)\s*", line[call.end():])
        if args is None:
            self.count["malformed"] += 1
            return
        values = tuple(int(value) if value is not None else None for value in args.groups())
        try:
            self.apply(interface, int(object_number), event, values)
        except (KeyError, ValueError):
            self.count["malformed"] += 1

    def apply(self, interface, number, event, values):
        if interface == "wl_compositor":
            objects, initial = (self.surfaces, Surface()) if event == "create_surface" else (
                self.regions, frozenset()
            )
            if values[0] in objects:
                raise ValueError
            objects[values[0]] = initial
        elif interface == "wl_region":
            rows = self.regions[number]
            if event == "destroy":
                del self.regions[number]
            elif event == "add" and rows is not None and values in self.expected:
                self.regions[number] = rows | {values}
            else:
                # Only exact rows (or a newly empty region) are evidence here.
                self.regions[number] = None
        elif interface in ("xdg_wm_base", "zwlr_layer_shell_v1"):
            role = "xdg_surface" if event == "get_xdg_surface" else LAYER
            role_number, surface_number = values
            surface = self.surfaces.setdefault(surface_number, Surface())
            if (role, role_number) in self.roles or surface.role_live:
                raise ValueError
            if surface.role and surface.role != role:
                raise ValueError
            self.roles[role, role_number] = surface
            surface.role = role
            surface.role_live = True
            surface.keyboard_none = False
            if role == LAYER:
                self.count["layer_enters"] += surface.early_enters
            surface.early_enters = 0
        elif interface in ("xdg_surface", LAYER):
            key = interface, number
            if event == "destroy":
                self.roles.pop(key).role_live = False
            else:
                surface = self.roles[key]
                surface.keyboard_none = values[0] == 0
                self.count["bad_keyboard"] += not surface.keyboard_none
        elif interface == "wl_keyboard":
            surface = self.surfaces.setdefault(values[1], Surface())
            if surface.role == LAYER:
                self.count["layer_enters"] += 1
            elif surface.role == "xdg_surface" and surface.role_live:
                self.count["xdg_enters"] += 1
            elif not surface.role:
                surface.early_enters += 1
        else:
            self.update_surface(number, event, values)

    def update_surface(self, number, event, values):
        if event == "destroy":
            self.surfaces.pop(number, None)
            return
        surface = self.surfaces.setdefault(number, Surface())
        if event == "attach":
            surface.pending_buffer = values[0] is not None
        elif event == "set_input_region":
            region = values[0]
            surface.region = None if region is None else self.regions[region]
        elif event == "commit":
            if surface.pending_buffer is not None:
                surface.buffered = surface.pending_buffer
                surface.pending_buffer = None
            if surface.role != LAYER or not surface.buffered:
                return
            self.count["buffered_commits"] += 1
            self.count["bad_regions"] += surface.region != self.expected
            self.count["bad_keyboard"] += not (surface.role_live and surface.keyboard_none)
            if not surface.mapped:
                self.count["mapped_lifetimes"] += 1
                surface.mapped = True

    def report(self):
        passed = (
            self.count["mapped_lifetimes"] >= self.minimum
            and self.count["xdg_enters"] > 0
            and not any(self.count[key] for key in VIOLATIONS)
        )
        counters = " ".join(f"{key}={self.count[key]}" for key in OBSERVATIONS + VIOLATIONS)
        print("PASS" if passed else "FAIL", counters)
        return 0 if passed else 1


def main():
    if sys.argv[1:] not in (["--exercise"], ["--render"]):
        print("FAIL usage_errors=1")
        return 2
    trace = Trace(exercise=sys.argv[1] == "--exercise")
    try:
        for line in sys.stdin:
            trace.read(line)
    except (OSError, UnicodeError):
        trace.count["malformed"] += 1
    return trace.report()


if __name__ == "__main__":
    sys.exit(main())
