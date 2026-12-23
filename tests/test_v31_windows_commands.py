"""V31 (V4UX-23, V4UX-24): command lines for .cmd programs, long paths and short log names.

On Linux and macOS the command line goes through a small model of how Windows reads it: cmd.exe reads the
"/c" text, the .cmd file passes it on with %*, the final program splits it. On Windows a real .cmd runs too.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import helpers  # noqa: F401  (audit guard: no real AI tools, no real home)
from orchestrator.core import procs
from orchestrator.core.gitops import Git
from orchestrator.core.pipeline import Pipeline
from orchestrator.core.testsuite import run_suite
from orchestrator.core.util import OrchestratorError

SHIM = 'C:\\Program Files\\nodejs\\agent.cmd'
ARGUMENTS = [
    'plain', '--output-format=json', 'two words', '', 'C:\\My Files\\a b.txt', 'C:\\folder with space\\',
    'say "hi"', '"', '""', '"quoted"', 'a"b', 'back\\"slash', 'end\\\\', 'x\\\\"y z',
    'a&b', 'a & del x', 'a|b', 'a<b>c', '^caret', '(group)', 'a;b,c=d', '!bang!', "it's", '%PATH%', '100%', '%%',
    '%SECRET% "and" & more', '" & calc.exe & "', '{"type":"object","a b":[1,"%PATH%"]}', 'città è',
]


class WindowsModel:
    VARIABLES = {'path': 'EXPANDED', 'secret': 'EXPANDED', 'cd': 'C:\\work'}

    @classmethod
    def expand(cls, line):
        """%NAME% and %NAME:~,% on a "cmd /c" line; an unknown name stays as it is."""
        out, i = '', 0
        while i < len(line):
            m = re.compile(r'%([^%:]+)(:~,)?%').match(line, i)
            if m and m.group(1).lower() in cls.VARIABLES:
                out += '' if m.group(2) else cls.VARIABLES[m.group(1).lower()]
                i = m.end()
            else:
                out += line[i]
                i += 1
        return out

    @staticmethod
    def scan(line):
        """One reading by cmd.exe: operators count only outside quotes."""
        out, quoted, i = '', False, 0
        while i < len(line):
            c = line[i]
            if c == '"':
                quoted = not quoted
            elif not quoted and c in '&|<>()':
                raise AssertionError(f'cmd.exe would use {c!r} as an operator in {line!r}')
            elif not quoted and c == '^':
                i += 1
                c = line[i:i + 1]
            out += c
            i += 1
        return out

    @staticmethod
    def split(line):
        """The rules of the Microsoft C runtime, used by the final program."""
        args, i = [], 0
        while True:
            while i < len(line) and line[i] in ' \t':
                i += 1
            if i >= len(line):
                return args
            arg, quoted = '', False
            while i < len(line) and (quoted or line[i] not in ' \t'):
                slashes = 0
                while line[i:i + 1] == '\\':
                    slashes, i = slashes + 1, i + 1
                if line[i:i + 1] == '"':
                    arg += '\\' * (slashes // 2)
                    if slashes % 2:
                        arg += '"'
                    elif quoted and line[i + 1:i + 2] == '"':
                        arg, i = arg + '"', i + 1
                    else:
                        quoted = not quoted
                    i += 1
                else:
                    arg += '\\' * slashes
                    if i < len(line) and (quoted or line[i] not in ' \t'):
                        arg, i = arg + line[i], i + 1
            args.append(arg)

    @classmethod
    def run(cls, raw):
        """(program file, arguments) that the program behind the .cmd receives."""
        text = raw.split(' /c ', 1)[1]
        assert text[0] == text[-1] == '"' and ' /s ' in raw
        line = cls.scan(cls.expand(text[1:-1]))
        m = re.match(r'"([^"]*)"(?: (.*))?$', line, re.S)
        assert m, line
        again = cls.scan('"node.exe" "agent.js" ' + (m.group(2) or ''))
        return m.group(1), cls.split(again)[2:]


def windows_command(args, shim=SHIM):
    with patch.object(procs, 'os', MagicMock(wraps=os)) as fake, \
            patch.object(procs.shutil, 'which', return_value=shim):
        fake.name = 'nt'
        return procs.resolve_command(args)


class CommandLine(unittest.TestCase):
    def test_every_argument_arrives_unchanged(self):
        for arg in ARGUMENTS:
            with self.subTest(arg=arg):
                raw = windows_command(['agent', 'before', arg, 'after']).raw_line()
                self.assertEqual(WindowsModel.run(raw), (SHIM, ['before', arg, 'after']))

    def test_all_together(self):
        raw = windows_command(['agent', *ARGUMENTS]).raw_line()
        self.assertEqual(WindowsModel.run(raw), (SHIM, ARGUMENTS))

    def test_the_model_sees_the_old_defect(self):
        """The line written before V31 (list2cmdline) let cmd.exe use the text of an argument."""
        old = subprocess.list2cmdline([SHIM, 'say "hi & bye"'])
        with self.assertRaisesRegex(AssertionError, 'as an operator'):
            WindowsModel.run('cmd.exe /d /s /c "' + old + '"')

    def test_program_folders(self):
        for shim in ('C:\\npm\\agent.cmd', 'C:\\Tools & More (work)\\npm\\agent.cmd', 'D:\\100%\\agent.bat'):
            with self.subTest(shim=shim):
                raw = windows_command(['agent', '-p', 'a b'], shim).raw_line()
                self.assertEqual(WindowsModel.run(raw), (shim, ['-p', 'a b']))

    def test_more_than_one_line_is_refused_in_plain_words(self):
        for bad in ('a\nb', 'a\rb', 'a\0b'):
            with self.assertRaisesRegex(OrchestratorError, 'more than one line'):
                windows_command(['agent', bad])

    def test_too_long_is_refused_in_plain_words(self):
        with self.assertRaisesRegex(OrchestratorError, 'too long for Windows'):
            windows_command(['agent', 'x' * procs.CMD_LINE_LIMIT])

    def test_normal_programs_are_not_changed(self):
        self.assertEqual(windows_command(['agent', 'a "b"'], 'C:\\bin\\agent.exe'), ['C:\\bin\\agent.exe', 'a "b"'])

    def test_the_line_is_started_exactly_as_written(self):
        """A list given to Popen is quoted again (with backslashes, which cmd.exe does not read)."""
        command = windows_command(['agent', 'say "hi"'])
        proc = MagicMock(pid=1)
        with patch.object(procs.os, 'name', 'posix'), \
                patch.object(procs.subprocess, 'Popen', return_value=proc) as popen:
            with procs.tracked_popen(command, stdin=subprocess.DEVNULL):
                pass
        started = popen.call_args.args[0]
        self.assertEqual(started[:4], [sys.executable, '-I', '-S', '-c'])
        self.assertEqual(started[5:], [command.raw_line()])
        with patch.object(subprocess, 'call', return_value=9) as call, \
                patch.object(sys, 'argv', ['-c', *started[5:]]), self.assertRaises(SystemExit) as done:
            exec(started[4], {})
        self.assertEqual(call.call_args.args, (command.raw_line(),))
        self.assertEqual(done.exception.code, 9)

    @unittest.skipUnless(os.name == 'nt', 'native Windows')
    def test_native_cmd_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'with space & sign'
            folder.mkdir()
            (folder / 'show.py').write_text('import json,sys\nprint(json.dumps(sys.argv[1:]))\n', encoding='utf-8')
            shim = folder / 'agent.cmd'
            shim.write_bytes(f'@echo off\r\n"{sys.executable}" "%~dp0show.py" %*\r\n'.encode('ascii'))
            r = procs.run_process([str(shim), *ARGUMENTS], tmp, Path(tmp) / 'logs', 'agent', timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout), ARGUMENTS)


class LongPaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def test_every_git_command_and_every_new_clone(self):
        env = {**os.environ, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}
        git = Git(self.root / 'logs', env)
        # git itself answers: the option is on for the commands of the engine...
        git.run(self.root, 'init', '-q', '--bare', 'origin.git')
        self.assertEqual(git.run(self.root / 'origin.git', 'config', 'core.longpaths'), 'true')
        self.assertEqual(git.rc(self.root / 'origin.git', 'config', 'core.longpaths'), 0)
        # ... and written in a clone, for the agents that run their own git there.
        git.clone(self.root, str(self.root / 'origin.git'), self.root / 'repo')
        self.assertEqual(git.run(self.root / 'repo', 'config', '--local', 'core.longpaths'), 'true')

    def pipeline(self):
        p = Pipeline.__new__(Pipeline)
        p.root = self.root / 'instance'
        p.ctx = MagicMock()
        p.ctx.clock.now.return_value = 0
        return p

    def test_log_names_have_a_maximum_length(self):
        r = procs.run_process([sys.executable, '-c', ''], self.root, self.root / 'logs', 'validate-' + 'x' * 150,
                              timeout=30)
        self.assertEqual(len(r.stderr_path.name), procs.LOG_NAME_MAX)
        # The longest expected log: default folder, 32 characters for the project and for the task,
        # a session folder with the longest mode, both log names complete.
        session = self.pipeline().agent_job_dir('t' * 32, 'recover-review').name
        path = '\\'.join(['C:\\Orchestrator\\instances', 'p' * 32, 'logs\\agents', 't' * 32, session,
                          r.stderr_path.name])
        self.assertLess(len(path), 260)
        # The suite folder of a validation, with a very long test name, then a log of one test inside it.
        suite = Path(run_suite({'name': 'n' * 150, 'tests': [{'name': 'a', 'command': ['x']}]}, self.root / 'w',
                               self.root / 'v', {}, 30, only=[])['log']).parent.name
        path = '\\'.join(['C:\\Orchestrator\\instances', 'p' * 32, 'logs\\validation', 't' * 32, suite,
                          r.stderr_path.name])
        self.assertLess(len(path), 260)

    def test_session_and_suite_folders_have_short_ids(self):
        p = self.pipeline()
        session = p.agent_job_dir('T1', 'develop')
        self.assertTrue(session.is_dir())
        self.assertRegex(session.name, r'^\d{8}T\d{12}Z-[0-9a-f]{8}-develop$')
        suite = Path(run_suite({'name': 'unit', 'tests': [{'name': 'a', 'command': ['x']}]}, self.root / 'w',
                               self.root / 'v', {}, 30, only=[])['log']).parent
        self.assertRegex(suite.name, r'^\d{8}T\d{12}Z-[0-9a-f]{8}-suite-unit$')

    def test_a_taken_folder_is_never_reused(self):
        ids = iter(['a' * 32, 'a' * 32, 'b' * 32])
        p = self.pipeline()
        with patch.object(procs.uuid, 'uuid4', side_effect=lambda: MagicMock(hex=next(ids))):
            first = p.agent_job_dir('T1', 'review')
            second = p.agent_job_dir('T1', 'review')
        self.assertNotEqual(first, second)
        self.assertEqual(sorted(d.name.split('-')[1] for d in first.parent.iterdir()), ['aaaaaaaa', 'bbbbbbbb'])

    def test_a_taken_name_is_never_reused(self):
        ids = iter(['a' * 32, 'a' * 32, 'b' * 32])
        with patch.object(procs, 'stamp', return_value='same'), \
                patch.object(procs.uuid, 'uuid4', side_effect=lambda: MagicMock(hex=next(ids))):
            first = procs._open_logs(self.root, 'git')
            second = procs._open_logs(self.root, 'git')
        for f in (*first[2:], *second[2:]):
            f.close()
        self.assertEqual(len({*first[:2], *second[:2]}), 4)
        self.assertEqual(len(list(self.root.iterdir())), 4)


if __name__ == '__main__':
    unittest.main()
