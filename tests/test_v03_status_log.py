import io
import json
import os
import unittest
from unittest.mock import patch

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from orchestrator.core.util import ProcessLock


def colors_allowed():
    env = {k: v for k, v in os.environ.items() if k != 'NO_COLOR'}
    return patch.dict(os.environ, env, clear=True)


class TTY(io.StringIO):
    def isatty(self):
        return True


LINES = ['2026-12-21 08:00:00 +00:00  INFO      Orchestrator started.',
         '2026-12-21 08:24:00 +00:00  WARN      Task T03 — Checks failed.',
         '2026-12-21 09:00:00 +00:00  ERROR     Task T03 — This step failed.',
         '2026-12-21 09:05:00 +00:00  QUESTION  Task T03 — Work is on hold. Answer with: orch answer Q-007',
         '2026-12-21 15:04:05 +00:00  OK        Task T03 finished and merged.']


class Status(V03Case):
    def setup_state(self):
        self.write_state('service.json', {'project_name': 'Demo', 'plan': {'rev': 1}})
        self.write_state('plan/current.json', {'tasks': [{'id': t} for t in ('T1', 'T2', 'T3', 'T4', 'T5')]
                                                + [{'id': 'T6', 'status': 'suspended'}]})
        for tid, st in (('T1', 'DONE'), ('T2', 'DONE'), ('T3', 'REVIEWING'), ('T4', 'BLOCKED_HUMAN')):
            self.write_state(f'tasks/{tid}.json', {'status': st})
        q = self.instance / 'questions' / 'questions.json'
        q.parent.mkdir()
        q.write_text(json.dumps({'items': [{'id': 'Q-007', 'status': 'open'}, {'id': 'Q-001', 'status': 'answered'}]}),
                     encoding='utf-8')
        self.write_state('services.json', {'claude': {'status': 'WAITING_QUOTA', 'next_attempt': 1_800_003_600},
                                           'codex': {'status': 'AVAILABLE'}})
        self.write_activity(*LINES)

    def test_full_status_in_few_lines(self):
        self.setup_state()
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.orch('status'), 0)
        lines = self.out.getvalue().splitlines()
        self.assertLessEqual(len(lines), 8)
        self.assertEqual(lines[0], 'Orchestrator: running')
        self.assertIn('Project: Demo', lines[1])
        self.assertIn('Tasks: 2 done, 1 in progress, 1 blocked, 1 waiting', self.text)
        self.assertIn('Questions: 1 waiting for your answer. See them with: orch questions', self.text)
        self.assertIn('AI claude: subscription limit reached. Next attempt at 2027-01-15 09:00:00 +00:00.', self.text)
        self.assertNotIn('codex', self.text)
        self.assertIn('Last error: 2026-12-21 09:00:00 +00:00  ERROR     Task T03 — This step failed.', self.text)

    def test_stopped_and_empty_instance(self):
        self.assertEqual(self.orch('status'), 0)
        self.assertEqual(self.out.getvalue().splitlines(), [
            'Orchestrator: stopped (start it with: orch start)',
            f'Project: instance ({self.instance})',
            'Tasks: none yet', 'Questions: none', 'AI limits: none reached', 'Last error: none'])

    def test_paused_safe_mode_and_colors(self):
        self.setup_state()
        self.write_state('service.json', {'paused': True, 'safe_mode': {'reason': 'x'}})
        lock = ProcessLock(self.instance / 'supervisor.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.out = TTY()
        with colors_allowed():
            self.assertEqual(self.orch('status', stdout=self.out), 0)
        text = self.out.getvalue()
        self.assertIn('\033[33mOrchestrator: running, work is paused', text)
        self.assertIn('\033[31mWork is paused for safety', text)
        self.assertIn('\033[34mQuestions: 1', text)
        self.assertIn('\033[31mLast error', text)

    def test_corrupt_state_does_not_break_status(self):
        for name in ('service.json', 'services.json', 'plan/current.json', 'heartbeat.json'):
            path = self.instance / 'state' / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{broken', encoding='utf-8')
        self.assertEqual(self.orch('status'), 0)
        self.assertIn('Orchestrator: stopped', self.text)


class Log(V03Case):
    def replace_file(self, path, text):
        new = path.with_name('activity.new')
        new.write_text(text, encoding='utf-8')
        os.replace(new, path)

    def append_raw(self, text):
        with open(self.instance / 'logs' / 'activity.log', 'a', encoding='utf-8') as f:
            f.write(text)

    def test_last_lines_without_follow(self):
        self.write_activity(*LINES)
        self.assertEqual(self.orch('log', '--lines', '2', '--no-follow'), 0)
        self.assertEqual(self.out.getvalue().splitlines(), LINES[-2:])

    def test_follow_prints_new_lines_and_ctrl_c_exits_cleanly(self):
        self.write_activity(*LINES[:2])
        steps = iter([lambda: self.write_activity(LINES[2]),
                      lambda: None,
                      lambda: self.append_raw(LINES[3][:30]),  # partial line: wait for the end
                      lambda: self.append_raw(LINES[3][30:] + '\n'),
                      ])

        def hook():
            step = next(steps, None)
            if step is None:
                raise KeyboardInterrupt
            step()
        self.clock.hooks.append(hook)
        self.assertEqual(self.orch('log', '--lines', '1'), 0)
        out = self.out.getvalue().splitlines()
        self.assertEqual(out[0], LINES[1])
        self.assertIn('Press Ctrl+C to close', out[1])
        self.assertEqual(out[2:4], [LINES[2], LINES[3]])
        self.assertNotIn('Traceback', self.text)
        self.assertNotIn('KeyboardInterrupt', self.text)

    def test_follow_waits_for_missing_file_and_handles_rotation(self):
        path = self.instance / 'logs' / 'activity.log'
        steps = iter([lambda: self.write_activity(LINES[0]),
                      lambda: self.replace_file(path, LINES[4] + '\n' + LINES[1] + '\n')])

        def hook():
            step = next(steps, None)
            if step is None:
                raise KeyboardInterrupt
            step()
        self.clock.hooks.append(hook)
        self.assertEqual(self.orch('log'), 0)
        out = self.out.getvalue().splitlines()
        self.assertEqual(out[0], 'No activity yet.')
        self.assertEqual(out[2:], [LINES[0], LINES[4], LINES[1], ''])

    def test_colors_by_level_only_on_terminal(self):
        self.write_activity(*LINES)
        tty = TTY()
        with colors_allowed():
            self.assertEqual(self.orch('log', '--no-follow', stdout=tty), 0)
        text = tty.getvalue()
        self.assertIn('\033[32m' + LINES[4], text)
        self.assertIn('\033[31m' + LINES[2], text)
        self.assertIn('\033[33m' + LINES[1], text)
        self.assertIn('\033[34m' + LINES[3], text)
        self.assertTrue(text.startswith(LINES[0] + '\n'))
        tty = TTY()
        with colors_allowed():
            self.orch('log', '--no-follow', stdout=tty, env={**self.env, 'NO_COLOR': ''})
        self.assertNotIn('\033[', tty.getvalue())


if __name__ == '__main__':
    unittest.main()
