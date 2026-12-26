"""Esecuzione di processi esterni con timeout, gruppo di processi separato e log su file.

Ripreso da engine_v1.run: shim .cmd di Windows via cmd.exe, CREATE_NEW_PROCESS_GROUP o
start_new_session, terminazione dell'albero (Windows Job Object o killpg), stdout e stderr su file.
Nuovo: annullamento cooperativo (STOP immediato), filtro dell'ambiente configurabile,
registrazione del PID per il recupero dopo un crash.
"""
import os
import shutil
import signal
import subprocess
import time
import sys
import threading
import re
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path

from .util import OrchestratorError, stamp, write_json, read_json


# Every subprocess in a pipeline step (including Git and HTTP smoke) inherits
# this registry. A write-ahead marker covers even a crash between spawn and PID
# registration. Residual markers are deliberately fail-closed, not a PID lease.
_process_scope = ContextVar('process_scope', default=None)


@contextmanager
def process_scope(registry, owner, cancel=None):
    token = _process_scope.set((Path(registry), owner, cancel))
    try:
        yield
    finally:
        _process_scope.reset(token)


# --- Evidence rules (V21) ---------------------------------------------------
# A registry record is released only on positive, well-formed evidence. Every
# read distinguishes three outcomes: PRESENT (with identity), ABSENT (the kernel
# certainly has no such process) and UNKNOWN (read error, malformed data). An
# UNKNOWN is never treated as ABSENT, and a malformed boot identifier (current
# or persisted) is never treated as proof of a reboot.
PRESENT, ABSENT, UNKNOWN = 'present', 'absent', 'unknown'
_UUID = re.compile(r'[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}')
_NIL_UUID = '00000000-0000-0000-0000-000000000000'
_START_TICKS = re.compile(r'[0-9]+')
_STAT_NUMBER = re.compile(r'-?[0-9]+')
_STAT_FIELDS = 21      # up to the field after the start time: a shorter line was cut, maybe inside a number
_SCAN_ATTEMPTS = 5     # scans in a row while other processes are being born; the callers look again later
_START_TIME = re.compile(r'[1-9][0-9]*\.[0-9]{6}')
_PROC = Path('/proc')


def _canonical_uuid(value):
    """The UUID in lower case if value is exactly a canonical, non-nil UUID; else None."""
    if not isinstance(value, str) or not _UUID.fullmatch(value) or value == _NIL_UUID:
        return None
    return value.lower()


def _valid_pid(pid):
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0


def _proc_read(path):
    return path.read_bytes()


def _proc_bytes(path):
    data = _proc_read(path)
    return data.encode('utf-8', 'surrogateescape') if isinstance(data, str) else data


def linux_boot_id():
    try:
        return _canonical_uuid(_proc_bytes(_PROC / 'sys' / 'kernel' / 'random' / 'boot_id').decode('ascii').strip())
    except (OSError, UnicodeError):
        return None


def _stat_fields(path):
    """Fields of a /proc/PID/stat after the process name (state first); [] if malformed or cut (V38).

    The name is never decoded: it can hold any byte, also ")" and half of a UTF-8 character (Linux
    cuts it at 15 bytes). Everything after the last ")" is ASCII written by the kernel (V42)."""
    _, sep, tail = _proc_bytes(path).rpartition(b')')
    fields = tail.decode('ascii', 'replace').split() if sep else []
    if len(fields) < _STAT_FIELDS or len(fields[0]) != 1 or not all(map(_STAT_NUMBER.fullmatch, fields[1:])):
        return []
    return fields


def _over(stat):
    """The process has ended. State Z alone is not enough: Linux shows it also when only the first thread
    has ended and other threads (field num_threads) still work on the files (V38)."""
    return stat[0] in 'ZXx' and int(stat[17]) <= 1


def linux_lookup(pid):
    """(PRESENT, identity) | (ABSENT, None) | (UNKNOWN, None) from /proc."""
    if not _valid_pid(pid) or not (_PROC / 'self' / 'stat').exists():
        return UNKNOWN, None
    try:
        stat = _stat_fields(_PROC / str(pid) / 'stat')
    except (FileNotFoundError, ProcessLookupError):
        return ABSENT, None
    except (OSError, UnicodeError):
        return UNKNOWN, None
    if not stat or not _START_TICKS.fullmatch(stat[19]):
        return UNKNOWN, None
    boot = linux_boot_id()
    if boot is None:
        return UNKNOWN, None
    return PRESENT, {'start_ticks': stat[19], 'boot_id': boot}


def linux_identity(pid):
    return linux_lookup(pid)[1]


def _kernel_pgid(pid):
    """Second evidence for a process whose stat gives no group: getpgid(2), which needs no file.

    The group, 0 when the kernel says that the process is gone (0 is never a group of ours), None if
    there is no answer. Asked only about the /proc of this system: its PIDs are the ones of getpgid."""
    if _PROC != Path('/proc') or not hasattr(os, 'getpgid'):
        return None
    try:
        return os.getpgid(pid)
    except ProcessLookupError:
        return 0
    except OSError:
        return None


def _kernel_group(pgid):
    """The kernel's answer about a whole group at one instant: signal 0, which delivers nothing (V38).

    False: no process is in the group, not even a zombie, and none can enter it any more. True: there is
    at least one, maybe only zombies. None: no answer."""
    try:
        os.kill(-pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return None


def _linux_births():
    """How many processes and threads the kernel has created since boot, None if it cannot be read.

    Zero is not a count (this process was born): a sandbox may always say so."""
    try:
        for line in _proc_bytes(_PROC / 'stat').splitlines():
            if line.startswith(b'processes '):
                return int(line.split()[1]) or None
    except (OSError, ValueError, IndexError):
        pass
    return None


def _linux_lists_all():
    """True only if /proc is known to list every process that this one can ask the kernel about (V38).

    With the mount option hidepid 2 ("invisible") or 4 ("ptraceable") the processes of other users are left
    out without an error: what is not listed proves nothing. Every mount on /proc must be a plain one, and
    must show this process under its own PID (else it is the /proc of another PID namespace)."""
    try:
        if os.readlink(_PROC / 'self') != str(os.getpid()):
            return False
        lines = _proc_bytes(_PROC / 'self' / 'mountinfo').splitlines()
    except OSError:
        return False
    found = False
    for line in lines:
        mount, _, source = line.partition(b' - ')      # ... mount point, options, ... - type, device, options
        mount, source = mount.split(), source.split()
        if len(mount) < 6:
            return False
        if mount[4] != b'/proc':
            continue
        if len(source) < 3 or source[0] != b'proc':
            return False
        hide = [o[8:] for o in mount[5].split(b',') + source[2].split(b',') if o.startswith(b'hidepid=')]
        # 1 ("noaccess") lists the processes and refuses to read them: that is an error, not a silence.
        if any(value not in (b'0', b'off', b'1', b'noaccess') for value in hide):
            return False
        found = True
    return found


def _simulated():
    """True when the process table is not the one of this kernel (tests): it cannot be asked about it."""
    if _is_darwin():
        return sys.platform != 'darwin' or _darwin_sysctl is not _KERNEL_SYSCTL
    return _PROC != Path('/proc')


def linux_group_live(pid):
    """True if a live process is in group ``pid`` (the leader may have exited), False only with proof
    that there is none, None (unknown) otherwise.

    A scan of /proc alone is not a proof (V38, V4RC15-X06): it lists the PIDs first and reads them later,
    and a member can start a child and exit in between. The proof is one of these:

    * the kernel says that the group has no process at all. An empty group stays empty;
    * only zombies are left: at least one member was read, all the members read have ended, /proc hides no
      process, and no process of the computer was born between the start of the listing and the last read.
      Every live member would descend from one that was listed: without births it was listed itself, and
      it was read. A zombie stays a zombie.

    When the kernel says that the group has a process and /proc shows none, the two disagree: look again,
    then the answer is None.
    """
    if not _valid_pid(pid) or not (_PROC / 'self' / 'stat').exists():
        return None
    if _simulated():
        return _linux_scan(pid)
    for _ in range(_SCAN_ATTEMPTS):
        if _kernel_group(pid) is False:
            return False
        births = _linux_births()
        ended = []
        live = _linux_scan(pid, ended)
        if live is not False:
            return live
        if ended and births is not None and births == _linux_births() and _linux_lists_all():
            return False
    return None


def _linux_scan(pid, ended=None):
    """One look at /proc: True if a live member was read, None if some process could be one, else False.

    False says only what was seen. The members read as ended are added to the list ``ended``: without
    them, nobody of the group was seen at all (V38).

    Not live members: a process that disappears during the scan, a zombie or dead one (states Z and X:
    it owns no files), one that the kernel has already taken out of its group (group -1).

    When a stat cannot be read or is malformed, the kernel is asked for the group of that process: an
    unrelated process does not make the answer unknown (V42). If it is in this group, or nobody can
    tell, it could be the only live member: then there is no proof of absence and the answer is None,
    never False (V26, V4RC13-X03).
    """
    unknown = False
    try:
        entries = list(_PROC.iterdir())
    except OSError:
        return None
    for p in entries:
        if not p.name.isdigit():
            continue
        try:
            stat = _stat_fields(p / 'stat')
        except (FileNotFoundError, ProcessLookupError):
            continue  # exited during the scan: certainly not a live member
        except (OSError, UnicodeError):
            stat = []
        if stat:
            if _over(stat) or stat[2] == '-1':
                if ended is not None and stat[2] == str(pid):
                    ended.append(int(p.name))
                continue
            if _START_TICKS.fullmatch(stat[2]):
                if int(stat[2]) == pid:
                    return True
                continue
        if _kernel_pgid(int(p.name)) in (None, pid):
            unknown = True
    return None if unknown else False


# --- macOS (Darwin) -------------------------------------------------------
# Standard library only: ctypes over sysctl(3). No subprocess per poll, no
# locale/time-zone parsing, microsecond start time. The kernel record layout is
# validated on every read (exact size, PID echo); any mismatch means "unknown",
# which keeps the caller fail-closed exactly like a missing /proc on Linux.
_CTL_KERN, _KERN_PROC, _KERN_PROC_PID, _KERN_PROC_PGRP = 1, 14, 1, 2
_KINFO_PROC_SIZE = 648           # sizeof(struct kinfo_proc), 64-bit macOS
_OFF_STARTTIME, _OFF_STAT, _OFF_PID = 0, 36, 40   # kp_proc.p_un.p_starttime, p_stat, p_pid
_SZOMB = 5
_darwin_libc = None


def _is_darwin():
    return sys.platform == 'darwin'


def _darwin_call(fn, *args):
    """Size-probe then read; retry when the table grows in between. None on error."""
    import ctypes
    import errno
    for _ in range(5):
        size = ctypes.c_size_t(0)
        if fn(*args, None, ctypes.byref(size), None, ctypes.c_size_t(0)) != 0:
            return None
        if size.value == 0:
            return b''
        size = ctypes.c_size_t(size.value + 8 * _KINFO_PROC_SIZE)
        buf = ctypes.create_string_buffer(size.value)
        if fn(*args, buf, ctypes.byref(size), None, ctypes.c_size_t(0)) == 0:
            return buf.raw[:size.value]
        if ctypes.get_errno() != errno.ENOMEM:
            return None
    return None


def _darwin_lib():
    global _darwin_libc
    if _darwin_libc is None:
        import ctypes
        import ctypes.util
        _darwin_libc = ctypes.CDLL(ctypes.util.find_library('c') or '/usr/lib/libc.dylib', use_errno=True)
    return _darwin_libc


def _darwin_sysctl(mib):
    """Raw bytes of sysctl(mib), b'' when the kernel returns nothing, None on error."""
    try:
        import ctypes
        arr = (ctypes.c_int * len(mib))(*mib)
        return _darwin_call(_darwin_lib().sysctl, arr, ctypes.c_uint(len(mib)))
    except (OSError, AttributeError, ValueError, TypeError):
        return None


_KERNEL_SYSCTL = _darwin_sysctl


def _darwin_sysctlbyname(name):
    try:
        return _darwin_call(_darwin_lib().sysctlbyname, name.encode('ascii'))
    except (OSError, AttributeError, ValueError, TypeError):
        return None


def _darwin_records(data):
    """Split a kinfo_proc array into (pid, p_stat, sec, usec); None if the layout is not the expected one."""
    import struct
    if not isinstance(data, (bytes, bytearray)) or len(data) % _KINFO_PROC_SIZE:
        return None
    out = []
    for base in range(0, len(data), _KINFO_PROC_SIZE):
        sec, usec = struct.unpack_from('<qi', data, base + _OFF_STARTTIME)
        stat, = struct.unpack_from('<b', data, base + _OFF_STAT)
        pid, = struct.unpack_from('<i', data, base + _OFF_PID)
        if pid <= 0 or not 1 <= stat <= 5 or sec <= 0 or not 0 <= usec < 1_000_000:
            return None
        out.append((pid, stat, sec, usec))
    return out


def darwin_boot_session():
    """Per-boot UUID (kern.bootsessionuuid): the macOS counterpart of Linux boot_id.

    kern.boottime is not used as identity: XNU shifts it when the wall clock is
    stepped, which would make a live group look like it belonged to a past boot.
    """
    raw = _darwin_sysctlbyname('kern.bootsessionuuid')
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        return None
    value = bytes(raw).split(b'\0', 1)[0].decode('ascii', 'replace').strip()
    # Canonical 8-4-4-4-12 only (V21, X13): anything else is "unknown", never a new boot.
    return value if _canonical_uuid(value) else None


def darwin_lookup(pid):
    """(PRESENT, identity) | (ABSENT, None) | (UNKNOWN, None) from sysctl.

    ABSENT only when the kernel answered successfully with no record; a failed
    call or an unexpected layout is UNKNOWN (V21, X14).
    """
    if not _valid_pid(pid):
        return UNKNOWN, None
    raw = _darwin_sysctl([_CTL_KERN, _KERN_PROC, _KERN_PROC_PID, pid])
    if raw == b'':
        return ABSENT, None
    recs = _darwin_records(raw)
    if not recs or len(recs) != 1 or recs[0][0] != pid:
        return UNKNOWN, None
    boot = darwin_boot_session()
    if boot is None:
        return UNKNOWN, None
    _, _, sec, usec = recs[0]
    return PRESENT, {'start_time': f'{sec}.{usec:06d}', 'boot_session': boot}


def darwin_identity(pid):
    return darwin_lookup(pid)[1]


def darwin_group_live(pgid):
    """True if a non-zombie process is in the group (leader may have exited), False if none, None if unknown.

    The kernel collects the members first and copies them later, so a list without live members can miss
    a child born in between: it counts only if the group does not exist any more (V38)."""
    if not isinstance(pgid, int) or pgid <= 0:
        return None
    recs = _darwin_records(_darwin_sysctl([_CTL_KERN, _KERN_PROC, _KERN_PROC_PGRP, pgid]))
    if recs is None:
        return None
    if any(stat != _SZOMB for _, stat, _, _ in recs):
        return True
    return False if _simulated() or _kernel_group(pgid) is False else None


def process_lookup(pid):
    return darwin_lookup(pid) if _is_darwin() else linux_lookup(pid)


def process_identity(pid):
    return darwin_identity(pid) if _is_darwin() else linux_identity(pid)


def group_live(pgid):
    return darwin_group_live(pgid) if _is_darwin() else linux_group_live(pgid)


def _defunct(pid):
    """True only if process ``pid`` was read as ended but not yet collected by its parent."""
    if _is_darwin():
        recs = _darwin_records(_darwin_sysctl([_CTL_KERN, _KERN_PROC, _KERN_PROC_PID, pid]))
        return bool(recs) and len(recs) == 1 and recs[0][:2] == (pid, _SZOMB)
    try:
        stat = _stat_fields(_PROC / str(pid) / 'stat')
    except OSError:
        return False
    return bool(stat) and _over(stat)


def _recorded_boot(identity):
    """Boot identifier of a persisted identity for this platform, or None if the
    record is not a complete, well-formed identity of this platform."""
    if not isinstance(identity, dict):
        return None
    if _is_darwin():
        start, boot = identity.get('start_time'), identity.get('boot_session')
        start_ok = isinstance(start, str) and _START_TIME.fullmatch(start)
    else:
        start, boot = identity.get('start_ticks'), identity.get('boot_id')
        start_ok = isinstance(start, str) and _START_TICKS.fullmatch(start)
    return _canonical_uuid(boot) if start_ok else None


def _same_boot(identity):
    """True same boot, False proven different boot, None unknown (stay fail-closed).

    Both the persisted and the current identifier must be canonical UUIDs: a
    malformed, empty or foreign value is never evidence of a reboot (V21, X13).
    """
    recorded = _recorded_boot(identity)
    if recorded is None:
        return None
    current = darwin_boot_session() if _is_darwin() else linux_boot_id()
    current = _canonical_uuid(current)
    if current is None:
        return None
    return current == recorded


# Serialise marker I/O within the coordinator. External sharing violations
# (indexer/antivirus/diagnostics) are retried too. Do not scan live markers.
_registry_lock = threading.RLock()
_live_markers = set()
_JOB_NAME = re.compile(r'^Global\\Orchestrator-[a-f0-9]{32}$')


class ProcessRegistryError(OrchestratorError):
    """Recoverable process containment/registry problem, not an agent failure."""


def _retry_io(fn):
    for i in range(8):
        try:
            return fn()
        except PermissionError:
            if i == 7:
                raise
            time.sleep(.025 * (i + 1))


def _marker_write(path, data):
    with _registry_lock:
        _retry_io(lambda: write_json(path, data))


def _marker_remove(path):
    with _registry_lock:
        _retry_io(lambda: path.unlink(missing_ok=True))


def _wait_group(pid, *, live_until, unknown_until):
    """Poll the group: False as soon as it is certainly empty, else the last answer (True or None)
    when its own time is over. An unknown answer is only a reason to look again (V42)."""
    while True:
        live = group_live(pid)
        if live is False or time.monotonic() >= (live_until if live else unknown_until):
            return live
        time.sleep(.025)


def _drain_group(pid, identity, *, grace=.15, timeout=3):
    """True only when the group is certainly empty; its live members are killed after ``grace``.

    Only called for a group we created, or a recovered matching leader. While the state of the group
    is unknown it is read again, up to ``timeout``; it is never signalled on an unknown state."""
    start = time.monotonic()
    live = _wait_group(pid, live_until=start + grace, unknown_until=start + max(grace, timeout))
    if live is not True:
        return live is False
    state, current = process_lookup(pid)
    if state == UNKNOWN:
        return False  # unreadable leader is not a vanished leader (V21, X14): no signal
    if state == PRESENT and current != identity:
        return False  # possible reuse: never signal an unrelated group
    # PRESENT and matching, or certainly ABSENT: a live group keeps its PGID
    # reserved, so the group is still the one we created.
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        return False
    end = time.monotonic() + timeout
    return _wait_group(pid, live_until=end, unknown_until=end) is False


def _ended(rec, recover=False):
    """True only with positive evidence; unknown/legacy records stay visible."""
    pid, identity = rec.get('pid'), rec.get('identity')
    kind = rec.get('containment')
    if kind == 'windows-job':
        name = rec.get('job_name', '')
        if os.name != 'nt' or not isinstance(name, str) or not _JOB_NAME.fullmatch(name):
            return False
        from .windows_job import WindowsJob
        job = WindowsJob.open(name)
        if job is None:
            return True
        try:
            return job.drain() if recover else job.active() == 0
        finally:
            job.close()
    if kind == 'linux-gated' and not pid:
        # The launcher cannot execute the command before durable registration.
        return os.name != 'nt'
    if os.name != 'nt' and _valid_pid(pid) and identity:
        same = _same_boot(identity)
        if same is None:
            return False  # foreign/malformed identity or unreadable boot: no evidence
        if same is False:
            return True   # well-formed different boot: the recorded group cannot exist any more
        if group_live(pid) is False:
            # The empty group is proof only if the leader read agrees: an unreadable leader is
            # never taken for a vanished one (V26, V4RC13-X03). Our leader never leaves its group: if
            # it is there and running, the two readings disagree and nothing is proved (V38).
            state, current = process_lookup(pid)
            if state == ABSENT or (state == PRESENT and (current != identity or _defunct(pid))):
                return True
            if state == UNKNOWN:
                return False
        if recover:
            state, current = process_lookup(pid)
            if state == PRESENT and current == identity:
                return _drain_group(pid, identity, grace=0)
    return False


def scan_processes(registry, active_owners=(), recover=False):
    """Return unresolved records, including owner and cwd for scoped scheduling.

    Never remove a record merely because a PID is gone on Windows. The named
    Job is the evidence for the entire tree. Legacy/unknown records are retained.
    """
    unresolved = []
    with _registry_lock:
        for path in sorted(Path(registry).glob('*.json')):
            if path in _live_markers:
                continue
            rec = {}
            try:
                rec = _retry_io(lambda: read_json(path))
                if not isinstance(rec, dict):
                    raise TypeError('the record is not an object')
                if rec.get('owner') in active_owners:
                    continue
                if _ended(rec, recover):
                    _marker_remove(path)
                    continue
                reason = f"pid={rec.get('pid') or 'not recorded'}"
            except FileNotFoundError:
                continue
            except (OSError, ValueError, KeyError, TypeError) as ex:
                reason = f'record not reconciled: {ex}'
            unresolved.append({'marker': path.name, 'owner': rec.get('owner') if isinstance(rec, dict) else None,
                               'cwd': rec.get('cwd') if isinstance(rec, dict) else None, 'reason': reason})
    return unresolved


def residual_processes(registry, active_owners=()):
    return [f"{r['marker']}: {r['owner']} {r['reason']}" for r in scan_processes(registry, active_owners)]


def confirm_ended(registry, marker, archive, who, reason):
    """Operator attestation for old/unknown records only. Archive, never erase.
    Refuse when OS evidence still shows a live group, PID or named Job.
    """
    if not isinstance(marker, str) or Path(marker).name != marker or not marker.endswith('.json') or not reason.strip():
        raise ProcessRegistryError('The name of the marker and a reason are required')
    path = Path(registry) / marker
    with _registry_lock:
        if path in _live_markers:
            raise ProcessRegistryError('The process is still in use by the coordinator')
        rec = _retry_io(lambda: read_json(path))
        if not isinstance(rec, dict):
            raise ProcessRegistryError('The record is not valid: the original file must be restored')
        if rec.get('containment') in ('windows-job', 'linux-gated') and not _ended(rec, False):
            raise ProcessRegistryError('The process is not proved to have ended: reconcile its group, do not force')
        pid = rec.get('pid')
        if isinstance(pid, int) and pid > 0 and not _ended(rec):
            from .util import pid_alive
            if pid_alive(pid) or (os.name != 'nt' and group_live(pid) is not False):
                raise ProcessRegistryError('The process or its group is still running')
        dst = Path(archive) / f'{stamp()}-{marker}'
        # Archive the original record and attestation before removing it.
        write_json(dst, {'record': rec, 'confirmed_by': who, 'reason': reason})
        _marker_remove(path)


@contextmanager
def tracked_popen(command, **kwargs):
    scope = _process_scope.get()
    marker = None
    job = None
    proc = None
    identity = None
    registered = False
    authorized = False
    gated = bool(scope) or os.name == 'nt'
    ident = uuid.uuid4().hex
    rec = {'owner': scope[1] if scope else None, 'command': str(command[0]),
           'cwd': str(kwargs.get('cwd') or Path.cwd()), 'pid': None,
           'containment': 'windows-job' if os.name == 'nt' else 'linux-gated'}
    if os.name == 'nt':
        rec['job_name'] = 'Global\\Orchestrator-' + ident
    try:
        if scope:
            marker = scope[0] / (ident + '.json')
            with _registry_lock:
                _live_markers.add(marker)
                _marker_write(marker, rec)
        if os.name == 'nt':
            from .windows_job import WindowsJob
            job = WindowsJob.create(rec['job_name'])
        null_input = kwargs.get('stdin') == subprocess.DEVNULL
        if isinstance(command, CmdCommand):
            command = [sys.executable, '-I', '-S', '-c', _CMD_RUNNER, command.raw_line()]
        if gated:
            kwargs['stdin'] = subprocess.PIPE
            launcher = str(Path(__file__).with_name('process_launcher.py').resolve())
            command = [sys.executable, '-I', '-S', launcher, 'null' if null_input else 'pipe', *command]
        proc = subprocess.Popen(command, **kwargs)
        if job:
            job.assign(proc)
            proc._orch_job = job
        elif scope:
            identity = process_identity(proc.pid)
            if identity is None:
                raise ProcessRegistryError('The identity of the process cannot be verified before it starts')
        if marker:
            rec.update(pid=proc.pid, identity=identity)
            _marker_write(marker, rec)
        registered = True
        if gated:
            # Set the flag before writing: an exception after a partial write
            # must be treated as potentially authorised, not as a pending spawn.
            authorized = True
            proc.stdin.write(b'\x01')
            proc.stdin.flush()
            if null_input:
                proc.stdin.close()
                proc.stdin = None
        yield proc
    except OSError as ex:
        if not registered:
            raise ProcessRegistryError(f'Preparing the process and its record: {ex}') from ex
        raise
    finally:
        ended = proc is None
        cleanup_error = None
        cleanup_start = time.monotonic()
        try:
            if proc is not None:
                if not authorized and gated and proc.stdin:
                    proc.stdin.close()  # EOF without permit, trusted launcher exits
                if proc.poll() is None:
                    kill_tree(proc)
                    proc.wait(timeout=5)
                if job:
                    ended = job.drain()
                elif scope:
                    ended = _drain_group(proc.pid, identity)
                else:
                    ended = True
        except (OSError, subprocess.TimeoutExpired) as ex:
            cleanup_error = ex
        finally:
            waited = time.monotonic() - cleanup_start
            if job:
                job.close()
            if marker:
                with _registry_lock:
                    try:
                        if ended:
                            _marker_remove(marker)
                    except OSError:
                        # Process has ended. Next scan can retry removing evidence;
                        # don't replace the command's successful/timeout result.
                        pass
                    finally:
                        _live_markers.discard(marker)
        if not ended:
            raise ProcessRegistryError(f'Process or group not ended: {rec.get("pid")} '
                                       f'({cleanup_error or "end not proved"}, after waiting {waited:.1f} s); '
                                       'record kept')


class CommandNotFound(OrchestratorError):
    pass


@dataclass
class ProcResult:
    returncode: int
    stdout_path: Path
    stderr_path: Path
    duration: float
    timed_out: bool = False
    cancelled: bool = False
    pid: int = 0
    stdout: str = field(default='', repr=False)
    stderr: str = field(default='', repr=False)


# --- Secrets never reach validation, git or hooks (V33, C59) -------------------
# `env.set` applies to every child process, including validation, which runs code written by the
# agents. Names that look like secrets are refused by validate() (config.py); here, as a second
# line of defence, they are removed from the environment of every process that is not an agent.
_SECRET_NAME = re.compile(r'(?:^|_)(?:API_KEY|KEY|TOKEN|SECRET|PASSWORD)$', re.IGNORECASE)
_env_warned = set()
_env_warned_lock = threading.Lock()


def secret_like_name(name):
    """True if an environment variable name looks like a secret (``*_KEY``, ``*_TOKEN``, ``*_SECRET``,
    ``*_PASSWORD``, ``*_API_KEY``; any case)."""
    return isinstance(name, str) and bool(_SECRET_NAME.search(name))


def _env_warning(name, reason, warn=None):
    """One WARN per name and reason in the engine log; the value is never written."""
    message = (f'The variable {name} from env.set was not given to a process that must not receive it: '
               f'{reason}. Secrets go in env.agent_private, never in env.set.')
    if warn is not None:
        warn(message)
        return
    key = (name.upper(), reason)
    with _env_warned_lock:
        if key in _env_warned:
            return
        _env_warned.add(key)
    try:
        from .eventlog import _LOGS
        logs = list(_LOGS)
    except Exception:  # noqa: BLE001 - a warning must never stop a child process
        logs = []
    for log in logs:
        try:
            # Existing activity event (ui/activity.CATALOG): "Please check the new settings."
            log.warn('ENV', message, event='config_reload_warning', variable=name)
        except Exception:  # noqa: BLE001
            pass


def build_env(env_cfg, agent_id=None, extra=None, warn=None):
    """Ambiente dei processi figli: rimuove prefissi e nomi configurati, variabili private agli agenti.

    Senza ``agent_id`` (validazione, git, hook) nessuna variabile di ``env.agent_private`` e nessun
    nome di ``env.set`` che sembri un segreto (V33): il nome viene tolto dall'ambiente con un WARN."""
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env['CI'] = '1'
    env['NO_COLOR'] = '1'
    for key in list(env):
        if key.upper().startswith('ORCH_'):
            env.pop(key, None)  # variabili dell'orchestratore (es. ORCH_KEY_DIR) mai ai processi figli
    prefixes = tuple(p.upper() for p in env_cfg.get('remove_prefixes', []))
    removed = {n.upper() for n in env_cfg.get('remove', [])}
    private = {k.upper(): set(v) for k, v in (env_cfg.get('agent_private') or {}).items()}
    for key in list(env):
        ku = key.upper()
        if (prefixes and ku.startswith(prefixes)) or ku in removed:
            env.pop(key, None)
        elif ku in private and agent_id not in private[ku]:
            env.pop(key, None)
    def drop(name):
        for key in [key for key in env if key.upper() == name.upper()]:
            env.pop(key, None)

    def denied(name):
        return name.upper() in private and agent_id not in private[name.upper()]

    for k, ref in (env_cfg.get('set') or {}).items():
        source = ref[1:] if isinstance(ref, str) and ref.startswith('$') else None
        if agent_id is None and isinstance(k, str) and (secret_like_name(k) or secret_like_name(source)):
            # Defence in depth (V33): even if validate() was bypassed, no secret-like name reaches
            # validation, git or hooks, not even when it is already in the engine environment.
            drop(k)
            _env_warning(k, 'its name looks like a secret', warn)
            continue
        if isinstance(k, str) and (denied(k) or (source is not None and denied(source))):
            # env.set must not hand a variable of env.agent_private to a process not listed for it.
            drop(k)
            _env_warning(k, 'it is reserved to some agents in env.agent_private', warn)
            continue
        # Solo riferimenti: "$NOME" copia il valore di un'altra variabile, mai valori in chiaro.
        if source is not None and source in os.environ:
            env[k] = os.environ[source]
    for k, v in (extra or {}).items():
        env[k] = v
    return env


# --- Windows .cmd/.bat programs (V31, V4UX-23) --------------------------------
# cmd.exe does not read quotes like other programs: a backslash does not protect a quote, and everything
# outside quotes can be an operator (& | < > ^). The text is also read twice, by "cmd /c" and by the %* of
# the .cmd file. So a quote is written as two quotes: cmd.exe stays inside the quoted text at every
# reading, and the final program reads one quote.
CMD_LINE_LIMIT = 8191
_CMD_PLAIN = re.compile(r'[A-Za-z0-9#$*+\-./:?@\\_]+')
# Runs its only argument as the exact command line: a list would be quoted again, with backslashes.
_CMD_RUNNER = 'import subprocess,sys;sys.exit(subprocess.call(sys.argv[1],stdin=0,stdout=1,stderr=2))'


class CmdCommand(list):
    """Command for a .cmd/.bat program: its last item is a line already written for cmd.exe."""

    def raw_line(self):
        # /s: cmd.exe removes exactly the outer quotes. /e:on is needed by the "%" rule of cmd_quote;
        # /v:off keeps "!" a normal character.
        return 'cmd.exe /e:on /v:off /d /s /c "' + self[-1] + '"'


def cmd_quote(arg, force=False):
    """One argument for a .cmd/.bat program, so that the program receives exactly ``arg``."""
    arg = str(arg)
    if any(c in arg for c in '\r\n\0'):
        raise OrchestratorError('This program is a .cmd file: Windows cannot pass it an argument with more '
                                'than one line.')
    if not force and _CMD_PLAIN.fullmatch(arg):
        return arg
    # Backslashes count only before a quote, also the closing one: there they are doubled.
    text = re.sub(r'(\\*)"', r'\1\1""', arg)
    text += '\\' * (len(text) - len(text.rstrip('\\')))
    # "%%cd:~,%" is a "%" followed by an empty text: %NAME% is never replaced by a variable.
    return '"' + text.replace('%', '%%cd:~,%') + '"'


def cmd_command(command):
    line = ' '.join([cmd_quote(command[0], force=True), *(cmd_quote(a) for a in command[1:])])
    result = CmdCommand(['cmd.exe', '/d', '/c', line])
    if len(result.raw_line()) > CMD_LINE_LIMIT:
        raise OrchestratorError(f'The command for {Path(command[0]).name} is too long for Windows '
                                f'(more than {CMD_LINE_LIMIT} characters).')
    return result


def resolve_command(args):
    exe = shutil.which(args[0])
    if not exe:
        raise CommandNotFound(f'Program not found: {args[0]}. Check that it is installed and in the command list (PATH).')
    command = [exe, *args[1:]]
    if os.name == 'nt' and Path(exe).suffix.lower() in ('.cmd', '.bat'):
        command = cmd_command(command)
    return command


def kill_tree(proc):
    job = getattr(proc, '_orch_job', None)
    if job is not None:
        job.terminate()
        return
    if os.name == 'nt':
        if proc.poll() is None:
            # Only fallback for a gated launcher which has not received permit.
            proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            if proc.poll() is None:
                proc.kill()


LOG_ID = 8           # characters of the random part of a log name
LOG_LABEL = 32       # longest label in a log name
LOG_NAME_MAX = 22 + 1 + LOG_ID + 1 + LOG_LABEL + len('.stderr.log')


def unique_dir(parent, name):
    """Create a new folder ``parent / name(id)`` with a short random id (V31, V4UX-24) and return it.

    Short ids keep Windows paths under 260 characters; the folder is created exclusively, so a taken
    name gets a new id and is never shared with another job."""
    parent = Path(parent)
    parent.mkdir(parents=True, exist_ok=True)
    while True:
        path = parent / name(uuid.uuid4().hex[:LOG_ID])
        try:
            path.mkdir()
            return path
        except FileExistsError:
            continue


def _open_logs(log_dir, label):
    """Create the two log files of one command, with a name that no other command uses.

    Names are short (V31, V4UX-24): Windows may allow only 260 characters for the whole path. The short
    random part is enough because the files are created exclusively: a taken name is never reused."""
    while True:
        out_path = log_dir / f'{stamp()}-{uuid.uuid4().hex[:LOG_ID]}-{label[:LOG_LABEL]}.log'
        err_path = out_path.with_name(out_path.stem + '.stderr.log')
        try:
            out = open(out_path, 'xb')
        except FileExistsError:
            continue
        try:
            return out_path, err_path, out, open(err_path, 'xb')
        except FileExistsError:
            out.close()
            out_path.unlink()
        except BaseException:
            out.close()
            raise


def run_process(args, cwd, log_dir, label, *, stdin_text=None, timeout=900, env=None,
                cancel=None, on_start=None, keep_output=True):
    """Esegue un comando. Non solleva per exit code: il chiamante classifica il risultato."""
    scope = _process_scope.get()
    if cancel is None and scope:
        cancel = scope[2]
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    command = resolve_command(args)
    flags = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    # Several Git calls share _integration/_reports log directories. A
    # timestamp is not an identifier (especially on Windows). Never reuse
    # another command's output, even when both clocks return the same tick.
    out_path, err_path, out_file, err_file = _open_logs(log_dir, label)
    start = time.monotonic()
    timed_out = cancelled = False
    if cancel is not None and cancel.is_set():
        out_file.close()
        err_file.close()
        return ProcResult(-1, out_path, err_path, 0, cancelled=True)
    with out_file as out, err_file as err, tracked_popen(
            command, cwd=str(cwd), stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=out, stderr=err, env=env, **flags) as proc:
        if on_start:
            try:
                on_start(proc.pid)
            except Exception:
                pass
        data = stdin_text.encode('utf-8') if stdin_text is not None else None
        deadline = start + timeout if timeout else None
        first = True
        while True:
            try:
                remaining = deadline - time.monotonic() if deadline is not None else 1.0
                proc.communicate(data if first else None, timeout=max(0.001, min(1.0, remaining)))
                break
            except subprocess.TimeoutExpired:
                first = False
                if cancel is not None and cancel.is_set():
                    cancelled = True
                elif deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                if cancelled or timed_out:
                    kill_tree(proc)
                    proc.wait()
                    break
            except KeyboardInterrupt:
                kill_tree(proc)
                proc.wait()
                raise
            except (BrokenPipeError, ValueError):
                # stdin chiuso dal figlio: si continua ad attendere senza reinviare dati
                first = False
                data = None
    if cancel is not None and cancel.is_set():
        cancelled = True
    result = ProcResult(proc.returncode if proc.returncode is not None else -1, out_path, err_path,
                        time.monotonic() - start, timed_out, cancelled, proc.pid)
    if keep_output:
        result.stdout = out_path.read_text(encoding='utf-8', errors='replace')
        result.stderr = err_path.read_text(encoding='utf-8', errors='replace')
    return result
