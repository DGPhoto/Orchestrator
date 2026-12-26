"""Open a new terminal window that follows the activity log.

Windows opens a new console, macOS asks Terminal through ``osascript`` and Linux
uses the first terminal emulator that works. The process launcher and the PATH
lookup are injected, so tests never open a real window.
"""
import os
import shlex
import shutil
import subprocess
import sys
import time

from .home import ENGINE_DIR

LINUX_TERMINALS = ('x-terminal-emulator', 'gnome-terminal', 'konsole', 'xfce4-terminal', 'xterm')
# Option that introduces the command to run, for each terminal.
_EXEC_OPTION = {'x-terminal-emulator': ['-e'], 'gnome-terminal': ['--'], 'konsole': ['-e'],
                'xfce4-terminal': ['-x'], 'xterm': ['-e']}
CREATE_NEW_CONSOLE = 0x00000010
# How long a window program is watched for an immediate failure; osascript is slower to answer.
FAILURE_CHECKS = {'darwin': 30}
DEFAULT_CHECKS = 10
CHECK_SECONDS = 0.1
MAC_PERMISSION = ('Your Mac may not allow it: open System Settings, Privacy & Security, Automation, and allow your '
                  'terminal to control Terminal. ')
_QUIET = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}


def log_command(instance, python=None):
    python = sys.executable if python is None else python
    return [python, '-m', 'orchestrator', 'ork', '--instance', str(instance), 'log']


def manual_command(instance):
    return f'ork log --instance "{instance}"'


def _applescript_string(text):
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def window_commands(platform, command, which=shutil.which, env=None, engine=ENGINE_DIR):
    """Every (argv, popen options) that can open the window on this computer, the preferred one first."""
    env = {} if env is None else env
    if platform == 'win32':
        # No redirection: the new console must show the output.
        return [(command, {'creationflags': CREATE_NEW_CONSOLE, 'cwd': str(engine)})]
    if platform == 'darwin':
        if not which('osascript'):
            return []
        script = f'cd {shlex.quote(str(engine))} && exec {shlex.join(command)}'
        return [(['osascript', '-e', f'tell application "Terminal" to do script {_applescript_string(script)}',
                  '-e', 'tell application "Terminal" to activate'],
                 {'start_new_session': True, **_QUIET})]
    # Linux and other POSIX systems need a graphical session.
    if not (env.get('DISPLAY') or env.get('WAYLAND_DISPLAY')):
        return []
    found = [(which(name), name) for name in LINUX_TERMINALS]
    return [([path, *_EXEC_OPTION[name], *command], {'cwd': str(engine), 'start_new_session': True, **_QUIET})
            for path, name in found if path]


def failed_at_once(process, platform, sleep):
    """True if the window program ends with an error soon after its start. Still running, or ended without
    an error (some terminals hand the window over to another process), counts as opened."""
    poll = getattr(process, 'poll', None)
    if poll is None:
        return False
    code = poll()
    for _ in range(FAILURE_CHECKS.get(platform, DEFAULT_CHECKS)):
        if code is not None:
            break
        sleep(CHECK_SECONDS)
        code = poll()
    return code not in (None, 0)


def why_not_started(ex):
    """Why a program did not start, in plain words (V40)."""
    if isinstance(ex, FileNotFoundError):
        return 'a program it needs was not found'
    if isinstance(ex, PermissionError):
        return 'this computer did not allow it'
    return 'the program for it did not start'


def open_log_window(instance, platform=None, which=shutil.which, popen=subprocess.Popen, env=None,
                    python=None, engine=ENGINE_DIR, sleep=time.sleep):
    """Return (opened, message). Never raises for a missing or failing terminal. A window that fails at once
    is never announced as open, and on Linux the next terminal is tried (V28, V4UX-22)."""
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    problem = 'Could not open a log window on this computer. '
    for argv, options in window_commands(platform, log_command(instance, python), which, env, engine):
        try:
            process = popen(argv, **options)
        except (OSError, ValueError) as ex:
            problem = f'Could not open a log window: {why_not_started(ex)}. '
            continue
        if not failed_at_once(process, platform, sleep):
            return True, 'The activity log opened in a new window.'
        problem = 'The log window could not be opened. ' + (MAC_PERMISSION if platform == 'darwin' else '')
    return False, f'{problem}To follow the activity, open a new terminal window and run: {manual_command(instance)}'
