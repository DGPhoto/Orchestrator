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
        raise LockBusy(f'Lock presente: {path}')
    try:
        os.write(fd, (payload or str(os.getpid())).encode('utf-8'))
        os.close(fd)
        yield
    finally:
        path.unlink(missing_ok=True)


def safe_name(text):
    return ''.join(c if c.isalnum() or c in '-_.' else '_' for c in text)
