"""Parts of ``ork doctor``: the name git writes in the saved versions (V48), the space used by the logs and the
offer to clean them (V43).

``ctx`` is a ``commands.System``.
"""
import subprocess
import tempfile
from pathlib import Path

from ..core import diskspace
from ..core.pipeline import SET_IDENTITY
from ..core.util import stamp

# The command that installs git, by package manager. Same table as LINUX_GIT in install.py (the installed engine
# does not import the installation program).
LINUX_GIT = (('apt-get', 'sudo apt-get install git'), ('dnf', 'sudo dnf install git'),
             ('yum', 'sudo yum install git'), ('zypper', 'sudo zypper install git'),
             ('pacman', 'sudo pacman -S git'), ('apk', 'sudo apk add git'))
OLD_NAME = 'Orchestrator'       # name of the product and of its default folder before 4.0 (V40)
RECENT_SECONDS = 3600           # younger logs can belong to a command that is still running


def linux_git_fix(ctx):
    """How to install git with the package manager of this computer; None if none is known."""
    command = next((command for manager, command in LINUX_GIT if ctx.which(manager)), None)
    return f'Install it with: {command}' if command else None


def apple_tools_missing(ctx, git):
    """macOS: without Apple's developer tools ``/usr/bin/git`` exists but only opens an installation window, so
    it must not be run. A git from elsewhere (for example Homebrew) works without them."""
    if ctx.platform != 'darwin' or git != '/usr/bin/git':
        return False
    try:
        out = ctx.run(['xcode-select', '-p'], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False                                    # not known: the check of git itself will tell
    return out.returncode != 0


def folder_checks(ctx):
    """Yield (level, message, fix) about an installation in the default folder used before 4.0 (V40). It keeps
    working where it is: nothing is moved."""
    from . import updates
    if ctx.engine.name == OLD_NAME and updates.installed(ctx.engine):
        yield 'OK', (f'Orkestrator is installed in a folder with its earlier name ({ctx.engine}). It keeps working '
                     'there: nothing has to be moved.'), None
        return
    old = Path((ctx.env.get('SystemDrive') or 'C:') + '\\' + OLD_NAME) if ctx.platform == 'win32' \
        else ctx.home / OLD_NAME
    if old != ctx.engine and updates.installed(old):
        yield 'OK', (f'An earlier installation is also in {old}. It keeps working, with its projects: nothing has to '
                     'be moved.'), None


def git_knows_person(ctx, git):
    """True if git has a name and an email address for this person. The question is the one git asks itself
    before a commit, without the values it could guess from the computer. Same rule as the engine."""
    env = {**ctx.env, 'GIT_TERMINAL_PROMPT': '0'}
    for name in ('GIT_AUTHOR_IDENT', 'GIT_COMMITTER_IDENT'):
        try:
            out = ctx.run([git, '-c', 'user.useConfigOnly=true', 'var', name], capture_output=True, text=True,
                          timeout=30, stdin=subprocess.DEVNULL, env=env, cwd=tempfile.gettempdir())
        except (OSError, subprocess.SubprocessError, ValueError):
            return False
        if out.returncode != 0:
            return False
    return True


def identity_checks(ctx, git):
    """Yield (level, message, fix) when git does not know who writes the versions."""
    if not git_knows_person(ctx, git):
        yield 'WARN', ('git does not know your name and email address. Until you set them, the saved versions of your '
                       'projects are signed "Orkestrator".'), \
            ('To use your own name, type these two commands (any name; the second value does not have to be a real '
             'address): ' + '   and   '.join(SET_IDENTITY))


def _files(n):
    return '1 file' if n == 1 else f'{n:,} files'


def disk_checks(ctx, instance, config=None):
    """Yield (level, message, fix), like ``commands.doctor_checks``. ``config``: data of project.json."""
    minimum = diskspace.min_free(config or {})
    free = ctx.disk_free(instance)
    if free is not None:
        left = diskspace.size_text(free)
        if minimum and free < minimum:
            yield 'WARN', f'Disk almost full: {left} free. Work is paused below {diskspace.size_text(minimum)}.', \
                'Free some space, then Orkestrator continues by itself.'
        else:
            yield 'OK', f'Disk space: {left} free', None
    count, size = diskspace.usage(instance / 'logs')
    git_count, git_size = diskspace.usage(instance / 'logs' / 'git')
    yield 'OK', (f'Logs of this project use {diskspace.size_text(size)} ({_files(count)}); '
                 f'git commands: {diskspace.size_text(git_size)} ({_files(git_count)})'), None


def offer_cleanup(ctx, instance):
    """Ask, only when a person is typing, whether to remove the old git logs. True if they were removed.

    Kept: logs of the last hour, and those named by an open question, a task or a message in the log."""
    from .menu import interactive
    if not interactive(ctx):
        return False
    count, size = diskspace.usage(instance / 'logs' / 'git')
    if not count:
        return False
    while True:
        ctx.write(f'Clean the old logs of git commands ({diskspace.size_text(size)})? Logs that a question or a '
                  'message refers to are kept. Type y for yes, n for no [n]: ', end='')
        answer = (ctx.stdin.readline() or '').strip().lower()
        if answer in ('y', 'yes'):
            break
        if answer in ('', 'n', 'no'):
            ctx.write('Nothing was changed.')
            return False
        ctx.write('Type y for yes or n for no.', 'ERROR')
    removed, freed = diskspace.clear_logs(instance, stamp(ctx.now() - RECENT_SECONDS))
    ctx.write(f'Removed {_files(removed)}: {diskspace.size_text(freed)} freed.', 'OK')
    return True
