"""An opening is her choice. The language model only supplies its wording."""
import asyncio
import logging
import re
from uuid import uuid4

from modules import operator_stop, quiet_hours, usage
from modules.evals.voice import style_prompt
from modules.hive.config import load_config
from modules.inner_world import choice
from modules.inner_world.life import HISTORY_LIMIT
from modules.memory import conversation
from modules.mind import musing, notes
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


def _allowed(agent, *, reply=False):
    world = getattr(agent, 'inner_world', None)
    if getattr(agent, 'character_id', None) != 'sarah' or world is None:
        return False
    section = load_config().get('inner_world')
    if reply and not conversation.owner_opening_granted(section):
        return False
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


def choose(agent, outpulls=None):
    """Commit an attempt, never a receipt of being heard. `outpulls(intent)` weighs it against the rest."""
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
        if outpulls is not None and not outpulls(intent):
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
    if not 0 < len(text) <= conversation.OPENING_MAX_CHARS or not text.isprintable() or not any(c.isalpha() for c in text):
        return None
    if re.search(r'[{}\[\]<>`]|^(?:error|stopped by operator|system|user|assistant|sarah|tool)\s*:', text, re.I):
        return None
    return text


def _reserve_opening(agent):
    if not _allowed(agent, reply=True):
        return None
    attempt = uuid4().hex
    conversation.begin_opening(agent.character_id, attempt)
    return attempt


def _keep_played(agent, client, route, attempt, words):
    if client.route != route or not _allowed(agent, reply=True):
        return
    try:
        conversation.record_opening(agent.character_id, attempt, words, local=route == 'local')
    except (OSError, ValueError, RuntimeError) as exc:
        logging.getLogger('inner_world').warning('Could not keep opening: %s', type(exc).__name__)


async def _say(agent, words, *, client, route, attempt):
    from modules.audio.tts import tts
    if client.route != route:
        return None
    not_started = object()

    def superseded():
        return attempt is not None and not conversation.opening_is_current(agent.character_id, attempt)

    async def play():
        if superseded():
            return not_started
        return await tts.speak(words)

    task = asyncio.create_task(play() if attempt is not None else tts.speak(words))
    try:
        while not task.done():
            if client.route != route or not _allowed(agent) or superseded():
                return None
            await asyncio.wait([task], timeout=.2)
        played = await task
        if played is not_started:
            return None
        if played is True and attempt is not None:
            _keep_played(agent, client, route, attempt, words)
        return True  # A usable line went to TTS. No claim that anyone heard it.
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def _wording(client, prompt, system, timeout, story, mind, kept=''):
    """The model's words for what she decided; without a model, her own line."""
    if not usage.held(client):
        try:
            with usage.purpose('autonomous'):
                response = await asyncio.wait_for(client.generate_response(prompt, system_prompt=system), timeout)
            if not str(response).startswith('Error:'):
                return _line(response)
        except Exception as exc:  # noqa: BLE001 - any failure of her voice is silence from the model
            logging.getLogger('inner_world').warning('No voice for the opening: %s', type(exc).__name__)
    return _line(story.text if story else notes.line('sarah', 'tell_first', mind, found=kept) if kept
                 else notes.line('sarah', 'company', mind))


async def express(agent, intent, client, timeout):
    route = client.route
    if intent not in (COMPANY['id'], STORY['id']) or not _allowed(agent) or route not in ('local', 'cloud'):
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
    what, kept = (musing.to_tell('sarah', route == 'local') or [('', '')])[0] if not story else ('', '')
    if kept:
        prompt += f' You kept this to tell him, about {what}. Use only this, in your own words:\n{kept}'
    try:
        attempt = _reserve_opening(agent)
        words = await _wording(client, prompt, system, timeout, story, mind, kept)
        if not words:
            return False
        if not _allowed(agent):
            return None
        current = (initiative_story.recent(life, reserved=event) if story
                   else initiative_story.recent(life, attempted))
        if (story and current != story) or _opening(agent, current) != intent:
            return None
        if client.route != route:
            return None
        said = await asyncio.wait_for(_say(agent, words, client=client, route=route, attempt=attempt), timeout)
        if said and kept:
            musing.told('sarah', what)
        return said
    except Exception as exc:
        logging.getLogger('inner_world').warning('Opening interrupted: %s', type(exc).__name__)
        return False
