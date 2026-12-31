"""How much one outcome matters, 0 to 1, by fixed rules (AUTO-06)."""

WORTH_A_LINE = 0.3
ROUTINE_CHECKS = 5
ROUTINE_CHANCE = 0.8
_BASE = {"failed": 0.8, "confirmed": 0.5, "unchecked": 0.4}
_SURPRISE = _MOVED_A_GOAL = _FIRST_TIME = 0.2
_ROUTINE = 0.3


def of(success: bool, confirmed: bool, expected, surprised: bool, moved_goal: bool) -> float:
    """`expected` is the proposal's own forecast; None or empty means no experience yet."""
    kind = "failed" if not success else "confirmed" if confirmed else "unchecked"
    value = _BASE[kind] + _SURPRISE * surprised + _MOVED_A_GOAL * moved_goal
    if not isinstance(expected, dict) or not expected.get("checked"):
        value += _FIRST_TIME
    elif success and expected["checked"] >= ROUTINE_CHECKS and expected.get("chance", 0) >= ROUTINE_CHANCE:
        value -= _ROUTINE
    return round(max(0.0, min(1.0, value)), 2)
