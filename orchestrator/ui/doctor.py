"""Disk space part of ``ork doctor`` (V43): space used by the logs, and the offer to clean them.

``ctx`` is a ``commands.System``. The two functions are called by ``commands.cmd_doctor``.
"""
from ..core import diskspace
from ..core.util import stamp

RECENT_SECONDS = 3600           # younger logs can belong to a command that is still running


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
    ctx.write(f'Clean the old logs of git commands ({diskspace.size_text(size)})? Logs that a question or a '
              'message refers to are kept. Type y for yes, n for no [n]: ', end='')
    if (ctx.stdin.readline() or '').strip().lower() not in ('y', 'yes'):
        ctx.write('Nothing was changed.')
        return False
    removed, freed = diskspace.clear_logs(instance, stamp(ctx.now() - RECENT_SECONDS))
    ctx.write(f'Removed {_files(removed)}: {diskspace.size_text(freed)} freed.', 'OK')
    return True
