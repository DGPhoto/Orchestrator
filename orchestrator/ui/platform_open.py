"""Open a new terminal window that follows the activity log.

Windows opens a new console, macOS asks Terminal through ``osascript`` and Linux
uses the first available terminal emulator. The process launcher and the PATH
lookup are injected, so tests never open a real window.
"""
import os
import shlex
import shutil
import subprocess
import sys

from .home import ENGINE_DIR

LINUX_TERMINALS = ('x-terminal-emulator', 'gnome-terminal', 'konsole', 'xfce4-terminal', 'xterm')
# Option that introduces the command to run, for each terminal.
_EXEC_OPTION = {'x-terminal-emulator': ['-e'], 'gnome-terminal': ['--'], 'konsole': ['-e'],
                'xfce4-terminal': ['-x'], 'xterm': ['-e']}
CREATE_NEW_CONSOLE = 0x00000010
_QUIET = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL}


def log_command(instance, python=None):
    python = sys.executable if python is None else python
    return [python, '-m', 'orchestrator', 'orch', '--instance', str(instance), 'log']


def manual_command(instance):
    return f'orch log --instance "{instance}"'


def _applescript_string(text):
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def window_command(platform, command, which=shutil.which, env=None, engine=ENGINE_DIR):
    """Return (argv, popen options) to open the window, or None if not possible."""
    env = {} if env is None else env
    if platform == 'win32':
        # No redirection: the new console must show the output.
        return command, {'creationflags': CREATE_NEW_CONSOLE, 'cwd': str(engine)}
    if platform == 'darwin':
        if not which('osascript'):
            return None
        script = f'cd {shlex.quote(str(engine))} && exec {shlex.join(command)}'
        return (['osascript', '-e', f'tell application "Terminal" to do script {_applescript_string(script)}',
                 '-e', 'tell application "Terminal" to activate'],
                {'start_new_session': True, **_QUIET})
    # Linux and other POSIX systems need a graphical session.
    if not (env.get('DISPLAY') or env.get('WAYLAND_DISPLAY')):
        return None
    for name in LINUX_TERMINALS:
        path = which(name)
        if path:
            return [path, *_EXEC_OPTION[name], *command], {'cwd': str(engine), 'start_new_session': True, **_QUIET}
    return None


def open_log_window(instance, platform=None, which=shutil.which, popen=subprocess.Popen, env=None,
                    python=None, engine=ENGINE_DIR):
    """Return (opened, message). Never raises for a missing or failing terminal."""
    platform = sys.platform if platform is None else platform
    env = os.environ if env is None else env
    plan = window_command(platform, log_command(instance, python), which, env, engine)
    hint = f'To follow the activity, open a new terminal window and run: {manual_command(instance)}'
    if plan is None:
        return False, 'Could not open a log window on this computer. ' + hint
    argv, options = plan
    try:
        popen(argv, **options)
    except (OSError, ValueError) as ex:
        return False, f'Could not open a log window ({type(ex).__name__}). ' + hint
    return True, 'The activity log opened in a new window.'
