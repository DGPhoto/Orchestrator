"""V16: the user command is ``ork`` (short name) or ``orchestrator`` (full name); the old short name is gone.

The launchers run for real only with ``sh`` and a stand-in ``python3`` in a private PATH (POSIX), or with
``cmd.exe`` and a stand-in engine package (native Windows only). Nothing is installed, no terminal opens.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_v03_support import ROOT, V03Case  # noqa: I001  (sets up the test environment first)
from test_v07_support import V07Case, installer
from orchestrator import __version__, cli
from orchestrator.ui import activity, commands, menu, platform_open

POSIX = os.name != 'nt'
OLD = 'or' + 'ch'                                   # the removed name, never written whole in this file
OLD_WORD = re.compile(r'(?<![\w-])' + OLD + r'(?![\w-])|\.' + OLD + r'-')   # also the old .xxx-doctor probe
EVERY_COMMAND = sorted(commands.COMMANDS)          # start, stop, ..., help, menu, new-project
SH = shutil.which('sh')


def fake(folder, name, body):
    path = folder / name
    path.write_text('#!/bin/sh\n' + body, encoding='utf-8')
    path.chmod(0o755)


class LauncherFiles(unittest.TestCase):
    def test_short_and_full_launchers_exist_and_old_ones_are_gone(self):
        names = {p.name for p in (ROOT / 'launchers').iterdir()}
        for name in ('ork', 'ork.cmd', 'orchestrator', 'orchestrator.cmd', 'Orchestrator.command'):
            self.assertIn(name, names)
        self.assertFalse({OLD, OLD + '.cmd'} & names)

    def test_full_name_is_the_same_launcher(self):
        launchers = ROOT / 'launchers'
        self.assertEqual((launchers / 'orchestrator').read_bytes(), (launchers / 'ork').read_bytes())
        self.assertEqual((launchers / 'orchestrator.cmd').read_bytes(), (launchers / 'ork.cmd').read_bytes())

    def test_launchers_call_the_ork_subcommand(self):
        launchers = ROOT / 'launchers'
        self.assertIn('exec "$python" -m orchestrator ork "$@"', (launchers / 'orchestrator').read_text('ascii'))
        raw = (launchers / 'orchestrator.cmd').read_bytes()
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))  # CRLF line endings for cmd.exe
        self.assertIn('-m orchestrator ork %*', raw.decode('ascii'))
        self.assertIn('launchers/ork" "$@"', (launchers / 'Orchestrator.command').read_text('ascii'))

    @unittest.skipUnless(POSIX, 'file mode')
    def test_posix_launchers_are_executable_in_the_repository(self):
        for name in ('ork', 'orchestrator'):
            self.assertTrue(os.access(ROOT / 'launchers' / name, os.X_OK), name)


@unittest.skipUnless(POSIX and SH, 'POSIX shell launchers')
class PosixLaunchersAreEquivalent(unittest.TestCase):
    """Both names, from launchers/ and from the engine folder, start exactly the same thing."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.engine = self.root / 'Orchestrator'
        (self.engine / 'orchestrator').mkdir(parents=True)
        (self.engine / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
        (self.engine / 'launchers').mkdir()
        for name in ('ork', 'orchestrator'):
            shutil.copy2(ROOT / 'launchers' / name, self.engine / 'launchers' / name)
        shutil.copy2(ROOT / 'launchers' / 'ork', self.engine / 'ork')          # the copy made by install.py
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        for tool in ('sh', 'dirname', 'readlink'):
            found = shutil.which(tool)
            if not found:
                self.skipTest(f'{tool} not available')
            os.symlink(found, self.bin / tool)
        self.log = self.root / 'calls.log'
        fake(self.bin, 'python3', 'case "$*" in *version_info*) exit 0 ;; esac\n'
                                  f'echo "python3 $* | $PYTHONPATH" >> "{self.log}"\n'
                                  'echo "ran: $*"\nexit 5\n')

    def run_launcher(self, path, *args):
        if self.log.exists():
            self.log.unlink()
        done = subprocess.run([SH, str(path), *args], capture_output=True, text=True, timeout=30,
                              env={'PATH': str(self.bin)}, stdin=subprocess.DEVNULL, cwd=str(self.root))
        return done.returncode, done.stdout, done.stderr, self.log.read_text(encoding='utf-8')

    def test_every_command_gives_the_same_result_with_both_names(self):
        for args in [()] + [(name,) for name in EVERY_COMMAND] + [('answer', 'Q-007', 'two words')]:
            with self.subTest(args=args):
                short = self.run_launcher(self.engine / 'launchers' / 'ork', *args)
                full = self.run_launcher(self.engine / 'launchers' / 'orchestrator', *args)
                root = self.run_launcher(self.engine / 'ork', *args)
                self.assertEqual(short, full)
                self.assertEqual(short, root)
                self.assertEqual(short[0], 5)
                self.assertEqual(short[3], ' '.join(['python3 -m orchestrator ork', *args]) + f' | {self.engine}\n')

    def test_full_name_works_through_a_symbolic_link(self):
        link_dir = self.root / 'links'
        link_dir.mkdir()
        os.symlink(self.engine / 'launchers' / 'orchestrator', link_dir / 'orchestrator')
        self.assertEqual(self.run_launcher(link_dir / 'orchestrator', 'status'),
                         self.run_launcher(self.engine / 'launchers' / 'ork', 'status'))


@unittest.skipUnless(POSIX and SH, 'POSIX shell launchers')
class PosixLaunchersWithTheRealEngine(unittest.TestCase):
    def test_both_names_print_the_same_with_the_real_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            env = {'PATH': os.pathsep.join([str(Path(sys.executable).parent), os.environ.get('PATH', '')]),
                   'HOME': str(tmp), 'XDG_CONFIG_HOME': str(tmp / 'cfg'), 'PYTHONDONTWRITEBYTECODE': '1',
                   'NO_COLOR': '1'}
            results = {}
            for name in ('ork', 'orchestrator'):
                for args in (('version',), ('help',), ('status',), ('nonsense',)):
                    done = subprocess.run(['sh', str(ROOT / 'launchers' / name), *args], cwd=tmp, env=env,
                                          capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
                    results.setdefault(args, []).append((done.returncode, done.stdout, done.stderr))
            for args, (short, full) in results.items():
                self.assertEqual(short, full, args)
            self.assertIn(f'Orchestrator {__version__}', results[('version',)][0][1])
            self.assertIn('ork new-project', results[('status',)][0][2])


@unittest.skipUnless(os.name == 'nt', 'cmd.exe exists only on Windows')
class WindowsLaunchersInTheEngineFolder(unittest.TestCase):
    """In the engine folder there is a folder "orchestrator" (the engine) and the file "orchestrator.cmd".
    Typing "orchestrator" there must run orchestrator.cmd, exactly like "ork"."""

    def test_full_name_runs_the_cmd_file_not_the_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp) / 'Orchestrator'
            (engine / 'orchestrator').mkdir(parents=True)
            (engine / 'orchestrator' / '__init__.py').write_text('', encoding='utf-8')
            (engine / 'orchestrator' / '__main__.py').write_text(
                'import sys\nprint("engine", " ".join(sys.argv[1:]))\nsys.exit(4)\n', encoding='utf-8')
            for name in ('ork', 'ork.cmd', 'orchestrator.cmd'):
                shutil.copy2(ROOT / 'launchers' / name, engine / name)
            env = {k: v for k, v in os.environ.items() if k.upper() not in ('PYTHONPATH', 'PYTHONHOME')}
            env['PATH'] = os.pathsep.join([str(Path(sys.executable).parent), env.get('PATH', '')])
            env['PYTHONDONTWRITEBYTECODE'] = '1'
            out = {}
            for name in ('ork', 'orchestrator', 'ork.cmd', 'orchestrator.cmd'):
                done = subprocess.run(['cmd.exe', '/d', '/c', f'{name} status --now'], cwd=str(engine), env=env,
                                      capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
                out[name] = (done.returncode, done.stdout.strip())
            self.assertEqual(out['ork'], (4, 'engine ork status --now'))
            for name in ('orchestrator', 'ork.cmd', 'orchestrator.cmd'):
                self.assertEqual(out[name], out['ork'], name)


class InternalSubcommand(V03Case):
    def test_ork_subcommand_reaches_the_simple_commands(self):
        with patch('orchestrator.ui.commands.main', return_value=7) as simple:
            self.assertEqual(cli.main(['ork', '--instance', 'X', 'status']), 7)
        simple.assert_called_once_with(['--instance', 'X', 'status'])

    def test_removed_name_is_not_a_subcommand(self):
        with patch('orchestrator.ui.commands.main') as simple, patch('sys.stderr'), \
                self.assertRaises(SystemExit) as stop:
            cli.main([OLD, '--instance', 'X', 'status'])
        simple.assert_not_called()
        self.assertEqual(stop.exception.code, 2)

    def test_version_3_commands_without_subcommand_still_work(self):
        with patch('sys.stdout') as out, self.assertRaises(SystemExit) as stop:
            cli.main(['--version'])
        self.assertEqual(stop.exception.code, 0)
        self.assertIn(__version__, ''.join(str(c.args[0]) for c in out.write.call_args_list))
        with patch('sys.stdout'):
            self.assertEqual(cli.main(['--instance', str(self.instance), 'services']), 0)

    def test_every_command_through_the_subcommand_matches_the_direct_call(self):
        for name in EVERY_COMMAND:
            if name in ('start', 'stop', 'log', 'menu', 'answer'):
                continue                                  # they change things or wait: covered by V03/V04
            with self.subTest(name=name):
                direct = self.ork(name)
                direct_text = self.text
                ctx = self.system()
                with patch('orchestrator.ui.commands.System', lambda: ctx):
                    self.out.seek(0)
                    self.out.truncate()
                    self.err.seek(0)
                    self.err.truncate()
                    via = cli.main(['ork', '--instance', str(self.instance), name])
                self.assertEqual((via, self.text), (direct, direct_text))


class UserText(V03Case):
    def test_help_presents_both_names_and_uses_the_short_one(self):
        self.assertEqual(self.ork('help'), 0)
        top = '\n'.join(self.text.splitlines()[:2])
        self.assertIn('ork is the short name of orchestrator', top)
        self.assertIn('ork start', self.text)
        self.assertIsNone(OLD_WORD.search(self.text))
        self.assertEqual(commands.parser().prog, 'ork')

    def test_suggestions_window_and_activity_use_ork(self):
        level, phrase = activity.describe({'event': 'storage_changes', 'data': {'question': 'Q-007'}})
        self.assertEqual(level, 'QUESTION')
        self.assertIn('See the choices with: ork questions.', phrase)
        self.assertIn('Answer with: ork answer Q-007', phrase)
        self.assertEqual(platform_open.log_command(Path('/p'), python='py')[3], 'ork')
        self.assertTrue(platform_open.manual_command(Path('/p')).startswith('ork log'))
        self.assertIn('ork', menu.__doc__)

    def test_activity_log_start_line_uses_ork(self):
        self.clock.hooks.append(lambda: self.popen_calls and self.write_state('heartbeat.json',
                                                                               {'epoch': self.clock.now()}))
        self.assertEqual(self.ork('start', '--no-log-window'), 0)
        text = (self.instance / 'logs').rglob('*')
        written = ''.join(p.read_text(encoding='utf-8', errors='replace') for p in text if p.is_file())
        self.assertIn('ork start', written)
        self.assertIsNone(OLD_WORD.search(written))


class ReleaseWithBothNames(V07Case):
    def make_release(self, folder, version):
        folder = super().make_release(folder, version)
        for name in ('orchestrator', 'orchestrator.cmd'):
            shutil.copy2(ROOT / 'launchers' / name, folder / 'launchers' / name)
        return folder


class Installer(ReleaseWithBothNames):
    platform = 'win32'

    def setUp(self):
        super().setUp()
        self.which_map.update(powershell='C:\\Windows\\powershell.exe')

    def test_root_gets_both_windows_names_and_the_engine_folder_is_kept(self):
        self.assertEqual(self.install('--yes', '--target', str(self.target)), 0, self.text)
        for name in ('ork.cmd', 'orchestrator.cmd'):
            self.assertEqual((self.target / name).read_bytes(), (ROOT / 'launchers' / name).read_bytes())
        self.assertTrue((self.target / 'orchestrator' / '__init__.py').is_file(), 'the engine folder is intact')
        self.assertTrue((self.target / 'launchers' / 'orchestrator').is_file())
        self.assertIn('orchestrator.cmd', self.manifest()['items'])
        self.assertNotIn('orchestrator', installer.ROOT_LAUNCHERS, 'would replace the engine folder')
        self.assertFalse((self.target / (OLD + '.cmd')).exists())
        self.assertIn('ork.cmd', [a for argv in self.ex.calls for a in argv if 'Orchestrator.lnk' in a][0])
        self.assertIsNone(OLD_WORD.search(self.text))
        [doctor] = [argv for argv, _ in self.ex.runs if 'doctor' in argv]
        self.assertEqual(doctor[-2:], ['ork', 'doctor'])

    def test_full_posix_launcher_is_executable_after_install(self):
        self.assertEqual(self.install('--yes', '--no-path', '--no-shortcuts', '--target', str(self.target),
                                      platform='linux'), 0, self.text)
        if POSIX:
            self.assertTrue(os.access(self.target / 'launchers' / 'orchestrator', os.X_OK))
        self.assertTrue((self.target / 'orchestrator').is_dir())


class PosixPathHasBothNames(ReleaseWithBothNames):
    """Linux and macOS: the PATH block of the shell profile makes both "ork" and "orchestrator" typeable."""
    platform = 'linux'

    def resolve(self, profile_text):
        if os.name == 'nt':
            self.skipTest('POSIX shell profile')
        script = profile_text + '\ncommand -v ork; command -v orchestrator'
        done = subprocess.run(['sh', '-c', script], capture_output=True, text=True,
                              env={'PATH': '/usr/bin:/bin'}, timeout=30)
        return done.stdout.splitlines()

    def test_block_puts_engine_and_launchers_in_path(self):
        block = installer.profile_block(self.target)
        self.assertIn(str(self.target / 'launchers'), block)
        self.assertEqual(block.count(installer.PROFILE_BEGIN), 1)

    def test_installed_profile_finds_both_names(self):
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        found = self.resolve((self.home / '.profile').read_text(encoding='utf-8'))
        self.assertEqual(found, [str(self.target / 'ork'), str(self.target / 'launchers' / 'orchestrator')])

    def test_update_rewrites_a_block_written_before_this_change(self):
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        profile = self.home / '.profile'
        folder = str(self.target)
        old_block = ('{}\ncase ":$PATH:" in *":{}:"*) ;; *) PATH="{}:$PATH"; export PATH ;; esac\n{}\n'
                     .format(installer.PROFILE_BEGIN, folder, folder, installer.PROFILE_END))
        profile.write_text('# mine\n' + old_block, encoding='utf-8')
        self.assertEqual(self.install('--yes', '--no-shortcuts', '--target', str(self.target)), 0, self.text)
        text = profile.read_text(encoding='utf-8')
        self.assertTrue(text.startswith('# mine\n'))
        self.assertEqual(text.count(installer.PROFILE_BEGIN), 1)
        found = self.resolve(text)
        self.assertEqual(found, [str(self.target / 'ork'), str(self.target / 'launchers' / 'orchestrator')])


def v4_files():
    """User text, launchers, installer, code and documents of version 4 (not docs/reviews/)."""
    yield from sorted((ROOT / 'launchers').iterdir())
    yield from sorted((ROOT / 'orchestrator').rglob('*.py'))
    for name in ('install.py', 'install.cmd', 'install.command'):
        yield ROOT / name
    yield from sorted((ROOT / 'docs').glob('V4-*.md'))
    for path in sorted((ROOT / 'tests').glob('test_v[0-9]*.py')):
        if path.name != Path(__file__).name:
            yield path


class NoOldName(unittest.TestCase):
    def test_pattern_finds_the_old_name_as_a_command(self):
        for text in (f'Answer with: {OLD} answer Q-007', f'`{OLD}`', f'launchers/{OLD}', f'{OLD}.cmd',
                     f"['-m', 'orchestrator', '{OLD}']", f'.{OLD}-doctor'):
            self.assertIsNotNone(OLD_WORD.search(text), text)
        for text in ('orchestrator', 'ORCH_INSTANCE', f'{OLD}_command', f'test_{OLD}_start', 'ork'):
            self.assertIsNone(OLD_WORD.search(text), text)

    def test_no_v4_file_uses_the_old_name(self):
        found = []
        for path in v4_files():
            if path.is_dir() or '__pycache__' in path.parts:
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            for number, line in enumerate(text.splitlines(), 1):
                if OLD_WORD.search(line):
                    found.append(f'{path.relative_to(ROOT).as_posix()}:{number}: {line.strip()}')
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
