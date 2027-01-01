"""The narrow door from lived home events to an unsolicited spoken opening."""
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from modules.inner_world import choice
from modules.inner_world.home import HomeError, load_home


class Story(NamedTuple):
    event: tuple[str, float]
    text: str


@lru_cache(maxsize=1)
def _authored_home():
    # Do not take a path, text, or lookup table from the active home or its save.
    return load_home(Path(__file__).with_name('home.json'))


def recent(life, attempted=(), *, reserved=None):
    """Return only bundled text, never text supplied by a saved history row."""
    state = life.state
    if not state['history']:
        return None
    try:
        authored = _authored_home()
    except HomeError:
        return None
    derived = {'world', 'actions', 'state', 'renewals'}
    if any(life.home.get(key) != value for key, value in authored.items() if key not in derived):
        return None
    now = state['world_seconds']
    for row in reversed(state['history']):
        if row.get('succeeded') is not True or not isinstance(row.get('action'), str):
            continue
        action, at = row['action'], row.get('at')
        if type(at) not in (int, float) or not max(0, now - choice.RECENT_SECONDS) <= at <= now:
            continue
        if state['last_done'].get(action) != at or life.home['actions'].get(action) != authored['actions'].get(action):
            continue
        event = (action, at)
        if (reserved is not None and list(event) != reserved) or list(event) in attempted:
            continue
        day = (authored['clock_start'] + at) // 86400
        for story in authored['stories']:
            progress = state['stories'].get(story['id'])
            if action not in story['on'] or not progress or progress['day'] != day:
                continue
            stage = progress['stage'] - 1
            # Match a reached stage, not a wait message or something she missed.
            if 0 <= stage < len(story['stages']):
                text = story['stages'][stage]['says']
                if row.get('story') == text:
                    return Story(event, text)
    return None
