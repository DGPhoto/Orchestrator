import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v03_support import ROOT, V03Case  # noqa: I001  (sets up the test environment first)
from orchestrator import __version__, cli
from orchestrator.core import controlauth
from orchestrator.core.util import ProcessLock
from orchestrator.ui import commands


class Questions(V03Case):
    def setUp(self):
        super().setUp()
        q = self.instance / 'questions' / 'questions.json'
        q.parent.mkdir()
        q.write_text(json.dumps({'items': [
            {'id': 'Q-007', 'status': 'open', 'task': 'T03', 'created': '2026-12-21T08:05:00Z',
             'problem': 'Which colour?\nPlease choose.', 'recommendation': 'Blue', 'recipient': 'human'},
            {'id': 'Q-001', 'status': 'answered', 'problem': 'Old', 'recipient': 'human'}]}), encoding='utf-8')

    def inbox(self):
        return [json.loads(p.read_text(encoding='utf-8')) for p in (self.instance / 'control' / 'inbox').glob('*.json')]

    def test_questions_lists_open_with_how_to_answer(self):
        self.assertEqual(self.ork('questions'), 0)
        self.assertIn('1 question(s) waiting for your answer', self.text)
        self.assertIn('Q-007  Task T03  (asked 2026-12-21 08:05:00 +00:00)', self.text)
        self.assertIn('   Which colour?\n   Please choose.', self.text)
        self.assertIn('Suggested answer: Blue', self.text)
        self.assertIn('Answer with: ork answer Q-007 "your answer"', self.text)
        self.assertNotIn('Q-001', self.text)

    def test_questions_show_the_choices(self):
        path = self.instance / 'questions' / 'questions.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['items'][0]['alternatives'] = ['Blue: calm', 'Red: loud']
        data['items'].append({'id': 'Q-008', 'status': 'open', 'problem': 'Pick:\nA: first\nB: second',
                              'alternatives': ['A: first', 'B: second'], 'recipient': 'human'})
        path.write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(self.ork('questions'), 0)
        self.assertIn('   Please choose.\n   Choices:\n   - Blue: calm\n   - Red: loud\n   Suggested answer: Blue',
                      self.text)
        # Scelte già scritte nella domanda: non ripetute.
        self.assertEqual(self.text.count('A: first'), 1)
        self.assertEqual(self.text.count('Choices:'), 1)

    def test_no_questions(self):
        (self.instance / 'questions' / 'questions.json').unlink()
        self.assertEqual(self.ork('questions'), 0)
        self.assertIn('No questions are waiting', self.text)

    def test_answer_sends_signed_request(self):
        self.assertEqual(self.ork('answer', 'Q-007', 'Use blue'), 0)
        [req] = self.inbox()
        self.assertEqual((req['cmd'], req['by'], req['args']['question'], req['args']['text']),
                         ('answer', 'human', 'Q-007', 'Use blue'))
        self.assertFalse(req['args']['lift_quarantine'])
        self.assertTrue(controlauth.verify(self.instance, req))
        self.assertIn('Your answer was saved.', self.text)

    def test_answer_from_file(self):
        path = self.root / 'answer.txt'
        path.write_text('Long answer\nwith lines', encoding='utf-8')
        self.assertEqual(self.ork('answer', 'Q-007', '--file', str(path)), 0)
        self.assertEqual(self.inbox()[0]['args']['text'], 'Long answer\nwith lines')

    def test_answer_checks_before_sending(self):
        self.assertEqual(self.ork('answer', 'Q-007'), 2)
        self.assertIn('ork answer Q-007 "Yes, go ahead"', self.text)
        self.assertEqual(self.ork('answer', 'Q-999', 'x'), 1)
        self.assertIn('Q-999 was not found', self.text)
        self.assertEqual(self.ork('answer', 'Q-001', 'x'), 1)
        self.assertIn('already answered', self.text)
        self.assertEqual(self.ork('answer', 'Q-007', '--file', str(self.root / 'none.txt')), 2)
        self.assertFalse((self.instance / 'control' / 'inbox').exists())

    def test_answer_confirmed_by_running_engine(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)

        def accept():
            for path in (self.instance / 'control' / 'inbox').glob('*.json'):
                out = self.instance / 'control' / 'processed' / path.name
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps({'result': {'ok': False, 'error': 'question closed'}}), encoding='utf-8')
        self.clock.hooks.append(accept)
        self.assertEqual(self.ork('answer', 'Q-007', 'x'), 1)
        self.assertIn('refused: question closed', self.text)


class Simple(V03Case):
    def test_version(self):
        self.assertEqual(self.orch_default('version'), 0)
        self.assertEqual(self.text.strip(), f'Orchestrator {__version__} (Python 3.12.1)')

    def test_help_and_no_arguments(self):
        for args in (['help'], [], ['--help']):
            self.assertEqual(self.orch_default(*args), 0)
            for name in ('start', 'stop', 'pause', 'resume', 'status', 'log', 'questions', 'answer', 'doctor',
                         'menu', 'new-project', 'version', 'help', '--no-log-window', '--lines N', 'Ctrl+C'):
                self.assertIn(name, self.text)

    def test_new_project_is_available(self):
        # V06: the wizard is registered; without AI assistants it explains and exits cleanly.
        for name in ('new-project',):
            self.assertIn(name, commands.COMMANDS)
            self.assertEqual(self.orch_default(name), 0)
            self.assertIn('No AI assistant was found', self.text)
            self.assertIn('No project was created', self.text)

    def test_user_text_has_no_internal_jargon(self):
        text = commands.HELP + commands.NO_PROJECT
        for word in ('gate', 'SHA', 'worktree', 'quarantine', 'supervise', 'git '):
            self.assertNotIn(word, text)

    def test_unexpected_ctrl_c_exits_quietly(self):
        def interrupted(a, ctx):
            raise KeyboardInterrupt
        with patch.dict(commands.COMMANDS, {'status': interrupted}):
            self.assertEqual(self.ork('status'), 130)
        self.assertNotIn('Traceback', self.text)


class CliIntegration(unittest.TestCase):
    def test_cli_dispatches_orch_commands(self):
        with patch('orchestrator.ui.commands.main', return_value=7) as ork:
            self.assertEqual(cli.main(['ork', '--instance', 'X', 'status']), 7)
        ork.assert_called_once_with(['--instance', 'X', 'status'])

    def test_engine_commands_unchanged(self):
        # The 3.x "status" still prints the engine status, not the simple one.
        with tempfile.TemporaryDirectory() as tmp, patch('orchestrator.cli.cmd_status', return_value=0) as status, \
                patch('orchestrator.ui.commands.main') as ork:
            self.assertEqual(cli.main(['--instance', tmp, 'status']), 0)
        status.assert_called_once()
        ork.assert_not_called()

    def test_post_and_send_keep_working(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch('orchestrator.core.controlauth.control_key', return_value=b'k'):
            instance = Path(tmp)
            rid = cli.post(instance, 'pause', 'human', {})
            self.assertIsNone(cli.processed_result(instance, rid))
            out = instance / 'control' / 'processed' / f'{rid}.json'
            out.parent.mkdir(parents=True)
            out.write_text(json.dumps({'result': {'ok': True}}), encoding='utf-8')
            self.assertEqual(cli.processed_result(instance, rid), {'ok': True})


class Launchers(unittest.TestCase):
    def test_windows_launcher(self):
        raw = (ROOT / 'launchers' / 'ork.cmd').read_bytes()
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))  # CRLF line endings for cmd.exe
        text = raw.decode('ascii')
        self.assertIn('-m orchestrator ork %*', text)
        self.assertIn('exit /b %ERRORLEVEL%', text)
        self.assertIn('py -3', text)
        self.assertIn('sys.version_info < (3, 10)', text)
        self.assertIn('https://www.python.org/downloads/', text)
        self.assertIn('set "PYTHONPATH=%ENGINE%;%PYTHONPATH%"', text)

    def test_posix_launcher_text(self):
        text = (ROOT / 'launchers' / 'ork').read_text(encoding='ascii')
        self.assertTrue(text.startswith('#!/bin/sh\n'))
        self.assertNotIn('\r', text)
        self.assertIn('exec "$python" -m orchestrator ork "$@"', text)

    @unittest.skipIf(os.name == 'nt', 'POSIX shell launcher')
    def test_posix_launcher_runs_from_engine_and_launchers_folder_and_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            link = tmp / 'ork'
            link.symlink_to(ROOT / 'launchers' / 'ork')
            env = {'PATH': os.pathsep.join([str(Path(sys.executable).parent), os.environ.get('PATH', '')]),
                   'HOME': str(tmp), 'XDG_CONFIG_HOME': str(tmp / 'cfg')}
            for launcher in (ROOT / 'launchers' / 'ork', link):
                out = subprocess.run(['sh', str(launcher), 'version'], cwd=tmp, env=env,
                                     capture_output=True, text=True, timeout=60)
                self.assertEqual(out.returncode, 0, out.stderr)
                self.assertIn(f'Orchestrator {__version__}', out.stdout)
            out = subprocess.run(['sh', str(link), 'status'], cwd=tmp, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 2)
            self.assertIn('ork new-project', out.stderr)


if __name__ == '__main__':
    unittest.main()
