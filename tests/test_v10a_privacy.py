"""V10A: no secret, token or environment variable reaches the history; home paths become ``~``."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import helpers  # noqa: F401  (test home folder and guard against reading the real one)
from orchestrator.core import history
from orchestrator.core.util import FakeClock

ENV_SECRET = 'q8Zr-env-value-77f1'
TOKENS = ['sk-ant-api03-abcdefghijklmnop', 'ghp_' + 'A' * 36, 'github_pat_' + 'b' * 30,
          'sk-' + 'c' * 40, 'AKIA' + 'D' * 16]


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.instance = Path(tmp.name) / 'inst'
        self.clock = FakeClock()
        self.clock.t = 1797861600.0

    def files(self):
        return ''.join((self.instance / name).read_text(encoding='utf-8')
                       for name in ('history.jsonl', 'history.log'))

    def test_secrets_and_environment_are_never_written(self):
        with patch.dict('os.environ', {'MY_SERVICE_TOKEN': ENV_SECRET}):
            sid = history.open_session(
                self.instance,
                {'autonomy': 'balanced', 'api_key': 'plain-key-123', 'env': {'PATH': '/usr/bin', 'X': ENV_SECRET},
                 'nested': {'password': 'hunter2-long', 'tokens': ['x'], 'ok': 'visible'}},
                self.clock, home='/nonexistent-home', boot=1.0,
                command=['start', '--token', 'abcdefgh123', '--api-key=zzz999yyy', '--coders', '2'])
            for token in TOKENS:
                history.record(self.instance, sid, 'answer', question='Q-001', text=f'here: {token} done',
                               clock=self.clock)
            history.record(self.instance, sid, 'command', argv=['answer', 'Q-2', f'value {ENV_SECRET}'],
                           clock=self.clock)
            history.record(self.instance, sid, 'settings', changes={'validation': ['pytest', 'TOKEN=abcdef1234 run']},
                           environment={'HOME': '/x'}, clock=self.clock)
            history.record(self.instance, sid, 'command', argv=['x'], authorization='Bearer abcdefghijklmnopq',
                           clock=self.clock)
            history.close_session(self.instance, sid, summary={'secret_note': 'abc123456'}, clock=self.clock)
        text = self.files()
        for leaked in [ENV_SECRET, 'plain-key-123', 'hunter2-long', 'abcdefgh123', 'zzz999yyy', 'abcdef1234',
                       'abcdefghijklmnopq', 'abc123456', '/usr/bin', 'PATH', *TOKENS]:
            self.assertNotIn(leaked, text)
        last = history.last_session(self.instance)
        self.assertNotIn('env', last['options'])
        self.assertEqual(last['options']['api_key'], '***')
        self.assertEqual(last['options']['nested'], {'password': '***', 'tokens': '***', 'ok': 'visible'})
        self.assertEqual(last['options']['autonomy'], 'balanced')
        self.assertEqual(last['argv'], ['start', '--token', '***', '--api-key=***', '--coders', '2'])
        self.assertIn('visible', text)

    def test_sanitize_keeps_ordinary_values(self):
        value = {'autonomy': 'supervised', 'coders': 3, 'log_window': False, 'ratio': 0.5, 'none': None,
                 'paths': ['src/', 'tests/'], 'title': 'Login – page è ok'}
        self.assertEqual(history.sanitize(value, home='/nonexistent-home'), value)
        self.assertEqual(history.sanitize(('a', 'b'), home='/h'), ['a', 'b'])

    def test_home_folder_becomes_tilde_posix(self):
        # Home folders without a real name in them (any folder can be the home folder).
        home = '/srv/person'
        clean = history.sanitize({'folder': '/srv/person/Projects/app', 'home': '/srv/person',
                                  'other': '/srv/person2/x', 'cmd': 'cd "/srv/person/a b" && x',
                                  'inside': '/data/srv/person/x'}, home=home)
        self.assertEqual(clean, {'folder': '~/Projects/app', 'home': '~', 'other': '/srv/person2/x',
                                 'cmd': 'cd "~/a b" && x', 'inside': '/data/srv/person/x'})

    def test_home_folder_becomes_tilde_windows(self):
        home = r'C:\Profiles\Person'
        clean = history.sanitize([r'C:\Profiles\Person\Projects\app', r'c:\PROFILES\person\x',
                                  'C:/Profiles/Person/y', r'C:\Profiles\Person2\z', r'D:\Profiles\Person\w'],
                                 home=home)
        self.assertEqual(clean, [r'~\Projects\app', r'~\x', '~/y', r'C:\Profiles\Person2\z', r'D:\Profiles\Person\w'])

    def test_instance_and_options_paths_in_files_use_tilde(self):
        home = Path(self.instance).parent
        history.open_session(self.instance, {'folder': str(home / 'Library')}, self.clock, home=home, boot=1.0)
        text = self.files()
        self.assertNotIn(str(home), text)
        last = history.last_session(self.instance)
        self.assertEqual(Path(last['instance']).parts, ('~', 'inst'))
        self.assertEqual(Path(last['options']['folder']).parts, ('~', 'Library'))
        self.assertEqual(Path(last['options']['folder'].replace('~', str(home), 1)), home / 'Library')

    def test_unicode_is_kept_as_utf8(self):
        sid = history.open_session(self.instance, {}, self.clock, home='/h', boot=1.0)
        history.record(self.instance, sid, 'task_added', task='T1', title='Pagina di accesso – più veloce 日本',
                       clock=self.clock)
        raw = (self.instance / 'history.jsonl').read_bytes()
        self.assertIn('più veloce 日本'.encode('utf-8'), raw)
        self.assertIn('più veloce 日本', (self.instance / 'history.log').read_text(encoding='utf-8'))

    def test_control_characters_do_not_reach_the_readable_log(self):
        sid = history.open_session(self.instance, {}, self.clock, home='/h', boot=1.0)
        history.record(self.instance, sid, 'answer', question='Q-1', text='a\x1b[31mred\nnext\rline',
                       clock=self.clock)
        log = (self.instance / 'history.log').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(log), 2)
        self.assertNotIn('\x1b', log[1])
        self.assertIn('"ared next line"', log[1])


if __name__ == '__main__':
    unittest.main()
