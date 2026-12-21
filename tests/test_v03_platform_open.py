import shlex
import subprocess
import unittest
from pathlib import Path

from test_v03_support import V03Case  # noqa: I001  (sets up the test environment first)
from orchestrator.ui import platform_open


class Recorder:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        if self.error:
            raise self.error
        return object()


ENGINE = Path('/opt/Orchestrator "main"')
INSTANCE = Path('/data/My Project')


def which_from(*names):
    return lambda name: f'/usr/bin/{name}' if name in names else None


class PlatformOpen(unittest.TestCase):
    def open(self, platform, which=which_from(), env=None, error=None):
        popen = Recorder(error)
        result = platform_open.open_log_window(INSTANCE, platform=platform, which=which, popen=popen,
                                               env=env or {}, python='python3', engine=ENGINE)
        return result, popen.calls

    def test_log_command_follows_this_project(self):
        self.assertEqual(platform_open.log_command(INSTANCE, 'py'),
                         ['py', '-m', 'orchestrator', 'orch', '--instance', str(INSTANCE), 'log'])

    def test_windows_new_console_shows_output(self):
        (ok, message), [(argv, kw)] = self.open('win32')
        self.assertTrue(ok)
        self.assertEqual(argv, platform_open.log_command(INSTANCE, 'python3'))
        self.assertEqual(kw['creationflags'], platform_open.CREATE_NEW_CONSOLE)
        self.assertEqual(kw['cwd'], str(ENGINE))
        # Redirecting the output would leave the new console empty.
        self.assertFalse({'stdin', 'stdout', 'stderr'} & set(kw))
        self.assertIn('new window', message)

    def test_macos_terminal_through_osascript(self):
        (ok, _), [(argv, kw)] = self.open('darwin', which_from('osascript'))
        self.assertTrue(ok)
        self.assertEqual(argv[0], 'osascript')
        self.assertIn('tell application "Terminal" to do script "', argv[2])
        self.assertEqual(argv[4], 'tell application "Terminal" to activate')
        # The AppleScript string decodes to a shell line that runs the log in the engine folder.
        literal = argv[2].split('do script ', 1)[1]
        script = literal[1:-1].replace('\\"', '"').replace('\\\\', '\\')
        self.assertEqual(shlex.split(script), ['cd', str(ENGINE), '&&', 'exec',
                                               *platform_open.log_command(INSTANCE, 'python3')])
        self.assertTrue(kw['start_new_session'])
        self.assertEqual(kw['stdout'], subprocess.DEVNULL)

    def test_linux_first_available_terminal(self):
        expected = [('x-terminal-emulator', ['-e']), ('gnome-terminal', ['--']), ('konsole', ['-e']),
                    ('xfce4-terminal', ['-x']), ('xterm', ['-e'])]
        names = [name for name, _ in expected]
        for index, (name, option) in enumerate(expected):
            (ok, _), [(argv, kw)] = self.open('linux', which_from(*names[index:]), env={'DISPLAY': ':0'})
            self.assertTrue(ok)
            self.assertEqual(argv, [f'/usr/bin/{name}', *option, *platform_open.log_command(INSTANCE, 'python3')])
            self.assertEqual(kw['cwd'], str(ENGINE))
            self.assertTrue(kw['start_new_session'])

    def test_linux_wayland_session(self):
        (ok, _), calls = self.open('linux', which_from('xterm'), env={'WAYLAND_DISPLAY': 'wayland-0'})
        self.assertTrue(ok)
        self.assertEqual(len(calls), 1)

    def test_no_window_possible_prints_command(self):
        cases = [('linux', which_from('xterm'), {}),               # no graphical session
                 ('linux', which_from(), {'DISPLAY': ':0'}),       # no terminal installed
                 ('darwin', which_from(), {})]                     # osascript missing
        for platform, which, env in cases:
            (ok, message), calls = self.open(platform, which, env)
            self.assertFalse(ok)
            self.assertEqual(calls, [])
            self.assertIn(f'orch log --instance "{INSTANCE}"', message)

    def test_failing_terminal_does_not_raise(self):
        (ok, message), calls = self.open('win32', error=OSError('denied'))
        self.assertFalse(ok)
        self.assertIn('orch log', message)


class StartOpensWindowOnEachSystem(V03Case):
    """orch start with the real window opener and simulated processes, for the three systems."""

    def check(self, platform, which, env):
        self.which_map = which
        self.env.update(env)
        self.clock.hooks.append(lambda: self.popen_calls and self.write_state('heartbeat.json', {'epoch': self.clock.now()}))
        self.assertEqual(self.orch('start', platform=platform, open_window=platform_open.open_log_window), 0)
        self.assertEqual(len(self.popen_calls), 2)
        engine, window = self.popen_calls
        self.assertIn('supervise', engine[0])
        self.assertIn('new window', self.text)
        return window

    def test_windows(self):
        argv, kw = self.check('win32', {}, {})
        self.assertEqual(argv[1:], ['-m', 'orchestrator', 'orch', '--instance', str(self.instance), 'log'])
        self.assertEqual(kw['creationflags'], platform_open.CREATE_NEW_CONSOLE)

    def test_macos(self):
        argv, _ = self.check('darwin', {'osascript': '/usr/bin/osascript'}, {})
        self.assertEqual(argv[0], 'osascript')
        self.assertIn(str(self.instance), argv[2])

    def test_linux(self):
        argv, _ = self.check('linux', {'konsole': '/usr/bin/konsole', 'xterm': '/usr/bin/xterm'}, {'DISPLAY': ':1'})
        self.assertEqual(argv[:2], ['/usr/bin/konsole', '-e'])
        self.assertEqual(argv[-1], 'log')

    def test_linux_without_terminal_explains(self):
        self.clock.hooks.append(lambda: self.popen_calls and self.write_state('heartbeat.json', {'epoch': self.clock.now()}))
        self.assertEqual(self.orch('start', platform='linux', open_window=platform_open.open_log_window), 0)
        self.assertEqual(len(self.popen_calls), 1)
        self.assertIn('orch log --instance', self.text)


if __name__ == '__main__':
    unittest.main()
