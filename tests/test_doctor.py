import contextlib
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

import requests

import sarah_ctl
from modules import doctor, watchdog
from modules.doctor import files, reach, report, running, setup
from modules.hive import config
from modules.llmClient import LLMClient
from modules.memory.persistent_memory import PersistentMemory
from modules.memory.semantic_memory import get_semantic_store

KEY = 'PLANTED-key-0123456789abcdef'


def _tree(root):
    return {str(p.relative_to(root)): (p.lstat().st_mtime_ns, p.lstat().st_size, p.lstat().st_mode)
            for p in root.rglob('*')}


class Doctor(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.home / '.sarah'
        self.checkout = self.home / 'checkout'
        self.proc = self.home / 'proc'
        for folder in (self.checkout, self.proc / 'net'):
            folder.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {'HOME': str(self.home), 'SARAH_STATE_DIR': str(self.state)}))
        for name, leaf in (('SARAH_HOME', ''), ('CONFIG_PATH', 'hive_config.json'), ('SECRET_PATH', 'hive_secret'),
                           ('TLS_CERT_PATH', 'hive_cert.pem'), ('TLS_KEY_PATH', 'hive_key.pem')):
            self.enterContext(patch.object(config, name, str(self.state / leaf) if leaf else str(self.state)))
        self.network = [self.enterContext(patch.object(owner, name, side_effect=AssertionError('network')))
                        for owner, name in ((socket.socket, 'connect'), (socket.socket, 'connect_ex'),
                                            (socket, 'getaddrinfo'), (requests.Session, 'request'))]
        self.model = self.enterContext(patch.object(LLMClient, '_sync_generate',
                                                    side_effect=AssertionError('model')))

    def env(self, **changes):
        return doctor.Env(**{'root': self.state, 'sarah_home': self.state, 'checkout': self.checkout,
                             'proc': self.proc, 'user_home': self.home,
                             'heartbeat': str(self.state / 'heartbeat.json'), **changes})

    def put(self, name, text='', mode=0o600):
        path = self.state / name
        for folder in reversed([p for p in path.parents if p.is_relative_to(self.state)]):
            folder.mkdir(mode=0o700, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path

    def levels(self, check, env=None):
        found = check(env or self.env())
        return [f.level for f in ([found] if isinstance(found, report.Finding) else found)]

    def process(self, pid, argv=(), parent=1, sockets=(), name='python'):
        folder = self.proc / str(pid)
        (folder / 'fd').mkdir(parents=True)
        (folder / 'cmdline').write_bytes(b''.join(os.fsencode(a) + b'\0' for a in argv))
        (folder / 'stat').write_text(f'{pid} ({name}) S {parent} 0')
        (folder / 'comm').write_text(name + '\n')
        (folder / 'cwd').symlink_to(self.checkout)
        for number, inode in enumerate(sockets):
            (folder / 'fd' / str(number)).symlink_to(f'socket:[{inode}]')

    def daemon_process(self, pid=40, **options):
        self.process(pid, ('/x/.venv/bin/python', '-u', 'main.py'), **options)

    def table(self, name, rows):
        lines = ['header'] + [f'0: {address}:{port:04X} 00000000:0000 {state} 0 0 0 0 0 {inode}'
                              for address, port, state, inode in rows]
        (self.proc / 'net' / name).write_text('\n'.join(lines) + '\n')

    def test_python_version(self):
        self.assertEqual(self.levels(setup.python_version), ['ok'])
        with patch.object(setup, 'MIN_PYTHON', (99, 0)):
            self.assertEqual(self.levels(setup.python_version), ['problem'])

    def test_packages(self):
        self.assertEqual(self.levels(setup.required_packages), ['ok'])
        (self.checkout / '.venv/lib/python3.13/site-packages').mkdir(parents=True)
        self.assertEqual(self.levels(setup.required_packages), ['problem'])
        self.assertEqual(self.levels(setup.optional_features)[:3], ['note'] * 3)

    def test_config(self):
        self.assertEqual(self.levels(setup.config_file), ['note'])
        self.put('hive_config.json', json.dumps({'port': 9000, 'inner_world': {'enabled': True}}))
        self.assertEqual(self.levels(setup.config_file), ['ok'])
        self.put('hive_config.json', json.dumps(
            {'modle': 'x', 'port': KEY, 'role': [], KEY + '!': 1, 'robotics': {'mode': 'fly'}, 'inner_world': 1}))
        found = setup.config_file(self.env())
        self.assertEqual({f.level for f in found}, {'warning'})
        self.assertEqual(len(found), 6)
        self.assertIn('did you mean model?', str(found))
        self.assertNotIn(KEY, str(found))
        self.put('hive_config.json', '{')
        self.assertEqual(self.levels(setup.config_file), ['problem'])

    def test_permissions(self):
        self.assertEqual(self.levels(files.permissions), ['note'])
        self.put('state/sarah/goals.json')
        self.put('hive_cert.pem', mode=0o644)
        self.assertEqual(self.levels(files.permissions), ['ok'])
        self.put('open.json', mode=0o644)
        (self.state / 'link').symlink_to(self.checkout)
        self.assertEqual(self.levels(files.permissions), ['problem', 'warning'])
        with patch('os.getuid', return_value=os.getuid() + 1):
            self.assertIn('belong to another user', str(files.permissions(self.env())))

    def test_stores(self):
        self.assertEqual(self.levels(files.stores), ['note'])
        get_semantic_store('sarah').assert_fact(topic='t', value=KEY)
        PersistentMemory(character_id='sarah').store('k', KEY)
        before = _tree(self.home)
        self.assertEqual(self.levels(files.stores), ['ok'])
        self.assertEqual(_tree(self.home), before)
        for name in ('goals.json', 'mental_state.json', 'inbox.json', 'episodes.sqlite'):
            self.put(f'state/sarah/{name}', '{' + KEY)
        before = _tree(self.home)
        found = files.stores(self.env())
        self.assertEqual([f.level for f in found], ['problem'] * 4)
        self.assertNotIn(KEY, str(found))
        self.assertEqual(_tree(self.home), before)

    def test_disk(self):
        for free, level in ((100, 'ok'), (3, 'warning'), (0, 'problem')):
            with patch('shutil.disk_usage') as usage:
                usage.return_value.free = free * 2 ** 30
                self.assertEqual(self.levels(files.free_disk), [level])

    def test_backup_age(self):
        self.assertEqual(self.levels(files.last_backup), ['note'])
        self.put('backups/20200101T000000Z/MANIFEST.json')
        self.assertEqual(self.levels(files.last_backup), ['warning'])
        self.put(f"backups/{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}/MANIFEST.json")
        self.assertEqual(self.levels(files.last_backup), ['ok'])

    def test_automatic_backups_count_only_when_good(self):
        today = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
        self.put('backups/20200101T000000Z/MANIFEST.json')
        self.put(f'backups/{today}-auto/MANIFEST.json')
        self.assertEqual(self.levels(files.last_backup), ['ok'])
        self.put(f'backups/{today}-auto/FAILED.txt')
        self.assertEqual(self.levels(files.last_backup), ['problem', 'warning'])

    def test_status_finds_a_service_that_has_not_reported_yet(self):
        with patch.object(sarah_ctl.watchdog, 'heartbeat_snapshot', return_value=None), \
                patch.object(sarah_ctl, '_daemon_pid', return_value=None), \
                patch.object(running, 'daemon_pids', return_value=[4242]):
            code, line, _ = sarah_ctl._daemon_status()
        self.assertEqual(code, 3)
        self.assertIn('PID 4242 is alive', line)

    def test_leftovers(self):
        self.put('state/sarah/goals.json.lock')
        self.assertEqual(self.levels(files.leftovers), ['ok'])
        self.put('state/sarah/inbox.json.unreadable-1')
        os.utime(self.put('state/sarah/tmpabcd1234'), (0, 0))
        self.put('state.before-restore-1')
        self.assertEqual(self.levels(files.leftovers), ['warning', 'warning', 'note'])

    def beat(self, pid, age=0, **fields):
        self.put('heartbeat.json', json.dumps(
            {'character': 'sarah', 'pid': pid, 'tick_boottime': time.clock_gettime(time.CLOCK_BOOTTIME) - age,
             **fields}))

    def test_daemon(self):
        self.assertEqual(self.levels(running.daemon), ['note'])
        self.process(39, ('python', '/elsewhere/main.py'))
        self.assertEqual(self.levels(running.daemon), ['note'])
        self.daemon_process(40)
        self.assertEqual(self.levels(running.daemon), ['warning'])
        for age, fields, level in ((0, {}, 'ok'), (0, {'model_status': 'failed'}, 'warning'), (600, {}, 'problem')):
            self.beat(40, age, **fields)
            self.assertEqual(self.levels(running.daemon), [level])
        self.daemon_process(41)
        self.assertEqual(self.levels(running.daemon), ['problem'])

    def test_stop_latch(self):
        self.assertEqual(self.levels(running.stop_latch), ['ok'])
        self.put('operator_stop.json', '{"reason": "%s"}' % KEY)
        found = running.stop_latch(self.env())
        self.assertEqual(found.level, 'note')
        self.assertNotIn(KEY, str(found))

    def test_service_unit(self):
        self.assertEqual(self.levels(running.service_unit), ['note'])
        units = self.home / '.config/systemd/user'
        (units / 'graphical-session.target.wants').mkdir(parents=True)
        (units / 'sarah.service').write_text('[Service]\nWorkingDirectory=%h/other\n')
        self.assertEqual(self.levels(running.service_unit), ['warning', 'note'])
        (units / 'sarah.service').write_text('[Service]\nWorkingDirectory=%h/checkout\n')
        (units / 'graphical-session.target.wants/sarah.service').symlink_to(units / 'sarah.service')
        self.assertEqual(self.levels(running.service_unit), ['ok'])

    def test_listeners(self):
        self.assertEqual(self.levels(running.open_sockets), ['note'])
        self.daemon_process(sockets=(1, 2, 3))
        self.process(50, parent=40, sockets=(4, 5), name='llama-server')
        self.process(60, sockets=(9,))
        self.table('tcp', [('0100007F', 8792, '0A', 1), ('00000000', 8787, '0A', 2),
                           ('0100007F', 40000, '01', 3), ('00000000', 8090, '0A', 4), ('00000000', 22, '0A', 9)])
        self.table('udp', [('00000000', 5353, '07', 5)])
        self.table('tcp6', [('00000000000000000000000001000000', 8791, '0A', 3)])
        found = {f.text.split(' (')[0]: f.level for f in running.open_sockets(self.env())}
        self.assertEqual(found, {'TCP 127.0.0.1:8792': 'ok', 'TCP [::1]:8791': 'ok',
                                 'TCP 0.0.0.0:8787': 'problem', 'TCP 0.0.0.0:8090': 'problem',
                                 'UDP 0.0.0.0:5353': 'note'})
        for name in ('hive_secret', 'hive_cert.pem', 'hive_key.pem'):
            self.put(name, KEY)
        found = running.open_sockets(self.env())
        self.assertIn(('note', True), [(f.level, f.text.startswith('TCP 0.0.0.0:8787')) for f in found])
        self.assertNotIn(KEY, str(found))

    def test_hive(self):
        self.assertEqual(self.levels(reach.hive), ['ok'])
        self.put('hive_secret', KEY)
        self.assertEqual(self.levels(reach.hive), ['warning'])
        self.put('hive_cert.pem', KEY, 0o644)
        self.put('hive_key.pem', KEY)
        self.assertEqual(self.levels(reach.hive), ['note'])
        (self.state / 'hive_key.pem').chmod(0o644)
        self.assertEqual(self.levels(reach.hive), ['problem'])

    def test_model_route(self):
        self.put('hive_config.json', json.dumps({'api_type': 'ollama-cloud', 'model': 'gemma4:31b'}))
        self.assertIn('problem', self.levels(reach.model_route))
        self.put('ollama_api_key', KEY)
        found = reach.model_route(self.env())
        self.assertNotIn('problem', [f.level for f in found])
        self.assertNotIn(KEY, str(found))
        self.put('hive_config.json', json.dumps({'base_url': f'http://me:{KEY}@example.com'}))
        found = reach.model_route(self.env())
        self.assertEqual(found.level, 'problem')
        self.assertNotIn(KEY, str(found))
        self.put('hive_config.json', json.dumps({'api_type': 'hermes', 'model': 'luna'}))
        with patch.object(reach, 'hermes_sign_in_status', return_value='missing (run it)'):
            self.assertIn('problem', self.levels(reach.model_route))

    def test_live_asks_once_and_only_with_the_flag(self):
        self.assertEqual(reach.live_model(self.env()), [])
        self.model.assert_not_called()
        for reply, level in (('ok', 'ok'), (f'Error: {KEY}', 'problem')):
            self.model.reset_mock(side_effect=True)
            self.model.return_value = reply
            found = reach.live_model(self.env(live=True))
            self.assertEqual(found.level, level)
            self.assertIn('--live', found.text)
            self.assertNotIn(KEY, found.text)
            self.model.assert_called_once()

    def test_clock(self):
        self.assertEqual(self.levels(reach.clock), ['ok'])
        ahead = time.time() + 86400
        os.utime(self.put('state/sarah/goals.json'), (ahead, ahead))
        self.assertEqual(self.levels(reach.clock), ['warning'])

    def test_screen(self):
        self.assertEqual(self.levels(reach.screen), ['ok'])
        for text, level in (('{', 'warning'), ('{"expires_at": "2000-01-01T00:00:00"}', 'note'),
                            ('{"expires_at": "2999-01-01T00:00:00"}', 'warning')):
            self.put('screen_grant.json', text)
            self.assertEqual(self.levels(reach.screen), [level])

    def test_code_version(self):
        self.assertEqual(self.levels(reach.code_version), ['note'])

        def git(*args):
            subprocess.run(['git', '-C', str(self.checkout), '-c', 'user.name=t', '-c', 'user.email=t@t', *args],
                           check=True, capture_output=True)

        git('init', '-q')
        git('commit', '-q', '--allow-empty', '-m', 'x')
        before = _tree(self.home)
        self.assertEqual(self.levels(reach.code_version), ['ok'])
        self.assertEqual(_tree(self.home), before)
        (self.checkout / 'new').write_text('x')
        self.assertEqual(self.levels(reach.code_version), ['note'])

    def test_a_crash_in_one_check_leaves_the_others(self):
        def broken(env):
            raise KeyError(KEY)

        with patch.object(report, 'GROUPS', (('One', (broken, setup.python_version)),)):
            text = doctor.render(doctor.run(self.env()))
        self.assertIn('warning: The broken check could not check: KeyError.', text)
        self.assertIn('ok: Python', text)
        self.assertNotIn(KEY, text)

    def test_never_used_state_root_gives_no_problem_or_warning_and_writes_nothing(self):
        before = _tree(self.home)
        with patch('shutil.disk_usage') as usage:
            usage.return_value.free = 100 * 2 ** 30
            groups = doctor.run(self.env())
        self.assertEqual((doctor.counts(groups)['problem'], doctor.counts(groups)['warning']), (0, 0),
                         doctor.render(groups))
        self.assertEqual(_tree(self.home), before)
        self.assertFalse(self.state.exists())

    def command(self, *args):
        out, env = io.StringIO(), self.env(live='--live' in args)
        with contextlib.redirect_stdout(out), patch('sys.argv', ['sarah_ctl', 'doctor', *args]), \
                patch.object(doctor, 'Env', lambda live: env):
            code = sarah_ctl.main()
        return code, out.getvalue()

    def test_command_hides_planted_keys_writes_nothing_and_puts_problems_first(self):
        for name in ('hive_secret', 'hive_key.pem', 'hive_cert.pem', 'ollama_api_key'):
            self.put(name, KEY)
        self.put('hive_config.json', json.dumps({'api_type': 'ollama-cloud', 'model': 'm', 'api_key': KEY}))
        get_semantic_store('sarah').assert_fact(topic='t', value=KEY)
        self.put('state/sarah/goals.json', KEY, 0o644)
        before = _tree(self.home)
        code, text = self.command()
        data = json.loads(self.command('--json')[1])
        self.assertEqual(_tree(self.home), before)
        self.assertEqual(code, 1)
        self.assertNotIn(KEY, text + json.dumps(data))
        self.assertTrue(text.splitlines()[1].startswith('  problem:'), text)
        self.assertRegex(text.splitlines()[-1], r'^\d+ problems, \d+ warnings, \d+ notes, \d+ ok$')
        self.assertGreater(data['counts']['problem'], 0)
        self.model.assert_not_called()
        for contact in self.network:
            contact.assert_not_called()

    def test_command_exits_zero_without_problems(self):
        with patch.object(report, 'GROUPS', (('One', (setup.python_version,)),)):
            self.assertEqual(self.command()[0], 0)


if __name__ == '__main__':
    unittest.main()
