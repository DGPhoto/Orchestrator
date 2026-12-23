"""V28 (AUDIT-UX): commands, menu and activity log for a person who starts from zero.

Every class names the finding it reproduces. Processes, windows, browser and clock are fake; the only real
process is Python itself, in the test of the output cut by another program.
"""
import argparse
import ast
import errno
import io
import json
import os
import re
import subprocess
import sys
import unittest
import webbrowser
from datetime import timezone
from pathlib import Path
from unittest.mock import patch

from test_v03_support import ROOT, FakeProc, V03Case  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys
from orchestrator.core.plan import validate_plan
from orchestrator.core.util import ProcessLock
from orchestrator.ui import commands, home, menu, platform_open, term
from orchestrator.ui.activity import describe

EMPTY_PLAN = {'schema_version': 1, 'tasks': []}
NO_TASKS = 'Your project has no tasks yet. Add one with: ork task add (or menu: New task)'
ANSWERS = ('Monthly report', 'Print the report', 'It opens', '', '', '')     # title ... priority
ITALIAN = re.compile(r'(?i)\b(non|avvio|rifiutato|piano|lista|vuota|manca|mancante|deve|valido|riconciliare|motivo|'
                     r'sconosciuto|inesistente|processi|attendere|solo|occupato|incoerente|obbligatorio)\b')


class Case(V03Case):
    def plan(self, data, instance=None):
        ((instance or self.instance) / 'plan.json').write_text(json.dumps(data), encoding='utf-8')

    def saved_tasks(self):
        return json.loads((self.instance / 'plan.json').read_text(encoding='utf-8'))['tasks']

    def assertPlain(self, text=None):
        text = self.text if text is None else text
        self.assertNotIn('Traceback', text)
        self.assertIsNone(ITALIAN.search(text), text)

    def other_project(self, name='first', running=True):
        folder = self.root / 'engine' / 'instances' / name
        (folder / 'state').mkdir(parents=True)
        (folder / 'project.json').write_text((self.instance / 'project.json').read_text(encoding='utf-8'),
                                             encoding='utf-8')
        (folder / 'state' / 'service.json').write_text(json.dumps({'project_name': f'The {name}'}), encoding='utf-8')
        lock = ProcessLock(folder / 'instance.lock')
        if running:
            self.assertTrue(lock.try_acquire())
            self.addCleanup(lock.release)
        return folder, lock


class EmptyPlan(Case):
    """V4UX-06: the first start of a new project."""

    def test_start_says_what_is_missing_and_starts_nothing(self):
        self.plan(EMPTY_PLAN)
        self.assertEqual(self.ork('start'), 0)
        self.assertIn(NO_TASKS, self.text)
        self.assertEqual((self.popen_calls, self.window_calls), ([], []))
        self.assertPlain()
        self.assertEqual(self.ork('start', '--approve-plan'), 0)
        self.assertEqual(self.popen_calls, [])

    def test_the_menu_says_the_same(self):
        self.plan(EMPTY_PLAN)
        self.assertEqual(self.ork('menu', stdin=Keys('1', '0')), 0)
        self.assertIn(NO_TASKS, self.text)
        self.assertEqual(self.popen_calls, [])

    def test_doctor_and_status_name_the_missing_step(self):
        self.which_map = {n: f'/bin/{n}' for n in ('git', 'claude', 'codex')}
        self.plan(EMPTY_PLAN)
        self.assertEqual(self.ork('doctor'), 0)
        lines = self.out.getvalue().splitlines()
        at = lines.index('WARN   Your project has no tasks yet.')
        self.assertIn('Fix: Add one with: ork task add', lines[at + 1])
        self.assertNotIn('Everything needed is in place', self.text)
        self.assertEqual(self.ork('status'), 0)
        self.assertIn('ork task add', self.text)

    def test_doctor_finds_a_plan_that_cannot_be_read(self):
        (self.instance / 'plan.json').write_text('{', encoding='utf-8')
        self.assertEqual(self.ork('doctor'), 1)
        self.assertIn('plan.json', self.text)

    def test_an_installed_plan_starts_as_before(self):
        self.plan(EMPTY_PLAN)       # plan.json on disk does not count after the first start
        self.write_state('service.json', {'plan': {'rev': 1, 'sha': 'x'}})
        self.assertEqual(self.ork('start', '--no-log-window'), 0)
        self.assertEqual(len(self.popen_calls), 1)
        self.assertNotIn('no tasks yet', self.text)

    def test_the_command_that_is_suggested_works(self):
        self.plan(EMPTY_PLAN)
        self.assertEqual(self.ork('task', 'add', stdin=Keys(*ANSWERS, 'y')), 0, self.text)
        self.assertEqual([t['title'] for t in self.saved_tasks()], ['Monthly report'])
        self.assertEqual(self.ork('status'), 0)
        self.assertIn('Tasks: 1 ready for the first start', self.text)
        self.assertEqual(self.ork('start', '--no-log-window'), 0)
        self.assertEqual(len(self.popen_calls), 1)
        self.assertEqual(self.ork('task', 'add', stdin=Keys('Only a title')), 1)
        self.assertIn('Nothing was saved', self.text)
        self.assertIn('ork task add', commands.HELP)


class EngineMessages(Case):
    """V4UX-06: no message of the engine reaches the person in its own words."""

    def refusals(self):
        """The messages the engine can give, read from its source: {...} becomes a neutral word."""
        def text_of(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            if isinstance(node, ast.JoinedStr):
                return ''.join(str(v.value) if isinstance(v, ast.Constant) else 'T1' for v in node.values)
            if isinstance(node, ast.BinOp):
                return (text_of(node.left) or '') + (text_of(node.right) or '')
            return None
        tree = ast.parse((ROOT / 'orchestrator' / 'core' / 'service.py').read_text(encoding='utf-8'))
        starts, requests = [], []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'StartupRefused':
                starts.append(text_of(node.args[0]))
            elif isinstance(node, ast.Call) and getattr(node.func, 'id', '') == 'OrchestratorError':
                requests.append(text_of(node.args[0]))
            elif isinstance(node, ast.Dict):
                requests += [text_of(v) for k, v in zip(node.keys, node.values)
                             if isinstance(k, ast.Constant) and k.value == 'error']
        plan = ast.parse((ROOT / 'orchestrator' / 'core' / 'plan.py').read_text(encoding='utf-8'))
        requests += [text_of(n.args[0]) for n in ast.walk(plan) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute) and n.func.attr == 'append'
                     and getattr(n.func.value, 'id', '') == 'errors']
        return [x for x in starts if x], [x for x in requests if x]

    def test_every_refusal_is_in_english(self):
        starts, requests = self.refusals()
        self.assertGreater(len(starts), 8)
        self.assertGreater(len(requests), 40)
        for text in starts:
            with self.subTest(start=text):
                self.assertPlain(commands.start_refusal([f'x ERROR ORCHESTRATOR Avvio rifiutato: {text}']) or '')
        for text in requests:
            with self.subTest(request=text):
                self.assertPlain(commands.refusal(text))

    def test_a_refused_start_shows_no_internal_text(self):
        self.proc = FakeProc(code=2)
        log = self.instance / 'logs' / 'engine-console.log'
        log.parent.mkdir()
        log.write_text('x ERROR ORCHESTRATOR Avvio rifiutato: stato mancante, serve riconciliare\n', encoding='utf-8')
        self.assertEqual(self.ork('start'), 1)
        self.assertIn('could not start', self.text)
        self.assertPlain()

    def test_a_missing_plan_says_what_to_do(self):
        self.proc = FakeProc(code=1)
        self.assertEqual(self.ork('start'), 1)
        self.assertIn('ork task add', self.text)

    def test_plan_problems_in_new_task_are_in_english(self):
        broken = {'schema_version': 1, 'tasks': [{'id': 'OLD', 'title': 'Old'}]}
        self.plan(broken)
        self.assertEqual(self.ork('menu', stdin=Keys('6', *ANSWERS, '0')), 0)
        self.assertTrue(validate_plan(broken)[0])
        self.assertIn('OLD', self.text)
        self.assertIn('The task was not saved.', self.text)
        self.assertPlain()


class OtherProjects(Case):
    """V4UX-09: a project that works unseen."""

    def test_stop_and_status_name_the_other_project(self):
        folder, _ = self.other_project()
        for command in ('stop', 'status'):
            self.assertEqual(self.ork(command), 0)
            self.assertIn('Still running: "The first"', self.text)
            self.assertIn(f'ork stop --instance "{folder}"', self.text)
        self.assertNotIn('Orchestrator is not running.', self.text)

    def test_the_default_project_kept_elsewhere_is_found(self):
        folder, _ = self.other_project()
        moved = self.root / 'elsewhere'
        moved.mkdir()
        (moved / 'project.json').write_text((folder / 'project.json').read_text(encoding='utf-8'), encoding='utf-8')
        lock = ProcessLock(moved / 'supervisor.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        ctx = self.system()
        home.set_default_instance(ctx.settings, moved)
        self.assertEqual(commands.others_running(self.instance, ctx), [moved, folder])
        self.assertEqual(commands.others_running(moved, ctx), [folder])

    def test_stopped_projects_are_not_named_nor_touched(self):
        folder, _ = self.other_project(running=False)
        before = sorted(p.name for p in folder.iterdir())
        self.assertEqual(self.ork('stop'), 0)
        self.assertIn('Orchestrator is not running.', self.text)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), before)

    def test_status_stays_short(self):
        self.other_project()
        self.write_state('services.json', {f'ai{i}': {'status': 'WAITING_QUOTA'} for i in range(5)})
        self.assertEqual(self.ork('status'), 0)
        self.assertLessEqual(len(self.out.getvalue().splitlines()), commands.STATUS_LINES)
        self.assertIn('Still running', self.text)

    def test_the_menu_can_stop_it(self):
        folder, lock = self.other_project()
        self.assertEqual(self.ork('menu', stdin=Keys('2', 'n', '0')), 0)
        self.assertFalse((folder / 'control').exists())
        self.clock.hooks.append(lock.release)
        self.assertEqual(self.ork('menu', stdin=Keys('2', 'y', '0')), 0)
        self.assertEqual(len(list((folder / 'control' / 'inbox').glob('*.json'))), 1)
        self.assertFalse((self.instance / 'control').exists())


class Menu(Case):
    def test_enter_saves_the_new_task(self):
        """V4UX-10: Enter at the last question keeps what was typed; only a clear no throws it away."""
        self.plan(EMPTY_PLAN)
        self.assertEqual(self.ork('menu', stdin=Keys('6', *ANSWERS, '', '0')), 0)
        self.assertIn('Save this task?', self.text)
        self.assertIn('[Y/n]', self.text)
        self.assertEqual(len(self.saved_tasks()), 1)
        self.assertEqual(self.ork('menu', stdin=Keys('6', *ANSWERS, 'maybe', 'n', '0')), 0)
        self.assertIn('Type y for yes or n for no.', self.text)
        self.assertIn('Nothing was changed.', self.text)
        self.assertEqual(len(self.saved_tasks()), 1)

    def test_other_confirmations_still_need_a_yes(self):
        lock = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(lock.try_acquire())
        self.addCleanup(lock.release)
        self.assertEqual(self.ork('menu', stdin=Keys('2', '', '0')), 0)
        self.assertFalse((self.instance / 'control').exists())

    def test_settings_name_the_two_folders(self):
        """V4UX-11."""
        project = json.loads((self.instance / 'project.json').read_text(encoding='utf-8'))
        program = self.root / 'My app'
        project['storage'] = {'mode': 'local', 'project_dir': str(program)}
        del project['repositories']['app']['url']       # filled in by the storage mode
        (self.instance / 'project.json').write_text(json.dumps(project), encoding='utf-8')
        self.assertEqual(self.ork('menu', stdin=Keys('7', '', '0')), 0)
        self.assertIn(f"Orchestrator's files for this project: {self.instance}", self.text)
        self.assertIn(f'Project folder (your program): {program}', self.text)
        self.assertIn('Where the project is kept: this computer', self.text)
        self.ork('doctor')
        for line in self.out.getvalue().splitlines():
            self.assertFalse('Project folder' in line and str(self.instance) in line, line)

    def test_enter_alone_shows_the_menu_without_an_error(self):
        """V4UX-13."""
        with patch('orchestrator.ui.term.supports_color', return_value=True):
            self.assertEqual(self.ork('menu', stdin=Keys('3', '', '', '0')), 0)
        self.assertNotIn('\033[31m', self.text)
        self.assertEqual(self.text.count('Choose a number and press Enter:'), 4)

    def test_without_a_project_the_menu_names_its_own_choice(self):
        """V4UX-13."""
        self.assertEqual(self.orch_default('menu', stdin=Keys('3', '0')), 0)
        self.assertIn('In this menu: choose 8.', self.text)


class LastError(Case):
    """V4UX-12."""
    START = '2026-03-01 10:00:00 +00:00  INFO      Orchestrator started.'
    ERROR = '2026-03-01 10:00:01 +00:00  ERROR     This step failed.'

    def last(self, *lines):
        (self.instance / 'logs' / 'activity.log').unlink(missing_ok=True)
        self.write_activity(*lines)
        self.assertEqual(self.ork('status'), 0)
        return next(x for x in self.out.getvalue().splitlines() if x.startswith('Last error'))

    def test_only_errors_after_the_last_start(self):
        self.assertEqual(self.last(self.START, self.ERROR, self.START), 'Last error: none')
        self.assertEqual(self.last(self.START, self.ERROR), 'Last error: ' + self.ERROR)
        self.assertEqual(self.last(self.ERROR), 'Last error: ' + self.ERROR)
        # A title that only looks like a start does not hide the error.
        fake = '2026-03-01 10:00:02 +00:00  INFO      Task T1 "Orchestrator started." - Work started.'
        self.assertEqual(self.last(self.START, self.ERROR, fake), 'Last error: ' + self.ERROR)

    def test_the_engine_line_is_the_one_that_is_searched(self):
        self.assertEqual(describe({'event': 'start'}), ('INFO', self.START.split('INFO')[1].strip()))


class ActivityPhrases(unittest.TestCase):
    """V4UX-14."""

    def test_an_empty_folder_is_not_called_a_first_version(self):
        def imported(n):
            return describe({'event': 'storage_imported', 'message': f'{n} files of /x imported as 0123'})[1]
        self.assertIn('empty', imported(0))
        self.assertIn('(3) were saved as the first version', imported(3))

    def test_requests_are_told_in_plain_words(self):
        def told(cmd, level='INFO'):
            return describe({'event': 'operator_command', 'level': level, 'data': {'cmd': cmd}})
        self.assertEqual(told('pause'), ('INFO', 'Work was paused, as you asked.'))
        self.assertEqual(told('stop')[1], 'Your request to stop was received.')
        level, phrase = told('answer', 'WARN')
        self.assertEqual(level, 'WARN')
        self.assertIn('refused', phrase)
        for cmd in ('pause', 'something-new', None):
            self.assertNotIn('operator command', told(cmd)[1])

    def test_a_stop_is_not_told_twice(self):
        first = describe({'event': 'status', 'data': {'status': 'STOPPED'}})[1]
        second = describe({'event': 'stopped'})[1]
        self.assertEqual(second, 'Orchestrator stopped.')
        self.assertNotIn('stopped', first)

    def test_a_failed_step_says_why(self):
        def failed(kind):
            return describe({'event': 'agent_error', 'task': 'T1', 'message':
                             f'T1: Sviluppo non riuscito ({kind}); nuovo tentativo al prossimo giro. Log /x'})[1]
        self.assertIn('it is not signed in', failed('auth'))
        self.assertIn('it took too long', failed('timeout'))
        self.assertIn('could not finish this step. It will try again', failed('unknown_kind'))

    def test_the_kinds_are_the_ones_of_the_engine(self):
        from orchestrator.adapters import base
        from orchestrator.ui.activity import AGENT_FAILURES
        kinds = {base.TIMEOUT, base.CANCELLED, base.QUOTA, base.RATE_LIMIT, base.TRANSIENT, base.AUTH, base.CREDIT,
                 base.INVALID_OUTPUT, base.ERROR}
        self.assertEqual(kinds, set(AGENT_FAILURES))


class Broken(io.StringIO):
    """Output read by a program that ends after a few lines."""

    def __init__(self, lines, error=BrokenPipeError):
        super().__init__()
        self.left, self.error = lines, error

    def write(self, text):
        if self.left <= 0:
            raise self.error
        self.left -= 1
        return super().write(text)


class OutputCut(Case):
    """V4UX-15: ork status | head -2."""

    def test_status_ends_quietly(self):
        self.assertEqual(self.ork('status', stdout=Broken(2)), 0)
        self.assertEqual(self.err.getvalue(), '')

    def test_windows_reports_it_as_an_invalid_argument(self):
        self.assertEqual(self.ork('status', platform='win32', stdout=Broken(2, OSError(errno.EINVAL, 'x'))), 0)
        with self.assertRaises(OSError):
            self.ork('status', stdout=Broken(2, OSError(errno.EINVAL, 'x')))

    def test_what_was_asked_is_still_done(self):
        self.assertEqual(self.ork('pause', stdout=Broken(0)), 0)
        self.assertEqual(len(list((self.instance / 'control' / 'inbox').glob('*.json'))), 1)

    def test_following_the_log_and_the_menu_end(self):
        self.write_activity(*['2026-03-01 10:00:00 +00:00  INFO      Work started.'] * 5)
        self.assertEqual(self.ork('log', stdout=Broken(2)), 0)
        self.assertEqual(self.ork('menu', stdin=Keys('3', '3', '3', '0'), stdout=Broken(5)), 0)

    def test_the_real_program(self):
        read, write = os.pipe()
        os.close(read)      # the reader has already ended
        env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONDONTWRITEBYTECODE': '1'}
        try:
            result = subprocess.run([sys.executable, '-m', 'orchestrator', 'ork', 'help'], stdout=write,
                                    stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, cwd=str(ROOT), env=env,
                                    text=True, timeout=60)
        finally:
            os.close(write)
        self.assertEqual((result.returncode, result.stderr), (0, ''))


class Colour(unittest.TestCase):
    """V4UX-16."""

    def test_questions_are_readable_on_dark_and_light_windows(self):
        self.assertNotEqual(term.COLORS['QUESTION'], 34)
        self.assertIn(term.COLORS['QUESTION'], (36, 94, 96))
        used = [c for c in term.COLORS.values() if c]
        self.assertEqual(len(used), len(set(used)))


class Browser(Case):
    """V4UX-21: the browser never takes over the terminal."""

    def opened(self, browser, platform='linux', **env):
        tried = []      # webbrowser.open tries every browser, also the ones that fill the terminal
        with patch.object(webbrowser, 'get', return_value=browser), \
                patch.object(webbrowser, 'open', side_effect=lambda *a, **kw: tried.append(a) or True):
            result = self.system(platform=platform, env={**self.env, **env}).open_url('https://example.invalid')
        self.assertEqual(tried, [])
        return result

    class Fake:
        def __init__(self):
            self.urls = []

        def open(self, url):
            self.urls.append(url)
            return True

    def test_without_a_desktop_nothing_is_tried(self):
        browser = self.Fake()
        self.assertFalse(self.opened(browser))
        self.assertEqual(browser.urls, [])

    def test_with_a_desktop_it_opens(self):
        for platform, env in (('linux', {'DISPLAY': ':0'}), ('linux', {'WAYLAND_DISPLAY': 'w'}), ('win32', {}),
                              ('darwin', {})):
            browser = self.Fake()
            self.assertTrue(self.opened(browser, platform, **env))
            self.assertEqual(browser.urls, ['https://example.invalid'])

    def test_a_text_browser_is_not_started(self):
        text = webbrowser.GenericBrowser('w3m')
        started = []
        with patch.object(webbrowser.GenericBrowser, 'open', side_effect=lambda *a, **kw: started.append(a) or True):
            self.assertFalse(self.opened(text, DISPLAY=':0'))
        self.assertEqual(started, [])


class LogWindow(unittest.TestCase):
    """V4UX-22: a window that fails is not announced as open."""

    def open(self, platform, codes, names=(), slept=None):
        calls, codes = [], list(codes)

        def popen(argv, **kw):
            calls.append(argv[0])
            return FakeProc(code=codes.pop(0))
        result = platform_open.open_log_window(
            Path('/data/demo'), platform=platform, which=lambda n: f'/bin/{n}' if n in names else None, popen=popen,
            env={'DISPLAY': ':0'}, python='python3', engine=Path('/engine'),
            sleep=(slept.append if slept is not None else lambda s: None))
        return result, calls

    def test_a_terminal_that_fails_gives_the_command(self):
        (ok, message), _ = self.open('linux', [1], ['x-terminal-emulator'])
        self.assertFalse(ok)
        self.assertNotIn('opened in a new window', message)
        self.assertIn('ork log --instance', message)

    def test_the_next_terminal_is_tried(self):
        (ok, _), calls = self.open('linux', [1, None], ['x-terminal-emulator', 'xterm'])
        self.assertTrue(ok)
        self.assertEqual(calls, ['/bin/x-terminal-emulator', '/bin/xterm'])

    def test_a_terminal_that_hands_over_is_open(self):
        self.assertTrue(self.open('linux', [0], ['gnome-terminal'])[0][0])

    def test_permission_denied_on_a_mac(self):
        (ok, message), _ = self.open('darwin', [1], ['osascript'])
        self.assertFalse(ok)
        self.assertIn('Automation', message)

    def test_the_wait_is_short(self):
        for platform, most in (('linux', 1), ('win32', 1), ('darwin', 3)):
            slept = []
            self.assertTrue(self.open(platform, [None], ['xterm', 'osascript'], slept)[0][0])
            self.assertLessEqual(sum(slept), most + 0.001)

    def test_start_waits_with_the_clock_of_the_system(self):
        seen = {}

        def window(instance, **kw):
            seen.update(kw)
            return True, 'ok'
        case = Case('setUp')
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.assertEqual(case.ork('start', open_window=window), 0)
        self.assertEqual(seen['sleep'], case.clock.sleep)


class Neutral(unittest.TestCase):
    def test_no_reference_to_one_profession(self):
        words = re.compile(r'(?i)clinic|medic|patient|pazient|gdpr|health data')
        for path in sorted((ROOT / 'orchestrator' / 'ui').glob('*.py')):
            self.assertIsNone(words.search(path.read_text(encoding='utf-8')), path.name)

    def test_menu_is_reachable_with_a_namespace(self):
        # The wizard and ork task add build the menu directly.
        self.assertTrue(callable(menu.Menu(argparse.Namespace(instance=None), None).do_new_task))


if __name__ == '__main__':
    unittest.main()
