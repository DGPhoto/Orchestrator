"""Primitive comuni: tempo, JSON atomico, hash, lock di file.

Ripresi dalla v2: scrittura JSON con file temporaneo e os.replace (engine_v1.write_json),
lock esclusivo con O_EXCL (orchestrator.lock), timestamp UTC.
"""
import datetime as dt
import hashlib
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


class OrchestratorError(RuntimeError):
    """Errore generico del motore."""


class Clock:
    """Orologio reale. I test usano FakeClock con la stessa interfaccia."""

    def now(self):
        return time.time()

    def monotonic(self):
        return time.monotonic()

    def sleep(self, seconds):
        if seconds > 0:
            time.sleep(seconds)


class FakeClock(Clock):
    def __init__(self, start=1_800_000_000.0):
        self.t = float(start)

    def now(self):
        return self.t

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(0.0, seconds)

    def advance(self, seconds):
        self.t += seconds


def iso(epoch=None):
    if epoch is None:
        epoch = time.time()
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def display_timestamp(value):
    """Rende in UTC i timestamp persistiti, assumendo UTC se manca il fuso."""
    if not isinstance(value, str) or len(value) < 19:
        return value
    try:
        instant = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=dt.timezone.utc)
        return instant.astimezone(dt.timezone.utc).isoformat().replace('+00:00', 'Z')
    except (ValueError, OverflowError):
        return value


def stamp(epoch=None):
    if epoch is None:
        epoch = time.time()
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')


def read_json(path, default=None):
    path = Path(path)
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def write_json(path, data, attempts=5, *, skip_unchanged=False):
    """Scrittura atomica. Su Windows os.replace può fallire se un lettore tiene aperto il file:
    pochi tentativi ravvicinati, poi l'errore risale (lo stato non si perde in silenzio)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=False) + '\n'
    if skip_unchanged:
        # Only used for repeated service snapshots, not for heartbeat,
        # process markers, journals or task transitions. Check the actual
        # on-disk contents, not a cached value or mtime.
        try:
            if path.read_text(encoding='utf-8') == text:
                return
        except (OSError, UnicodeError):
            pass  # missing/unreadable snapshot follows the normal write path
    tmp = path.with_name(path.name + f'.{os.getpid()}.tmp')
    last = None
    for i in range(attempts):
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            _fsync_dir(path.parent)
            return
        except OSError as ex:
            last = ex
            time.sleep(0.05 * (i + 1))
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass
    raise last


def _fsync_dir(d):
    if os.name == 'nt':
        return  # su Windows le directory non si aprono per fsync; os.replace è già durevole su NTFS
    try:
        fd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


class ProcessLock:
    """Lock del sistema operativo tenuto per tutta la vita del processo (msvcrt/fcntl).

    Il sistema lo rilascia da sé se il processo muore: nessun lock residuo dopo un crash o un
    riavvio della macchina, nessun problema di PID riutilizzati.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.fd = None

    def try_acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT)
        try:
            if os.name == 'nt':
                import msvcrt
                os.lseek(fd, 0, 0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self.fd = fd
        return True

    def release(self):
        if self.fd is None:
            return
        try:
            if os.name == 'nt':
                import msvcrt
                os.lseek(self.fd, 0, 0)
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_UN)
        except OSError:
            pass
        os.close(self.fd)
        self.fd = None


def is_locked(path):
    """Vero se un altro processo tiene il lock (senza prenderlo in modo duraturo)."""
    lk = ProcessLock(path)
    if lk.try_acquire():
        lk.release()
        return False
    return True


def acquire_stable(path, make_parent=True):
    """Take the lock of ``path`` and make sure the file is still the one at ``path``: a lock file removed
    by its previous holder between our open and our lock would protect nothing (POSIX only; Windows
    cannot remove a file that is open). Returns the held ProcessLock or None if someone else holds it.

    Such a lock file may be removed only with ``release_removing`` (V25, V4RC13-X01)."""
    path = Path(path)
    while True:
        if not make_parent and not path.parent.is_dir():
            raise FileNotFoundError(2, 'No such folder', str(path.parent))
        lock = ProcessLock(path)
        if not lock.try_acquire():
            return None
        if os.name == 'nt':
            return lock
        try:
            now, held = os.stat(path), os.fstat(lock.fd)
            if (now.st_dev, now.st_ino) == (held.st_dev, held.st_ino):
                return lock
        except OSError:
            pass
        lock.release()                                  # removed meanwhile: take the new file


def release_removing(lock):
    """Give back a lock taken with ``acquire_stable`` and remove its file (V25, V4RC13-X01).

    On POSIX the file is removed *while still held*: whoever opened it before can only fail to lock it or,
    after our release, find that it is no longer the file at the path (``acquire_stable`` then takes the new
    one). Removing it after the release would let a second holder lock and verify the file and then lose
    it, so that a third one creates and locks another file: two holders at once. Windows cannot remove a
    file that is still open (here or in another process), so there the file is removed after the release
    and only if nobody has it open."""
    if lock is None or lock.fd is None:
        return
    path = lock.path
    if os.name == 'nt':
        lock.release()
        try:
            path.unlink()
        except OSError:
            pass
        return
    try:
        now, held = os.stat(path), os.fstat(lock.fd)
        if (now.st_dev, now.st_ino) == (held.st_dev, held.st_ino):
            path.unlink()
    except OSError:
        pass
    lock.release()


# --- shared use of an installation (V20, X09) ---------------------------------------------------
#
# Every engine start holds a "use" of the installation it runs from: an exclusively locked file of its
# own in <engine>/.orchestrator-users/. A use is registered only while holding the installation gate
# <engine>/.orchestrator-install.lock, which install.py keeps for the whole installation, update or
# removal. So: several engines (several projects) share the installation; the installer, holding the
# gate, sees every live use (a locked file) and no new use can appear until it ends. Only exclusive
# operating-system locks are used, so it works the same with fcntl and msvcrt.

INSTALL_MANIFEST = '.orchestrator-install.json'
INSTALL_GATE = '.orchestrator-install.lock'
INSTALL_USERS = '.orchestrator-users'
INSTALL_USE_ENV = 'ORCH_INSTALL_USE'


class InstallationBusy(OrchestratorError):
    """The installation is being installed, updated or removed right now."""


class InstallationUse:
    """Held by every engine start for its whole life. Does nothing for a folder that is not an
    installation (no manifest: a development checkout)."""

    POLL = 0.05                                         # seconds between two looks at a busy gate (inherited use)

    def __init__(self, root, instance=None, what='engine', env=None, sleep=None):
        self.root = Path(root)
        self.instance = instance
        self.what = what
        self.env = os.environ if env is None else env
        self.sleep = sleep or time.sleep
        self.lock = None
        self.path = None

    def inherited(self):
        """The parent process (``supervise``) holds a live use of this installation right now."""
        value = self.env.get(INSTALL_USE_ENV)
        if not value:
            return False
        path = Path(value)
        try:
            if path.parent.resolve() != (self.root / INSTALL_USERS).resolve():
                return False
        except OSError:
            return False
        return path.is_file() and is_locked(path)

    def _gate(self):
        try:
            return acquire_stable(self.root / INSTALL_GATE, make_parent=False)
        except OSError:                                 # the engine folder is gone (removed)
            return None

    def _busy(self):
        return InstallationBusy(
            'Orkestrator is being installed, updated or removed in {} right now. '
            'Wait until it ends, then start again.'.format(self.root))

    def acquire(self):
        """Register a use of its own (V25, V4RC12-X09: also a ``start`` launched by ``supervise``, so that
        the engine stays protected if the supervisor ends before it). While the parent's use is live no
        installation can go ahead: a busy gate is then only an installer about to refuse, or another start
        registering, so the child waits for it; as soon as the parent's use is gone it is refused like any
        other start."""
        if not (self.root / INSTALL_MANIFEST).is_file():
            return self
        while True:
            gate = self._gate()
            if gate is not None:
                break
            if not self.inherited():
                raise self._busy()
            self.sleep(self.POLL)
        try:
            if not (self.root / INSTALL_MANIFEST).is_file():
                raise self._busy()                      # removed while we waited for the gate
            folder = self.root / INSTALL_USERS
            folder.mkdir(exist_ok=True)
            import secrets
            name = '{}-{}'.format(os.getpid(), secrets.token_hex(6))
            path = folder / (name + '.lock')
            lock = ProcessLock(path)
            if not lock.try_acquire():                  # cannot happen: the name is new
                raise InstallationBusy('Could not register the start in {}.'.format(folder))
            try:
                write_json(folder / (name + '.json'), {
                    'pid': os.getpid(), 'what': self.what,
                    'instance': str(self.instance) if self.instance is not None else None})
            except OSError:
                pass
            self.lock, self.path = lock, path
        finally:
            gate.release()
        return self

    def release(self):
        if self.lock is None:
            return
        self.lock.release()
        self.lock = None
        for path in (self.path, self.path.with_suffix('.json')):
            try:
                path.unlink()
            except OSError:
                pass
        self.path = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
        return False


def installation_users(root, remove_stale=True):
    """Live uses of the installation in ``root`` (call it while holding the gate): a list of dicts with
    ``pid``, ``what`` and ``instance``. Files left by an engine that ended without cleaning up are
    removed."""
    folder = Path(root) / INSTALL_USERS
    users = []
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return users
    for path in entries:
        if path.suffix != '.lock' or path.is_symlink() or not path.is_file():
            continue
        info = path.with_suffix('.json')
        lock = ProcessLock(path)
        if lock.try_acquire():
            lock.release()
            if remove_stale:
                for stale in (path, info):
                    try:
                        stale.unlink()
                    except OSError:
                        pass
            continue
        try:
            data = json.loads(info.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
        users.append(data if isinstance(data, dict) else {})
    if remove_stale:
        try:
            folder.rmdir()                              # only if empty
        except OSError:
            pass
    return users


def write_text_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f'.{os.getpid()}.tmp')
    tmp.write_text(text, encoding='utf-8')
    os.replace(tmp, path)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def canonical_json(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def pid_alive(pid):
    """Vero se il processo esiste. Su Windows usa OpenProcess (nessuna dipendenza esterna)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            # ERROR_INVALID_PARAMETER: no such PID. Access denied is NOT proof
            # that the process is gone (especially during legacy reconciliation).
            return ctypes.get_last_error() != 87
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class LockBusy(OrchestratorError):
    pass


@contextmanager
def exclusive_lock(path, payload=''):
    """Lock esclusivo su file (come la v2). Non rimuove mai lock altrui."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise LockBusy(f'Already in use, lock file present: {path}')
    try:
        os.write(fd, (payload or str(os.getpid())).encode('utf-8'))
        os.close(fd)
        yield
    finally:
        path.unlink(missing_ok=True)


def safe_name(text):
    return ''.join(c if c.isalnum() or c in '-_.' else '_' for c in text)
