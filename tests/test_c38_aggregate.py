"""C38 – instance-wide validation log."""
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from orchestrator.core.validation import run_pre_steps, run_validation


def command(name, code):
    return {'name': name, 'command': [sys.executable, '-c', code]}


class AggregateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src = root / 'src'
        self.src.mkdir()
        self.logs = root / 'logs' / 'validation' / 'C38'
        self.live = root / 'logs' / 'tests-live.log'

    def test_existing_instance_pre_step_failure_and_rotation(self):
        self.logs.mkdir(parents=True)
        self.live.write_bytes(b'old interim log')
        old = self.logs / 'old.log'
        old.write_bytes(b'history')
        pre = dict(command('prepare', 'print(42)'), when_changed=['manifest'])
        run_pre_steps({'pre_steps': [pre]}, self.src, ['manifest'], self.logs, {})
        first = self.live.read_bytes()
        self.assertTrue(first.startswith(b'old interim log\n'))
        self.assertIn(b'step=prepare', first)
        self.assertEqual(old.read_bytes(), b'history')
        step = command('check', 'import sys; print(123); print(456, file=sys.stderr); sys.exit(7)')
        with patch('orchestrator.core.validation._ROTATE_BYTES', len(first)):
            results, _ = run_validation({'steps': [step, pre]}, self.src, self.logs, {})
        self.assertEqual(self.live.with_suffix('.log.1').read_bytes(), first)
        text = self.live.read_text(encoding='utf-8')
        self.assertRegex(text, r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ task=C38 step=check command=')
        self.assertIn(' '.join(step['command']), text)
        self.assertIn('\n123\n\n[stderr]\n456\n', text)
        self.assertTrue(text.endswith('===== exit=7 =====\n'))
        self.assertNotIn('step=prepare', text)
        stdout = Path(results[0]['log'])
        self.assertEqual(stdout.read_text(), '123\n')
        self.assertEqual(stdout.with_suffix('.stderr.log').read_text(), '456\n')

    def test_parallel_blocks_are_complete(self):
        def validate(task):
            step = command('build', f'print(("{task}" * 100 + chr(10)) * 3000, end="")')
            run_validation({'steps': [step]}, self.src, self.logs.parent / task, {})

        tasks = ['A', 'B', 'C', 'D']
        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            list(pool.map(validate, tasks))
        text = self.live.read_text(encoding='utf-8')
        self.assertEqual(text.count('===== exit='), len(tasks))
        for task in tasks:
            block = text.split(f'task={task} step=build command=', 1)[1]
            body = block.split('\n', 1)[1].split('\n===== exit=0 =====', 1)[0]
            self.assertEqual(body, (task * 100 + '\n') * 3000)

    def test_focused_and_full_summaries(self):
        step = {'name': 'suite', 'type': 'test_suite', 'tests': [command('one', 'pass')]}
        results, _ = run_validation({'steps': [step]}, self.src, self.logs, {},
                                    failed_first={'step': 'suite', 'tests': ['one']})
        text = self.live.read_text(encoding='utf-8')
        self.assertEqual(text.count('command=test_suite:suite'), 2)
        for key in ('failed_first_log', 'log'):
            self.assertIn(Path(results[0][key]).read_text(encoding='utf-8'), text)
        self.assertLess(text.index('FAILED-FIRST:'), text.index('FULL:'))

    def test_smoke_and_cancellation(self):
        step = dict(command('health', 'pass'), type='http_smoke')
        server = self.src / 'server.log'
        server.write_bytes(b'started')
        result = dict(name='health', command='serve', exit=0, log=str(server), tail='healthy')
        with patch('orchestrator.core.validation.http_smoke', return_value=result):
            run_validation({'steps': [step]}, self.src, self.logs, {})
        cancel = threading.Event()
        cancel.set()
        run_validation({'steps': [step]}, self.src, self.logs, {}, cancel=cancel)
        text = self.live.read_text(encoding='utf-8')
        self.assertIn('started\nhealthy\n===== exit=0', text)
        self.assertIn('annullato\n===== exit=-1', text)
