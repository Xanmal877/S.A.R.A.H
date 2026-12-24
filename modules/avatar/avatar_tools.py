from modules.avatar.avatar_bridge import get_bridge
from modules.soul.identity_state.identity_state import active_character_id


_NOT_DELIVERED = "No avatar is connected for this character, so nothing was shown."


def _bridge():
    return get_bridge(active_character_id.get())


async def avatar_move_to(x: float, y: float, running: bool = False):
    """Sends the character's desktop avatar to a screen position. Args: x (float), y (float), running (bool, optional)."""
    bridge = _bridge()
    if not bridge:
        return "No avatar bridge running for this character."
    if not await bridge.move_to(x, y, running):
        return _NOT_DELIVERED
    return f"Sent the avatar to ({x}, {y})."


async def avatar_say(text: str):
    """Shows a speech bubble over the character's desktop avatar. Args: text (str)."""
    bridge = _bridge()
    if not bridge:
        return "No avatar bridge running for this character."
    if not await bridge.say(text):
        return _NOT_DELIVERED
    return "Sent the speech bubble to the avatar."


async def avatar_play(animation: str):
    """Plays a one-off animation (Cast/Attack/Hurt/Death) on the character's desktop avatar. Args: animation (str)."""
    bridge = _bridge()
    if not bridge:
        return "No avatar bridge running for this character."
    if not await bridge.play(animation):
        return _NOT_DELIVERED
    return f"Sent animation '{animation}' to the avatar."
