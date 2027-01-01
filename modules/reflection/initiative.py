"""An opening is her choice. The language model only supplies its wording."""
import asyncio
import logging
import re

from modules import operator_stop, quiet_hours, usage
from modules.evals.voice import style_prompt
from modules.hive.config import load_config
from modules.inner_world import choice
from modules.inner_world.life import HISTORY_LIMIT
from modules.reflection import initiative_story
from modules.soul import bearing
from modules.soul.goals import commitment

COMPANY = {
    'id': 'seek_company', 'label': 'start a conversation for company', 'drive': 'social',
    'eases': {'loneliness': 1.0, 'boredom': .1}, 'suits': {'energy': .7, 'identity': .3},
    'outcomes': [],
}
STORY = {
    'id': 'share_story', 'label': 'share something you experienced at home', 'drive': 'explore',
    'eases': {'boredom': .8, 'loneliness': .35}, 'suits': {'mind': 1.0, 'energy': .4},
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


def _opening(agent, story, offered_at=None):
    life = agent.inner_world.life
    openings = []
    # rank inserts one opportunity at a time; the competing home scores are the same in both lists.
    for offer in (COMPANY, STORY) if story else (COMPANY,):
        best = choice.chosen(life.rank(agent.soul.mental_state, opportunity=offer, offered_at=offered_at))
        if best is not None and best['id'] == offer['id']:
            openings.append(best)
    winner = max(openings, key=lambda row: row['pull'], default=None)
    return winner and winner['id']


def choose(agent):
    """Commit an attempt, never a receipt of being heard."""
    if not _allowed(agent):
        return None
    life = agent.inner_world.life
    now = life.state['world_seconds']
    with commitment.edit_state('sarah') as state:
        last = state.get('initiative', {})
        attempted = last.get('attempted', [])
        story = initiative_story.recent(life, attempted)
        intent = _opening(agent, story)
        if intent != COMPANY['id'] and last.get('active'):
            last['active'] = False
        if intent is None or last.get('active'):
            return None
        offered_at = last.get('at')
        if offered_at is not None and _opening(agent, story, offered_at) != intent:
            return None
        decision = dict(intent=intent, active=intent == COMPANY['id'], at=now, attempted=attempted)
        if intent == STORY['id']:
            event = list(story.event)
            decision.update(event=event, attempted=[*attempted, event][-HISTORY_LIMIT:])
        state['initiative'] = decision
    return intent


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
    if intent not in (COMPANY['id'], STORY['id']) or not _allowed(agent) or client.route not in ('local', 'cloud'):
        return None
    decision = commitment.read_state('sarah').get('initiative', {})
    if decision.get('intent') != intent:
        return None
    life = agent.inner_world.life
    attempted = decision.get('attempted', [])
    story = None
    if intent == STORY['id']:
        event = decision.get('event')
        if not event or event not in attempted:
            return None
        story = initiative_story.recent(life, reserved=event)
        if story is None:
            return None
    mind = agent.soul.mental_state
    system = (f'You are Sarah. {bearing.person(mind)}. Right now: {bearing.mood(mind)}.\n'
              + style_prompt('sarah') + 'Only supply the spoken words. No role labels or actions.')
    offer = STORY if story else COMPANY
    prompt = (f'You decided to {offer["label"]}. Nobody has spoken first. Give one short opening '
              'in your own voice, not an offer of help. Do not invent events or what he is doing.')
    if story:
        prompt += (' Use only this detail from your experience at home. Do not add details or ask for actions.\n'
                   + story.text)
    try:
        with usage.purpose('autonomous'):
            response = await asyncio.wait_for(client.generate_response(prompt, system_prompt=system), timeout)
        words = _line(response)
        if not words:
            return False
        if not _allowed(agent):
            return None
        current = (initiative_story.recent(life, reserved=event) if story
                   else initiative_story.recent(life, attempted))
        if (story and current != story) or _opening(agent, current) != intent:
            return None
        return await asyncio.wait_for(_say(agent, words), timeout)
    except Exception as exc:
        logging.getLogger('inner_world').warning('Opening interrupted: %s', type(exc).__name__)
        return False
