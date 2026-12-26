"""Which downloaded engine versions are in use (V11, X10).

Every program that runs from ``<root>/engines/<version>-<sha>`` holds, for its whole life, a locked file in
``<root>/uses/<version>-<sha>/``. The operating system frees the lock when the program ends, however it ends.
A use is registered, and a version removed, only while holding ``<root>/uses.lock`` for a moment: a version
cannot disappear between the check and the start. Same locks on Linux, macOS and Windows.
"""
import os
import time
from contextlib import contextmanager
from pathlib import Path

from .local import Lock

USES = 'uses'
GATE = 'uses.lock'
WAIT_SECONDS = 10.0


@contextmanager
def held(path, wait=WAIT_SECONDS, poll=0.05):
    """A short lock between processes; yields False if somebody else kept it for the whole wait."""
    lock = Lock(path)
    end = time.monotonic() + wait
    got = lock.acquire()
    while not got and time.monotonic() < end:
        time.sleep(poll)
        got = lock.acquire()
    try:
        yield got
    finally:
        lock.release()


class EngineUse:
    def __init__(self, root, directory):
        self.root = Path(root)
        self.directory = Path(directory)
        self.lock = None

    def acquire(self):
        """True when the version is there and will stay until ``release()``."""
        with held(self.root / GATE) as got:
            if not got or not (self.directory / 'orchestrator' / '__init__.py').is_file():
                return False
            name = '%d-%s.lock' % (os.getpid(), os.urandom(6).hex())
            lock = Lock(self.root / USES / self.directory.name / name)
            if not lock.acquire():
                return False
            self.lock = lock
        return True

    def release(self):
        if self.lock is None:
            return
        self.lock.release()
        try:
            self.lock.path.unlink()
        except OSError:
            pass
        self.lock = None


def _working_folders():
    """Working folders of the running programs, where the system lists them (Linux): programs that did not
    register, for example started by hand. Elsewhere only the registered uses count."""
    try:
        pids = [p for p in os.listdir('/proc') if p.isdigit()]
    except OSError:
        return
    for pid in pids:
        try:
            yield Path(os.readlink('/proc/%s/cwd' % pid))
        except OSError:
            continue


def in_use(root, directory):
    """True if a program uses the version. Call it while holding ``uses.lock``. Files left by programs that
    ended suddenly are removed. A list that cannot be read counts as a use."""
    directory = Path(directory)
    folder = Path(root) / USES / directory.name
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        names = []
    except OSError:
        return True
    for name in names:
        lock = Lock(folder / name)
        try:
            if not lock.acquire():
                return True
            lock.release()
            (folder / name).unlink()
        except OSError:
            return True
    try:
        folder.rmdir()
    except OSError:
        pass
    real = directory.resolve()
    return any(cwd == real or real in cwd.parents for cwd in _working_folders())
