"""An opening is her choice. The language model only supplies its wording."""
import asyncio
import logging
import re

from modules import operator_stop, quiet_hours, usage
from modules.evals.voice import style_prompt
from modules.hive.config import load_config
from modules.inner_world import choice
from modules.soul import bearing
from modules.soul.goals import commitment

COMPANY = {
    'id': 'seek_company', 'label': 'start a conversation for company', 'drive': 'social',
    'eases': {'loneliness': 1.0, 'boredom': .1}, 'suits': {'energy': .7, 'identity': .3},
    'outcomes': [],
}


def _allowed(agent):
    world = getattr(agent, 'inner_world', None)
    if getattr(agent, 'character_id', None) != 'sarah' or world is None:
        return False
    section = load_config().get('inner_world')
    return (isinstance(section, dict) and section.get('enabled') is True
            and section.get('initiate_speech') is True and not world.broken
            and not world.life.state['paused'] and not getattr(agent, 'isProcessingState', False)
            and not operator_stop.is_stopped() and quiet_hours.may_speak(answering=False))


def _wants_company(agent, offered_at=None):
    life = agent.inner_world.life
    best = choice.chosen(life.rank(agent.soul.mental_state, opportunity=COMPANY, offered_at=offered_at))
    return best is not None and best['id'] == COMPANY['id']


def choose(agent):
    """Reserve an attempt, not a successful interaction. A sustained wish is one opening."""
    if not _allowed(agent):
        return None
    wants = _wants_company(agent)
    now = agent.inner_world.life.state['world_seconds']
    with commitment.edit_state('sarah') as state:
        last = state.get('initiative', {})
        if not wants:
            if last:
                last['active'] = False
            return None
        if last.get('active') or (last and not _wants_company(agent, last['at'])):
            return None
        state['initiative'] = dict(intent=COMPANY['id'], active=True, at=now)
        return COMPANY['id']


def _line(response):
    if not isinstance(response, str):
        return None
    text = response.strip()
    if not 0 < len(text) <= 280 or not text.isprintable() or not any(c.isalpha() for c in text):
        return None
    if re.search(r'[{}\[\]<>`]|^(?:error|stopped by operator|system|user|assistant|sarah|tool)\s*:', text, re.I):
        return None
    return text


async def _say(agent, words):
    from modules.audio.tts import tts

    task = asyncio.create_task(tts.speak(words))
    try:
        while not task.done():
            if not _allowed(agent):
                return None
            await asyncio.wait([task], timeout=.2)
        await task
        return True  # A usable line went to TTS. No claim that anyone heard it.
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def express(agent, intent, client, timeout):
    if intent != COMPANY['id'] or not _allowed(agent) or client.route not in ('local', 'cloud'):
        return None
    mind = agent.soul.mental_state
    system = (f'You are Sarah. {bearing.person(mind)}. Right now: {bearing.mood(mind)}.\n'
              + style_prompt('sarah') + 'Only supply the spoken words. No role labels or actions.')
    prompt = (f'You decided to {COMPANY["label"]}. Nobody has spoken first. Give one short opening '
              'in your own voice, not an offer of help. Do not invent events or what he is doing.')
    try:
        with usage.purpose('autonomous'):
            response = await asyncio.wait_for(client.generate_response(prompt, system_prompt=system), timeout)
        words = _line(response)
        if not words:
            return False
        if not _allowed(agent) or not _wants_company(agent):
            return None
        return await asyncio.wait_for(_say(agent, words), timeout)
    except Exception as exc:
        logging.getLogger('inner_world').warning('Opening interrupted: %s', type(exc).__name__)
        return False
