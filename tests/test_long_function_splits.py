"""Characterization of process_attack, fetch_questions_from_api and cleanup.

discord, aiohttp and pytz are stubbed: nothing here connects anywhere.
"""
import asyncio
import contextlib
import copy
import importlib
import importlib.util
import io
import json
import os
import random
import re
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = Path(__file__).with_name('long_function_splits_golden.json')


def _passthrough(*args, **kwargs):
    if len(args) == 1 and callable(args[0]) and not kwargs:
        return args[0]
    return _passthrough


class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return _Anything


class _Anything(metaclass=_Meta):
    def __init__(self, *args, **kwargs):
        pass


def _loop(**_kwargs):
    def wrap(func):
        func.before_loop = _passthrough
        return func
    return wrap


def _stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    module.__getattr__ = lambda attr: _Anything
    return module


class ClientError(Exception):
    pass


def _load_cogs():
    ui = _stub('discord.ui', button=_passthrough)
    app_commands = _stub('discord.app_commands', command=_passthrough, describe=_passthrough,
                         guild_only=_passthrough, default_permissions=_passthrough)
    cog = type('Cog', (), {'listener': staticmethod(lambda *a: _passthrough)})
    commands = _stub('discord.ext.commands', Cog=cog, command=_passthrough)
    tasks = _stub('discord.ext.tasks', loop=_loop)
    ext = _stub('discord.ext', commands=commands, tasks=tasks)
    package = types.ModuleType('splitcogs')
    package.__path__ = [str(ROOT / 'discord' / 'Cogs')]
    stubs = {
        'discord': _stub('discord', ui=ui, app_commands=app_commands, ext=ext),
        'discord.ui': ui, 'discord.app_commands': app_commands, 'discord.ext': ext,
        'discord.ext.commands': commands, 'discord.ext.tasks': tasks,
        'aiohttp': _stub('aiohttp', ClientError=ClientError),
        'pytz': _stub('pytz'), 'splitcogs': package,
    }
    with patch.dict(sys.modules, stubs):
        return (importlib.import_module('splitcogs.RPGCog'),
                importlib.import_module('splitcogs.QuizCog'))


def _load_script():
    spec = importlib.util.spec_from_file_location('split_migrate', ROOT / 'scripts' / 'migrate_legacy_goals.py')
    module = importlib.util.module_from_spec(spec)
    with patch('logging.basicConfig'), patch.object(sys, 'path', list(sys.path)):
        spec.loader.exec_module(module)
    return module


RPGCog, QuizCog = _load_cogs()


class _Log:
    def __init__(self, events):
        self.events = events

    def __getattr__(self, level):
        def record(message, *args):
            entry = ['log', level, message % args if args else message]
            if level == 'exception':
                entry.append(getattr(sys.exc_info()[0], '__name__', None))
            self.events.append(entry)
        return record


class _Golden(unittest.TestCase):
    """Set SPLIT_RECORD=1 to re-record; only ever done against the pre-split code."""

    def assertGolden(self, key, value):
        value = json.loads(json.dumps(value))
        recorded = json.loads(GOLDEN.read_text()) if GOLDEN.exists() else {}
        if os.environ.get('SPLIT_RECORD'):
            recorded[key] = value
            GOLDEN.write_text(json.dumps(recorded, indent=1, sort_keys=True, ensure_ascii=False) + '\n')
        self.assertEqual(value, recorded[key], key)


# --- process_attack -----------------------------------------------------------

def _monster(health=500, attack=12, name='Goblin'):
    return {'name': name, 'health': health, 'attack': attack}


def _attack(skill=None, seed=0, user=None, skills=None):
    events = []
    cog = RPGCog.RPG.__new__(RPGCog.RPG)
    cog.SKILLS = skills or {
        2: [{'name': 'Power Strike'}, {'name': 'Mana Shield'}],
        4: [{'name': 'Fireball'}, {'name': 'Dodge'}],
    }
    state = copy.deepcopy(RPGCog.DEFAULT_USER)
    state.update(current_monster=_monster())
    state.update(copy.deepcopy(user or {}))
    for key, value in list(state.items()):
        if value is None:
            del state[key]
    cog.user_data = {'7': state}

    def spy(name, result=None):
        real = getattr(cog, name)

        def call(*args, **kwargs):
            events.append([name, [a for a in args if a is not state], kwargs])
            return real(*args, **kwargs) if result is None else result
        setattr(cog, name, call)

    spy('get_world_location', ('Forest', None))
    spy('advance_quest_progress')
    spy('add_to_inventory')
    spy('generate_random_item')
    clock = types.SimpleNamespace(now=lambda: types.SimpleNamespace(timestamp=lambda: 1234.5))
    interaction = types.SimpleNamespace(user=types.SimpleNamespace(id=7))
    random.seed(seed)
    with patch.object(RPGCog, 'save_json', lambda path, data: events.append(['save', path.name, copy.deepcopy(data)])), \
            patch.object(RPGCog, 'datetime', types.SimpleNamespace(datetime=clock)):
        result = asyncio.run(cog.process_attack(interaction, skill))
    return {'result': result, 'user': state, 'events': events, 'next_draw': random.random()}


class ProcessAttackTests(_Golden):
    def test_early_returns(self):
        self.assertGolden('attack_early', [
            _attack(user={'defeated': True}),
            _attack(user={'current_monster': None}),
            _attack('Nope'),
            _attack('Power Strike', user={'stamina': 9}),
            _attack('Fireball', user={'mana': 14}),
        ])

    def test_each_action_against_a_surviving_monster(self):
        for skill in (None, 'Power Strike', 'Mana Shield', 'Fireball', 'Dodge'):
            self.assertGolden(f'attack_{skill}', [_attack(skill, seed) for seed in range(12)])

    def test_skill_without_special_effect_and_arcane_discount(self):
        self.assertGolden('attack_other', [
            _attack('Jab', skills={2: [{'name': 'Jab'}]}),
            _attack('Fireball', user={'factions': {'ARCANE_ORDER': 1}, 'mana': 12}),
            _attack('Power Strike', user={'factions': {'ARCANE_ORDER': 1}}),
        ])

    def test_player_defeat(self):
        weak = {'health': 3}
        self.assertGolden('attack_defeat', [
            _attack(user=weak), _attack('Mana Shield', user=weak), _attack('Power Strike', user=weak),
            *[_attack('Dodge', seed, user=weak) for seed in range(4)],
        ])

    def test_kills_loot_and_level_ups(self):
        dying = {'current_monster': _monster(health=1)}
        quest = {'active_quests': [{'id': 'q', 'objective': {'type': 'kill', 'biome': 'Forest'}}]}
        self.assertGolden('attack_kill', [_attack(seed=seed, user={**dying, **quest}) for seed in range(20)])
        rich = {'current_monster': _monster(health=1, attack=150), 'skills': ['Mana Shield']}
        self.assertGolden('attack_levels', [
            _attack(user=rich), _attack('Dodge', user=rich),
            _attack(user={**rich, 'level': 3, 'experience': 290}),
        ])


# --- fetch_questions_from_api -------------------------------------------------

def _question(text='Q &amp; A?', category='General Knowledge', correct='Yes &quot;1&quot;', wrong=('No', 'Maybe', 'Never')):
    return {'category': category, 'question': text, 'correct_answer': correct, 'incorrect_answers': list(wrong)}


def _ok(*questions):
    return {'response_code': 0, 'results': list(questions)}


def _fetch(replies, data=None, used=None, existing=None, refresh=None, save_fails=None, seed=0):
    events = []
    replies = list(replies)
    refresh = list(refresh if refresh is not None else ['T2', 'T3', 'T4'])
    cog = QuizCog.Quiz.__new__(QuizCog.Quiz)
    cog.data = {'session_token': 'T1'} if data is None else data
    cog.used_questions = used or {}
    cog.questions = existing or {}

    class Response:
        def __init__(self, reply):
            self.reply = reply

        async def __aenter__(self):
            if self.reply[0] == 'enter':
                raise self.reply[1]
            return self

        async def __aexit__(self, *exc):
            events.append(['response closed'])

        def raise_for_status(self):
            if self.reply[0] == 'status':
                raise self.reply[1]

        async def json(self):
            if self.reply[0] == 'json':
                raise self.reply[1]
            return self.reply[1]

    class Session:
        def __init__(self, timeout, headers):
            events.append(['session', headers])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            events.append(['session closed'])

        def get(self, url, params):
            events.append(['get', url, dict(params)])
            reply = replies.pop(0)
            return Response(reply if isinstance(reply, tuple) else ('data', reply))

    def token(kind):
        async def call(*args):
            events.append([kind, *args])
            value = refresh.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        return call

    def save(path, payload):
        events.append(['save', path.name, copy.deepcopy(payload)])
        if path.name == save_fails:
            raise OSError('disk full')

    async def sleep(seconds):
        events.append(['sleep', seconds])

    cog.get_session_token = token('get_token')
    cog.reset_session_token = token('reset_token')
    random.seed(seed)
    with patch.object(QuizCog, 'save_json', save), \
            patch.object(QuizCog, 'logger', _Log(events)), \
            patch.object(QuizCog.aiohttp, 'ClientSession', Session, create=True), \
            patch.object(QuizCog.asyncio, 'sleep', sleep):
        try:
            result = asyncio.run(cog.fetch_questions_from_api())
        except Exception as error:
            result = ['raised', type(error).__name__, str(error)]
    return {'result': result, 'data': cog.data, 'questions': cog.questions, 'events': events,
            'unused_replies': len(replies), 'next_draw': random.random()}


class FetchQuestionsTests(_Golden):
    def test_accepts_filters_and_shuffles_questions(self):
        batch = [
            _question(), _question('Used', correct='x'), _question('Off', category='Sports'),
            _question('Dupes', wrong=('No', 'No', 'Yes &quot;1&quot;')),
            _question('Film?', category='Entertainment: Film'), _question('Last'),
        ]
        self.assertGolden('fetch_accept', [
            _fetch([_ok(*batch)], used={'General Knowledge': [{'question': 'Used'}]},
                   existing={'General Knowledge': [{'question': 'old'}]}),
            _fetch([_ok(*batch)], data={'session_token': 'T1', 'enabled_categories': ['Sports', 'Entertainment: Film']}),
            _fetch([_ok(_question(category='Sports'))]),
            _fetch([_ok(_question())], data={}),
            _fetch([_ok(_question())], save_fails='questions.json'),
            _fetch([_ok(_question(), {'category': 'General Knowledge'})]),
        ])

    def test_token_cannot_be_obtained(self):
        self.assertGolden('fetch_no_token', [
            _fetch([], data={}, refresh=[RuntimeError('nope')]),
            _fetch([], data={'session_token': None}, save_fails='quiz-data.json'),
        ])

    def test_transport_failures(self):
        timeout = ('enter', asyncio.TimeoutError())
        broken = ('status', ClientError('boom'))
        garbled = ('json', ValueError('bad json'))
        self.assertGolden('fetch_transport', [
            _fetch([timeout, timeout, _ok(_question())]),
            _fetch([timeout] * 3),
            _fetch([broken, garbled, _ok(_question())]),
            _fetch([broken] * 3),
            _fetch([timeout, timeout, garbled]),
            _fetch([('enter', KeyError('other'))]),
        ])

    def test_response_codes(self):
        self.assertGolden('fetch_codes', [
            _fetch([{'response_code': 1}]),
            _fetch([{'response_code': 2}]),
            _fetch([{}]),
            _fetch([_ok()]),
            _fetch([{'response_code': 0}]),
            _fetch([{'response_code': 3}, {'response_code': 4}, _ok(_question())]),
            _fetch([{'response_code': 3}] * 3),
            _fetch([{'response_code': 4}] * 3),
            _fetch([{'response_code': 3}], refresh=[RuntimeError('no new')]),
            _fetch([{'response_code': 4}], refresh=[RuntimeError('no reset')]),
            _fetch([{'response_code': 4}], save_fails='quiz-data.json'),
        ])


# --- migrate_legacy_goals.cleanup ---------------------------------------------

class CleanupTests(_Golden):
    ROW = {'goal': 'Ship phase 1', 'status': 'active'}

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, SARAH_STATE_DIR=temp.name, HOME=str(self.root / 'home'))
        env.start()
        self.addCleanup(env.stop)
        from modules.soul.identity_state.identity_state import _clear_identity_state_cache
        _clear_identity_state_cache()
        self.addCleanup(_clear_identity_state_cache)
        self.script = _load_script()

    def folder(self, name, identity=None):
        folder = self.root / 'state' / name
        folder.mkdir(parents=True)
        if identity is not None:
            (folder / 'identity_state.json').write_text(json.dumps(identity))
        return folder

    def normalise(self, text):
        text = text.replace(str(self.root), '<root>')
        text = re.sub(r'\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d)?', '<time>', text)
        ids = {}
        return re.sub(r'\bg(oal)?[-_][0-9a-f][0-9a-f_-]{5,}',
                      lambda m: ids.setdefault(m.group(0), f'<goal{len(ids)}>'), text)

    def run_cleanup(self, name, dry_run=False, store=None):
        events = []
        stamp = types.SimpleNamespace(now=lambda: datetime(2026, 1, 2, 3, 4, 5, 6))
        out, err = io.StringIO(), io.StringIO()
        patches = [patch.object(self.script, 'datetime', stamp), patch.object(self.script, 'logger', _Log(events))]
        if store:
            patches.append(patch.object(self.script, 'get_goal_store', store))
        for item in patches:
            item.start()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = self.script.cleanup(name, dry_run)
        finally:
            for item in reversed(patches):
                item.stop()
        folder = self.root / 'state' / name
        files = {p.name: p.read_text() for p in sorted(folder.glob('*')) if not p.name.endswith('.lock')}
        record = json.dumps([code, out.getvalue(), err.getvalue(), events, files], sort_keys=True)
        return json.loads(self.normalise(record))

    def wall(self):
        return {
            'goals': [self.ROW, {'goal': 'Keep', 'status': 'active'}, self.ROW, 'loose text',
                      {'title': 'Ship phase 1', 'status': 'active'}, {'goal': 'Ship phase 1', 'status': 'done'}],
            'relationship_notes': [{'note': 'a'}, {'note': 'a'}, 'b', 'b', {'note': 'c'}],
        }

    def test_nothing_to_clean(self):
        self.folder('none')
        self.folder('distinct', {'goals': [{'goal': 'Other', 'status': 'active'}], 'relationship_notes': ['a', 'a']})
        self.assertGolden('cleanup_noop', [self.run_cleanup('none'), self.run_cleanup('distinct')])

    def test_full_migration_is_repeatable(self):
        self.folder('full', self.wall())
        self.assertGolden('cleanup_full', [
            self.run_cleanup('full', dry_run=True), self.run_cleanup('full'),
            self.run_cleanup('full'), self.run_cleanup('full', dry_run=True),
        ])

    def test_single_row_only_creates_the_goal(self):
        self.folder('single', {'goals': [self.ROW]})
        self.assertGolden('cleanup_single', self.run_cleanup('single'))

    def test_archive_revision_is_not_appended_twice(self):
        folder = self.folder('again', self.wall())
        (folder / 'goals_legacy_archive.json').write_text(
            json.dumps({'goals': [], 'relationship_notes': [], 'source_revisions': [0]}))
        self.assertGolden('cleanup_archived_revision', self.run_cleanup('again'))

    def test_failures(self):
        folder = self.folder('badstore', self.wall())
        (folder / 'goals.json').write_text('{')
        self.folder('changed', self.wall())
        self.folder('refused', self.wall())

        def changing(character_id):
            def list_active(limit):
                self.script.IdentityState(character_id=character_id).add_interest('late')
                return []
            return types.SimpleNamespace(list_active=list_active)

        refusing = types.SimpleNamespace(list_active=lambda limit: [], create_goal=lambda *a, **k: None)
        self.assertGolden('cleanup_failures', [
            self.run_cleanup('badstore'),
            self.run_cleanup('changed', store=changing),
            self.run_cleanup('refused', store=lambda _: refusing),
        ])


if __name__ == '__main__':
    unittest.main()
