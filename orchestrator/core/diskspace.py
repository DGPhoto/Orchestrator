"""Disk space (V43): free space, "disk full" errors, and a limit for the logs of the Git commands.

Nothing here writes: only old log files are removed, so it also works when the disk is full.
"""
import errno
import heapq
import json
import math
import os
import re
import shutil
import threading
from contextlib import contextmanager
from pathlib import Path

from .util import OrchestratorError, stamp

MB = 1024 * 1024
GB = 1024 * MB

# Settings read from project.json; the defaults apply when they are missing or not valid.
MIN_FREE_BYTES = GB             # monitoring.min_free_disk_bytes (0 or null: never pause)
GIT_MAX_FILES = 500             # logging.git_max_files, for each folder in logs/git (null: no limit)
GIT_MAX_BYTES = 20 * MB         # logging.git_max_bytes, for each folder in logs/git (null: no limit)

RESUME_FACTOR = 1.1             # a little more than the threshold, so that work does not stop and go
RETRY_SECONDS = 60              # after a write refused by the system, whatever the free space says
WHAT_TO_DO = 'Free some space, then Orkestrator continues by itself.'
KEEP_RATIO = 0.8                # a cleanup goes below the limit, so that it is not needed at every command

# Names given by procs._open_logs, now and in the previous versions: <UTC time>Z-...log
LOG_NAME = re.compile(r'\d{8}T\d{6,}Z-.+\.log')
_CITED = re.compile(r'\d{8}T\d{6,}Z-[^\s/\\"\'<>|:*?]+?\.log')
_FULL_ERRNO = {errno.ENOSPC, getattr(errno, 'EDQUOT', errno.ENOSPC)}
_FULL_WINERROR = (39, 112)      # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL
_FULL_TEXT = re.compile(r'(?i)no space left on device|disk quota exceeded|not enough space on the disk')


class DiskFull(OrchestratorError):
    """A command failed because the disk is full: the step is repeated when there is space again."""


def _limit(section, key, default):
    """A positive whole number, None for "no limit", or the default for anything else."""
    value = section.get(key, default) if isinstance(section, dict) else default
    if value is None:
        return None
    return value if type(value) is int and value > 0 else default


def git_limits(data):
    section = data.get('logging')
    return _limit(section, 'git_max_files', GIT_MAX_FILES), _limit(section, 'git_max_bytes', GIT_MAX_BYTES)


def min_free(data):
    section = data.get('monitoring')
    value = section.get('min_free_disk_bytes', MIN_FREE_BYTES) if isinstance(section, dict) else MIN_FREE_BYTES
    if value is None:
        return 0
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return MIN_FREE_BYTES
    return value


def free_bytes(path):
    """Free space for this user on the disk of ``path``; None when the system does not tell."""
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def size_text(size):
    for unit, name in ((GB, 'GB'), (MB, 'MB')):
        if size >= unit / 10:
            return f'{size / unit:.1f} {name}'
    return f'{size / 1024:.0f} KB'


def low_text(free, minimum):
    left = 'the space left is not known' if free is None else f'{size_text(free)} free'
    return f'Disk almost full: {left}, {size_text(minimum * RESUME_FACTOR)} needed. {WHAT_TO_DO}'


def full_text(text):
    """True if the output of a command says that the disk is full (commands run in English or not:
    a translated text is not recognised, and is then handled like any other failure)."""
    return bool(_FULL_TEXT.search(text or ''))


def is_disk_full(ex, text=False):
    """True if ``ex`` was caused by a full disk. With ``text``, its message counts too: a Git command
    reports the problem only in words."""
    seen = set()
    while ex is not None and id(ex) not in seen:
        seen.add(id(ex))
        if isinstance(ex, DiskFull):
            return True
        if isinstance(ex, OSError) and (ex.errno in _FULL_ERRNO or getattr(ex, 'winerror', None) in _FULL_WINERROR):
            return True
        if text and full_text(str(ex)):
            return True
        ex = ex.__cause__ or ex.__context__
    return False


# --- logs of the Git commands ------------------------------------------------------------------

def _stem(name):
    """The two files of a command (output and errors) share it."""
    return name[:-len('.stderr.log')] if name.endswith('.stderr.log') else name[:-len('.log')]


def _names(folder):
    """Log files of commands in ``folder``, one at a time: there can be millions."""
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if LOG_NAME.fullmatch(entry.name) and entry.is_file(follow_symlinks=False):
                    yield entry.name
    except OSError:
        return


def cited_logs(instance):
    """Logs named by an open question, by the state of a task, of the service or of the AI services, or
    by a message in the current log. None if something cannot be read: then nothing may be removed.

    Read from the disk, never from the memory of the engine: this runs in any thread, and also in
    ``ork doctor`` next to a running engine."""
    instance = Path(instance)
    texts = []
    try:
        path = instance / 'questions' / 'questions.json'
        if path.exists():
            items = json.loads(path.read_text(encoding='utf-8-sig'))['items']
            texts.append(json.dumps([q for q in items if q.get('status') == 'open'], ensure_ascii=False))
        state = instance / 'state'
        for path in (state / 'service.json', state / 'services.json', *sorted((state / 'tasks').glob('*.json')),
                     instance / 'logs' / 'orchestrator.log'):
            try:
                texts.append(path.read_text(encoding='utf-8', errors='replace'))
            except FileNotFoundError:
                pass
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return {_stem(name) for text in texts for name in _CITED.findall(text)}


def prune_logs(folder, max_files, max_bytes, cited, before=None, stopped=lambda: False):
    """Remove the oldest command logs of ``folder`` when it is over a limit. Returns (files, bytes) removed.

    ``cited``: function that gives the logs to keep whatever the limits (None: remove nothing).
    ``before``: only logs with a name before this time stamp may be removed."""
    folder = Path(folder)
    if max_files is None and max_bytes is None:
        return 0, 0
    count = 0

    def counted():
        nonlocal count
        for name in _names(folder):
            count += 1
            yield name
    # Names begin with the time. Only the newest are kept in memory.
    newest = sorted(counted(), reverse=True) if max_files is None else heapq.nlargest(max_files, counted())
    sizes, total = [], 0
    for name in newest:
        try:
            size = os.stat(folder / name).st_size
        except OSError:
            size = 0
        sizes.append(size)
        total += size
    if (max_files is None or count <= max_files) and (max_bytes is None or total <= max_bytes):
        return 0, 0
    commands = {}                       # newest first: [files, bytes] of each command
    for name, size in zip(newest, sizes):
        item = commands.setdefault(_stem(name), [0, 0])
        item[0], item[1] = item[0] + 1, item[1] + size
    cutoff, files, used = None, 0, 0
    for stem, (n, size) in commands.items():
        files, used = files + n, used + size
        if ((max_files is not None and files > max_files * KEEP_RATIO)
                or (max_bytes is not None and used > max_bytes * KEEP_RATIO)):
            break
        cutoff = stem
    return _remove(folder, cited, stopped, lambda stem: (cutoff is None or stem < cutoff)
                   and (before is None or stem < before))


def _remove(folder, cited, stopped, wanted):
    keep = cited()
    removed = size = 0
    if keep is None:
        return 0, 0
    for name in _names(folder):
        if stopped():
            break
        stem = _stem(name)
        if stem in keep or not wanted(stem):
            continue
        path = folder / name
        try:
            length = os.stat(path).st_size
            path.unlink()
        except OSError:
            continue            # open in another program (Windows) or already removed: next time
        removed, size = removed + 1, size + length
    return removed, size


def git_log_folders(instance):
    try:
        return sorted(p for p in (Path(instance) / 'logs' / 'git').iterdir() if p.is_dir() and not p.is_symlink())
    except OSError:
        return []


def clear_logs(instance, before):
    """Remove every Git command log older than the time stamp ``before``, except the cited ones."""
    done = [_remove(folder, lambda: cited_logs(instance), lambda: False, lambda stem: stem < before)
            for folder in git_log_folders(instance)]
    return sum(n for n, _ in done), sum(b for _, b in done)


def usage(folder):
    """(files, bytes) in ``folder`` and in its subfolders, without following links."""
    files = size = 0
    pending = [str(folder)]
    while pending:
        try:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            files += 1
                            size += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return files, size


class GitLogs:
    """Keeps the folders in logs/git within the limits while the engine runs.

    Closed until the first ``sweep``: a folder left by an older version can hold millions of files, and
    the coordinator must never wait for them (its heartbeat would stop)."""

    def __init__(self, instance, limits):
        self.instance = Path(instance)
        self.limits = limits                    # function: the settings can change
        self._busy = threading.Lock()
        self._busy.acquire()
        self._swept = False
        self._guard = threading.Lock()
        self._running = {}                      # commands in progress: their files must stay
        self._failed = []                       # last failures: their message may not be saved yet
        self._stop = threading.Event()
        self._thread = None

    @contextmanager
    def command(self):
        """Around a Git command: until it ends, no log that could be its own is removed."""
        token = object()
        with self._guard:
            self._running[token] = stamp()
        try:
            yield
        finally:
            with self._guard:
                del self._running[token]

    def failed(self, path):
        with self._guard:
            self._failed = [*self._failed[-49:], _stem(Path(path).name)]

    def _cited(self):
        cited = cited_logs(self.instance)
        if cited is None:
            return None
        with self._guard:
            return cited.union(self._failed)

    def _prune(self, folder):
        with self._guard:
            before = min(self._running.values(), default=None) or stamp()
        return prune_logs(folder, *self.limits(), self._cited, before, self._stop.is_set)

    def prune(self, folder):
        """After a command that left its log. Skipped while another thread is cleaning."""
        if not self._busy.acquire(blocking=False):
            return
        try:
            self._prune(folder)
        finally:
            self._busy.release()

    def sweep(self, inline=False):
        """Bring every folder within the limits, once, in the background."""
        if self._swept:
            return
        self._swept = True
        if inline:
            self._sweep()
            return
        self._thread = threading.Thread(target=self._sweep, name='git-logs', daemon=True)
        self._thread.start()

    def _sweep(self):
        try:
            for folder in git_log_folders(self.instance):
                if self._stop.is_set():
                    break
                self._prune(folder)
        finally:
            self._busy.release()

    def close(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
