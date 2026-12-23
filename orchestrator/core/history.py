"""Session history of an instance (V10A): ``history.jsonl`` (machine) and ``history.log`` (readable).

One JSON object per line in ``<instance>/history.jsonl``::

    {"v": 1, "ts": "2026-12-21T14:04:05Z", "session": "S-20261221-140405-3f2a", "kind": "command",
     "data": {"argv": ["start", "--autonomy", "balanced"]}}

``history.jsonl`` is the only source of truth for "the last session" (``--resume``). ``history.log`` has
the same events as plain English lines in local time, in the ``activity.log`` format (same levels, so the
same colours). Each line is written with a single append under a lock shared by all processes, then
flushed to disk; a reader can keep the files open meanwhile (also on Windows). A truncated or corrupt line
is skipped when reading and reported. Secrets, tokens and environment variables are never written; paths
in the user's home folder are written with ``~``.

This module has no user interface and does not change the engine: the CLI, the menu and ``--resume``
use it (V10). Times in the files are UTC; ``tz`` only affects readable text.
"""
import json
import os
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from ..ui.activity import local_time
from ..ui.term import colorize
from .eventlog import _secret_values, redact
from .util import ProcessLock, is_locked, iso, stamp

FORMAT_VERSION = 1
JSONL_NAME = 'history.jsonl'
LOG_NAME = 'history.log'
LOCK_NAME = '.history.lock'
ARCHIVE_PREFIX = 'history-'
MAX_BYTES = 10 * 1024 * 1024        # same defaults as the engine logs (``logging`` in project.json)
KEEP_ARCHIVES = None
MAX_TEXT = 2000                     # longest text kept for one value
MAX_PHRASE_VALUE = 200              # longest value shown in a readable line
LOCK_WAIT_SECONDS = 10.0            # a writer holds the lock for one append: waiting long means a hung disk

OUTCOMES = {
    'stopped': ('OK', 'ended normally'),
    'crash': ('ERROR', 'ended unexpectedly (the program stopped without closing the session)'),
    'power_off': ('WARN', 'ended unexpectedly: the computer was turned off or restarted'),
    'unexpected': ('ERROR', 'ended unexpectedly'),
    'error': ('ERROR', 'ended with an error'),
}
BOOT_TOLERANCE_SECONDS = 120        # boot time estimates move a little between readings

# Names whose value is a secret: options, settings, variables (``api_key``, ``AWS_SECRET_ACCESS_KEY``, ...).
SENSITIVE_KEY = re.compile(
    r'(?i)(token|secret|passw|passphrase|credential|cookie|authorization|^auth$|[_.-](?:auth|pass|pwd)$|^pwd$|'
    r'(?:api|access|private|ssh|signing|encryption|master)[_.-]?key|(?:^|[_.-])keys?$|(?-i:[a-z0-9]Keys?$))')
# Options also count when "key" is a word in the middle (``--key-file``).
SENSITIVE_FLAG = re.compile(r'(?i)^-+(?:pass|(?:[\w.-]*[_.-])?keys?(?:[_.-][\w.-]*)?)$')
# Amounts of tokens (``max_tokens: 4000``) are not secrets.
TOKEN_AMOUNT = re.compile(r'(?i)^(?=.*tokens?)(?=.*(?:^|[_.-])(?:max|min|limit|count|budget|total|used|input|'
                          r'output|num|per)(?:[_.-]|$))')
AMOUNT = re.compile(r'^\d[\d_.,]*$')
ENVIRONMENT_KEYS = {'env', 'environ', 'environment', 'variables', 'env_vars'}
# "name=value", "name: value", '"name": "value"' and "--name value" inside a text.
_NAMED = re.compile(r'(?<![\w.\-])([\w.\-]+)(?:(\\?["\']?)[ \t]*([=:])[ \t]*|[ \t]+)')
_QUOTED = r'"(?:\\.|[^"\\])*(?:"|$)|' r"'(?:\\.|[^'\\])*(?:'|$)"
_NAMED_VALUE = re.compile(_QUOTED + r'|\S+', re.DOTALL)
_HEADER_VALUE = re.compile(_QUOTED + r'|[^\r\n]+', re.DOTALL)       # "Authorization: Basic abc", "Cookie: a=b; c=d"
_OPTION = re.compile(r'-[\w.\-]+')
_WHOLE_ARG =re.compile(r'^([\w.\-]+)=(.+)$', re.DOTALL)
_URL_LOGIN = re.compile(r'(?i)(?<![a-z0-9+.\-])([a-z][a-z0-9+.\-]*://)([^\s/?#]*)@')
_ANSI = re.compile(r'(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]')
_warned = set()


# --- small helpers -----------------------------------------------------------------------------

def _now(clock):
    if clock is None:
        return time.time()
    if hasattr(clock, 'now'):
        return clock.now()
    return clock()


def _paths(instance):
    instance = Path(instance)
    return instance / JSONL_NAME, instance / LOG_NAME, instance / LOCK_NAME, instance / 'logs' / 'archive'


def _warn(message):
    """One warning per message on stderr: history must never stop a command."""
    if message in _warned:
        return
    _warned.add(message)
    try:
        print(message, file=sys.stderr, flush=True)
    except Exception:
        pass


def _warn_not_written(error):
    _warn(f'Could not write the history ({error}). Check the free disk space and the folder permissions. '
          'Work continues normally.')


def _clean_text(text):
    text = _ANSI.sub('', text)
    return ' '.join(''.join(c if c.isprintable() else ' ' for c in text).split())


def _short(value, limit=MAX_PHRASE_VALUE):
    text = _clean_text(str(value))
    return text if len(text) <= limit else text[:limit - 1] + '…'


# --- privacy -----------------------------------------------------------------------------------

def _home_pattern(home):
    if home is None:
        try:
            home = Path.home()
        except (RuntimeError, KeyError):
            return None
    text = str(home).rstrip('/\\')
    if len(text) < 2:               # "/" as home: nothing sensible to shorten
        return None
    windows = '\\' in text or re.match(r'^[A-Za-z]:', text)
    if windows:
        # Either separator, any case (Windows paths are not case sensitive).
        parts = [re.escape(p) for p in re.split(r'[\\/]', text)]
        body = r'[\\/]'.join(parts)
        flags = re.IGNORECASE
    else:
        body, flags = re.escape(text), 0
    # Whole path components only: not inside a longer path (/data/srv/x) or a longer name (/srv/x2).
    # Also after "file://" and glued to a one-letter option (-C/srv/x).
    before = (r'(?:(?<![\w.\\/-])|(?<=[Ff][Ii][Ll][Ee]://)|(?<=[Ff][Ii][Ll][Ee]:///)|'
              r'(?<=^-[A-Za-z])|(?<=[\s"\']-[A-Za-z]))')
    after = r'(?=[\\/]|$|[\s"\'),;:\]!?>|&]|\.+(?:$|[\s"\'),;:\]]))'
    return re.compile(before + body + after, flags)


def _is_secret(name, value, option=False):
    """Whether ``value``, given to something called ``name``, must not be recorded."""
    if value is None or value == '' or isinstance(value, bool):
        return False
    if not (SENSITIVE_KEY.search(name.lstrip('-')) or (option and SENSITIVE_FLAG.match(name))):
        return False
    return not (TOKEN_AMOUNT.search(name.lstrip('-')) and AMOUNT.match(str(value)))


def _mask_login(match):
    scheme, login = match.groups()
    if ':' not in login and scheme.lower() not in ('http://', 'https://'):
        return match.group(0)                   # ssh login with a user name only, no password
    return f'{scheme}***@'                      # all of it: a token can be in the user name


def _mask_named(text):
    out, done, pos = [], 0, 0
    while True:
        m = _NAMED.search(text, pos)
        if m is None:
            break
        pos = m.end()
        name, quote, sign = m.groups()
        option = name.startswith('-')
        if sign is None and not option:
            continue                            # plain words
        if sign == ':' and not quote and name.lower() in ('key', 'keys'):
            continue                            # "The key: ..." in a sentence
        header = sign and name.lower().endswith(('authorization', 'cookie'))
        value = (_HEADER_VALUE if header else _NAMED_VALUE).match(text, pos)
        if value and _is_secret(name, value.group(0), option):
            out.append(text[done:pos] + '***')
            done = pos = value.end()
    return ''.join(out) + text[done:]


def _safe_text(text, pattern):
    for secret in _secret_values():             # first: they may contain spaces or quotes
        text = text.replace(secret, '***')
    text = redact(_mask_named(_URL_LOGIN.sub(_mask_login, text)))
    return pattern.sub('~', text) if pattern else text


def sanitize(value, home=None, _pattern=None):
    """A copy of ``value`` safe to keep: no secrets, no environment, home folder as ``~``."""
    pattern = _pattern if _pattern is not None else _home_pattern(home)
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            k = str(k)
            if k.lower() in ENVIRONMENT_KEYS:
                continue                        # environment variables are never recorded
            out[_safe_text(k, pattern)] = '***' if _is_secret(k, v) else sanitize(v, _pattern=pattern or False)
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(value) if not isinstance(value, (set, frozenset)) else sorted(value, key=str)
        out, mask_next = [], None
        for item in items:
            name = item if isinstance(item, str) and _OPTION.fullmatch(item) else None
            name = name if name and _is_secret(name, 'x', option=True) else None
            if mask_next and _is_secret(mask_next, item, option=True):
                out.append('***')               # also when it starts with "-": it can be the secret
                mask_next = name
                continue
            mask_next = name
            whole = _WHOLE_ARG.match(item) if isinstance(item, str) else None
            if whole and _is_secret(whole.group(1), whole.group(2), option=True):
                out.append(f'{whole.group(1)}=***')     # one argument: the value can contain spaces
                continue
            out.append(sanitize(item, _pattern=pattern or False))
        return out
    if isinstance(value, Path):
        value = str(value)
    if isinstance(value, str):
        text = _safe_text(value, pattern)
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT - 1] + '…'
        return text
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return sanitize(str(value), _pattern=pattern or False)


# --- boot time (to tell a crash from a computer turned off) ------------------------------------

def boot_time():
    """When this computer last started (epoch seconds), or None if unknown."""
    try:
        if sys.platform.startswith('linux'):
            with open('/proc/stat', encoding='ascii') as f:
                for line in f:
                    if line.startswith('btime '):
                        return float(line.split()[1])
        elif sys.platform == 'darwin':
            import ctypes
            import ctypes.util

            class TimeVal(ctypes.Structure):
                _fields_ = [('sec', ctypes.c_long), ('usec', ctypes.c_int32)]

            libc = ctypes.CDLL(ctypes.util.find_library('c'), use_errno=True)
            tv, size = TimeVal(), ctypes.c_size_t(ctypes.sizeof(TimeVal))
            if libc.sysctlbyname(b'kern.boottime', ctypes.byref(tv), ctypes.byref(size), None, 0) == 0:
                return tv.sec + tv.usec / 1e6
        elif sys.platform == 'win32':
            import ctypes
            kernel32 = ctypes.WinDLL('kernel32')
            kernel32.GetTickCount64.restype = ctypes.c_ulonglong
            return time.time() - kernel32.GetTickCount64() / 1000.0
    except Exception:
        return None
    return None


def _boot(boot):
    if boot is None:
        return boot_time()
    return boot() if callable(boot) else boot


# --- writing -----------------------------------------------------------------------------------

def _limits(instance, max_bytes, keep_archives):
    if max_bytes is not None and keep_archives is not None:
        return max_bytes, keep_archives
    logging_cfg = {}
    try:
        with open(Path(instance) / 'project.json', encoding='utf-8') as f:
            logging_cfg = (json.load(f).get('logging') or {})
    except (OSError, ValueError, AttributeError):
        pass
    if not isinstance(logging_cfg, dict):
        logging_cfg = {}
    if max_bytes is None:
        max_bytes = logging_cfg.get('max_bytes', MAX_BYTES)
    if keep_archives is None:
        keep_archives = logging_cfg.get('keep_archives', KEEP_ARCHIVES)
    max_bytes = max_bytes if type(max_bytes) is int and max_bytes > 0 else (0 if max_bytes == 0 else MAX_BYTES)
    keep_archives = keep_archives if type(keep_archives) is int and keep_archives > 0 else None
    return max_bytes, keep_archives


def _size(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def _rotate_if_needed(instance, now, max_bytes, keep_archives):
    """Move full files to the archive folder; a file that cannot be moved now is left for a later write.

    ``history.jsonl`` is moved only when it is full itself, and ``history.log`` goes with it. If another
    program keeps one of them open (Windows refuses to move it), only that file waits."""
    jsonl, log, _, archive = _paths(instance)
    if not max_bytes:
        return
    jsonl_full, log_full = _size(jsonl) >= max_bytes, _size(log) >= max_bytes
    if not (jsonl_full or log_full):
        return
    archive.mkdir(parents=True, exist_ok=True)
    tag = stamp(now)
    n = 0
    while any((archive / f'{ARCHIVE_PREFIX}{tag}{suffix}').exists() for suffix in ('.jsonl', '.log')):
        n += 1
        tag = f'{stamp(now)}-{n}'

    def move(path, suffix):
        try:
            os.replace(path, archive / f'{ARCHIVE_PREFIX}{tag}{suffix}')
            return True
        except OSError:
            return False
    jsonl_moved = jsonl_full and move(jsonl, '.jsonl')
    if log_full or (jsonl_moved and _size(log)):
        move(log, '.log')
    if keep_archives:
        for suffix in ('.jsonl', '.log'):
            for old in _archives(instance, suffix)[:-keep_archives]:
                try:
                    old.unlink(missing_ok=True)
                except OSError:
                    pass                        # open in another program: removed at a later rotation


def _append(path, data):
    """Append ``data`` (one or more whole lines) with a single write, then flush it to disk.

    If the file ends with a truncated line (a crash in the middle of a write), a newline is added
    first so that the new line stays readable."""
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags)
    try:
        size = os.fstat(fd).st_size
        if size:
            os.lseek(fd, size - 1, os.SEEK_SET)
            if os.read(fd, 1) != b'\n':
                data = b'\n' + data
        while data:
            count = os.write(fd, data)
            if not count:
                raise OSError('No bytes written')
            data = data[count:]
        try:
            os.fsync(fd)
        except OSError:
            pass                # some file systems (network drives) do not support it
    finally:
        os.close(fd)


def _write_entries(instance, entries, now, tz, max_bytes=None, keep_archives=None):
    """Write entries already under the history lock."""
    jsonl, log, _, _ = _paths(instance)
    max_bytes, keep_archives = _limits(instance, max_bytes, keep_archives)
    try:
        _rotate_if_needed(instance, now, max_bytes, keep_archives)
    except OSError:
        pass        # rotate on a later write, write anyway
    # ``backslashreplace``: a name that is not valid UTF-8 (Linux) becomes a JSON escape, read back unchanged.
    _append(jsonl, b''.join((json.dumps(e, ensure_ascii=False, separators=(', ', ': ')) + '\n')
                            .encode('utf-8', 'backslashreplace') for e in entries))
    try:
        text = ''.join(format_entry(e, tz)[1] + '\n' for e in entries)
        _append(log, text.encode('utf-8', 'backslashreplace'))
    except Exception:
        _warn('Could not write history.log. The history is still saved in history.jsonl.')


def _locked_write(instance, fn):
    """Run ``fn`` holding the history lock, shared by every process (msvcrt on Windows, fcntl elsewhere)."""
    _, _, lock_path, _ = _paths(instance)
    Path(instance).mkdir(parents=True, exist_ok=True)
    lock = ProcessLock(lock_path)
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while not lock.try_acquire():
        if time.monotonic() >= deadline:
            raise OSError('the history is busy')
        time.sleep(0.01)
    try:
        return fn()
    finally:
        lock.release()


def _entry(now, session, kind, data):
    entry = {'v': FORMAT_VERSION, 'ts': iso(now), 'session': session, 'kind': kind}
    if data:
        entry['data'] = data
    return entry


def _new_session_id(now, known):
    base = datetime.fromtimestamp(now, timezone.utc).strftime('S-%Y%m%d-%H%M%S-')
    while True:
        candidate = base + secrets.token_hex(2)
        if candidate not in known:
            return candidate


def open_session(instance, options=None, clock=None, *, tz=None, home=None, command=None,
                 boot=None, max_bytes=None, keep_archives=None):
    """Start a session and return its id (``S-YYYYMMDD-HHMMSS-xxxx``, UTC).

    ``options`` are the session options to apply again with ``--resume`` (autonomy, number of coders,
    log window, ...). ``command`` is the command line that started the session (without ``ork``).
    The id is returned even if the history cannot be written (a warning is shown)."""
    now = _now(clock)
    pattern = _home_pattern(home)
    data = {'options': sanitize(dict(options or {}), _pattern=pattern or False),
            'instance': sanitize(str(Path(instance)), _pattern=pattern or False),
            'pid': os.getpid()}
    if command is not None:
        data['argv'] = sanitize(list(command) if not isinstance(command, str) else [command],
                                _pattern=pattern or False)
    started_boot = _boot(boot)
    if started_boot is not None:
        data['boot'] = round(float(started_boot), 3)
    holder = {}

    def write():
        known = {e.get('session') for e in _read_all(instance)[0]}
        holder['id'] = _new_session_id(now, known)
        _write_entries(instance, [_entry(now, holder['id'], 'session_open', data)], now, tz,
                       max_bytes, keep_archives)
    try:
        _locked_write(instance, write)
    except Exception as ex:
        _warn_not_written(ex)
    return holder.get('id') or _new_session_id(now, set())


def record(instance, session, kind, *, clock=None, tz=None, home=None, max_bytes=None,
           keep_archives=None, **fields):
    """Record one user action in ``session`` (``None`` outside a session).

    Usual kinds: ``command`` (``argv=[...]``), ``settings`` (``changes={name: [old, new]}``),
    ``task_added`` (``task=``, ``title=``), ``answer`` (``question=``, ``text=``), ``approval``
    (``task=``, ``stage=``, ``approved=``). Any other kind is kept and shown in a generic way.
    Returns the written entry, or None if it could not be written (a warning is shown)."""
    if not isinstance(kind, str) or not kind:
        raise ValueError('kind must be a non-empty string')
    if kind in ('session_open', 'session_close'):
        raise ValueError('use open_session / close_session for sessions')
    now = _now(clock)
    entry = _entry(now, session, kind, sanitize(fields, home))
    try:
        _locked_write(instance, lambda: _write_entries(instance, [entry], now, tz, max_bytes, keep_archives))
    except Exception as ex:
        _warn_not_written(ex)
        return None
    return entry


def close_session(instance, session, outcome='stopped', summary=None, *, clock=None, tz=None, home=None,
                  max_bytes=None, keep_archives=None):
    """Close ``session`` with ``outcome`` (see ``OUTCOMES``) and a summary, for example
    ``{'finished': 3, 'blocked': 1, 'questions': 2, 'approvals': 0}`` (numbers or lists of ids).

    Returns True if the session was closed now, False if it was already closed or is unknown."""
    if outcome not in OUTCOMES:
        raise ValueError(f'unknown outcome {outcome!r}; use one of {", ".join(OUTCOMES)}')
    now = _now(clock)
    data = {'outcome': outcome, 'summary': sanitize(dict(summary or {}), home)}

    def write():
        state = _sessions(_read_all(instance)[0]).get(session)
        if state is None or not state['open']:
            return False
        data['started'] = state['started']
        _write_entries(instance, [_entry(now, session, 'session_close', data)], now, tz, max_bytes,
                       keep_archives)
        return True
    try:
        return bool(_locked_write(instance, write))
    except Exception as ex:
        _warn_not_written(ex)
        return False


def _engine_running(instance):
    instance = Path(instance)
    for name in ('instance.lock', 'supervisor.lock'):
        path = instance / name
        if path.exists() and is_locked(path):
            return True
    return False


def detect_unclean(instance, clock=None, *, engine_running=None, boot=None, mark=True, tz=None,
                   max_bytes=None, keep_archives=None):
    """Sessions left open by a crash or a computer turned off, oldest first.

    The most recent open session is still in use (not reported) while the engine runs
    (``engine_running(instance)``, by default: the engine lock is held). Each other open session gets
    the outcome ``power_off`` if the computer started again since the session began, ``crash`` if it
    did not, ``unexpected`` if this cannot be known. With ``mark`` (default) the session is closed in
    the history with that outcome, so it is reported only once, even by two processes at once. If the
    history cannot be written (a warning is shown) the sessions are returned anyway, and reported again
    next time."""
    running = _engine_running if engine_running is None else engine_running
    now = _now(clock)
    found = []

    def work(mark):
        found.clear()
        sessions = list(_sessions(_read_all(instance)[0]).values())
        open_ones = [s for s in sessions if s['open']]
        if open_ones and running(instance):
            open_ones = open_ones[:-1]
        current_boot = _boot(boot) if open_ones else None
        entries = []
        for s in open_ones:
            started_boot = s.get('boot')
            if current_boot is None or not isinstance(started_boot, (int, float)):
                outcome = 'unexpected'
            elif abs(current_boot - started_boot) > BOOT_TOLERANCE_SECONDS:
                outcome = 'power_off'
            else:
                outcome = 'crash'
            s.update(open=False, outcome=outcome, detected=True, ended=s['last_seen'])
            found.append(s)
            entries.append(_entry(now, s['id'], 'session_close',
                                  {'outcome': outcome, 'detected': True, 'last_seen': s['last_seen'],
                                   'started': s['started'], 'summary': {}}))
        if mark and entries:
            _write_entries(instance, entries, now, tz, max_bytes, keep_archives)
    try:
        if mark:
            _locked_write(instance, lambda: work(True))
        else:
            work(False)
    except Exception as ex:
        _warn_not_written(ex) if mark else _warn(f'Could not read the history ({ex}). Work continues normally.')
        if mark and not found:                  # it stopped before looking (for example the lock is busy)
            try:
                work(False)
            except Exception:
                pass
    return found


# --- reading -----------------------------------------------------------------------------------

def _archive_order(path):
    """By time, then by number: ``X``, ``X-1``, ``X-2``, ..., ``X-10``."""
    tag, _, number = path.stem[len(ARCHIVE_PREFIX):].partition('-')
    return tag, int(number) if number.isdecimal() else 0, path.name


def _archives(instance, suffix='.jsonl'):
    _, _, _, archive = _paths(instance)
    try:
        return sorted(archive.glob(f'{ARCHIVE_PREFIX}*{suffix}'), key=_archive_order)
    except OSError:
        return []


def _read_file(path, warnings):
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except FileNotFoundError:
        return []
    except OSError as ex:
        warnings.append({'file': path.name, 'line': None, 'tail': False, 'reason': str(ex)})
        return []
    entries = []
    lines = raw.split(b'\n')
    last = len(lines) - 1
    for number, line in enumerate(lines, 1):
        is_tail = number - 1 == last
        if number == 1 and line.startswith(b'\xef\xbb\xbf'):
            line = line[3:]                     # a byte order mark added by an editor
        line = line.rstrip(b'\r').strip()
        if not line:
            continue
        try:
            entry = json.loads(line.decode('utf-8'))
            if not isinstance(entry, dict) or not isinstance(entry.get('kind'), str):
                raise ValueError('not a history entry')
        except ValueError:
            # Last line without its newline: a write cut short (crash, computer turned off).
            tail = is_tail or all(not x.strip() for x in lines[number:])
            warnings.append({'file': path.name, 'line': number, 'tail': tail,
                             'reason': 'truncated' if tail else 'unreadable'})
            continue
        if not isinstance(entry.get('data'), dict):
            entry['data'] = {}
        entries.append(entry)
    return entries


def _read_all(instance):
    jsonl, _, _, _ = _paths(instance)
    for _ in range(5):
        warnings, entries = [], []
        archives = _archives(instance)
        for path in (*archives, jsonl):
            entries.extend(_read_file(path, warnings))
        if _archives(instance) == archives:
            break                               # else: a rotation moved a file meanwhile, read again
    return entries, warnings


def read_entries(instance):
    """All readable entries, oldest first, and the problems found: ``(entries, warnings)``."""
    return _read_all(instance)


def _outcome(value):
    return value if isinstance(value, str) and value in OUTCOMES else 'unexpected'


def _sessions(entries):
    """Sessions by id, in the order they appear. Entries without a session are left out."""
    sessions = {}
    for e in entries:
        sid = e.get('session')
        if not isinstance(sid, str) or not sid:
            continue
        data = e.get('data') or {}
        s = sessions.get(sid)
        if s is None:
            s = sessions[sid] = {'id': sid, 'started': None, 'ended': None, 'open': True, 'outcome': None,
                                 'detected': False, 'options': {}, 'summary': {}, 'instance': None,
                                 'argv': None, 'boot': None, 'last_seen': e.get('ts'), 'events': []}
        s['events'].append(e)
        kind = e['kind']
        if kind == 'session_open':
            if s['started'] is None:
                s['started'] = e.get('ts')
            s['options'] = data.get('options') if isinstance(data.get('options'), dict) else {}
            s['instance'] = data.get('instance')
            s['argv'] = data.get('argv')
            s['boot'] = data.get('boot')
        if kind == 'session_close':
            if s['open']:                       # the first close wins (a duplicate changes nothing)
                s['open'] = False
                s['outcome'] = _outcome(data.get('outcome'))
                s['detected'] = bool(data.get('detected'))
                s['ended'] = data.get('last_seen') if s['detected'] and data.get('last_seen') else e.get('ts')
                s['summary'] = data.get('summary') if isinstance(data.get('summary'), dict) else {}
        elif s['open']:
            s['last_seen'] = e.get('ts') or s['last_seen']
        if s['started'] is None:
            s['started'] = e.get('ts')          # its opening line was lost (rotation or damage)
    return sessions


def last_session(instance):
    """The most recent session, or None: ``{'id', 'started', 'ended', 'open', 'outcome', 'detected',
    'options', 'summary', 'instance', 'argv', 'last_seen', 'events'}``. ``options`` are the ones to apply
    again for ``--resume``; paths in them use ``~`` for the home folder (``Path.expanduser``)."""
    sessions = _sessions(_read_all(instance)[0])
    real = [s for s in sessions.values() if any(e['kind'] == 'session_open' for e in s['events'])]
    pool = real or list(sessions.values())
    return pool[-1] if pool else None


@dataclass
class QueryResult:
    """``groups``: sessions (dicts as in ``last_session``) and runs of actions done outside a session
    (``id`` None), oldest first, each with only the matching ``events``. ``warnings``: lines skipped."""
    groups: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def sessions(self):
        return [g for g in self.groups if g['id'] is not None]


def _since_epoch(since, tz):
    if since is None:
        return None
    if isinstance(since, str):
        try:
            since = date.fromisoformat(since.strip())
        except ValueError:
            raise ValueError(f'Use a date like 2026-12-21 (not "{since}").') from None
    if isinstance(since, datetime):
        moment = since if since.tzinfo else since.replace(tzinfo=tz) if tz else since.astimezone()
    elif isinstance(since, date):
        moment = datetime(since.year, since.month, since.day)
        moment = moment.replace(tzinfo=tz) if tz else moment.astimezone()
    else:
        raise ValueError('since must be a date like 2026-12-21')
    return moment.timestamp()


def _epoch(ts):
    try:
        value = datetime.fromisoformat(str(ts).replace('Z', '+00:00'))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def query(instance, session=None, last=None, since=None, grep=None, *, tz=None):
    """Filtered history for ``ork history``.

    ``session``: one session id (case does not matter); ``last``: only the last N sessions;
    ``since``: date (``YYYY-MM-DD``, local day of ``tz``) from which events are kept; ``grep``: text
    searched (case does not matter) in each readable line and recorded value. A filtered session keeps
    its opening and closing information."""
    entries, warnings = _read_all(instance)
    start = _since_epoch(since, tz)
    needle = grep.casefold() if grep else None
    if last is not None and (type(last) is not int or last < 0):
        raise ValueError('last must be a whole number, 0 or more')
    full = _sessions(entries)
    groups, loose, by_id = [], None, {}
    for e in entries:
        sid = e.get('session')
        if isinstance(sid, str) and sid:
            loose = None
            target = by_id.get(sid)
            if target is None:
                target = by_id[sid] = dict(full[sid], events=[])
                groups.append(target)
        else:
            if loose is None:
                loose = {'id': None, 'started': e.get('ts'), 'ended': None, 'open': False, 'outcome': None,
                         'detected': False, 'options': {}, 'summary': {}, 'events': []}
                groups.append(loose)
            target = loose
        target['events'].append(e)
    if session is not None:
        wanted = str(session).strip().casefold()
        groups = [g for g in groups if g['id'] and g['id'].casefold() == wanted]
    kept = []
    for g in groups:
        events = g['events']
        if start is not None:
            events = [e for e in events if (_epoch(e.get('ts')) or 0) >= start]
        if needle:
            events = [e for e in events if needle in format_entry(e, tz)[1].casefold()
                      or needle in json.dumps(e.get('data'), ensure_ascii=False).casefold()]
        if events or (start is None and not needle):
            g['events'] = events
            kept.append(g)
    if last is not None:
        sessions_kept = [g for g in kept if g['id'] is not None][-last:] if last else []
        ids = {id(g) for g in sessions_kept}
        first = kept.index(sessions_kept[0]) if sessions_kept else len(kept)
        kept = [g for i, g in enumerate(kept) if id(g) in ids or (g['id'] is None and i > first)]
    return QueryResult(kept, warnings)


# --- readable text -----------------------------------------------------------------------------

_PLURALS = {
    'finished': ('task finished', 'tasks finished'),
    'completed': ('task finished', 'tasks finished'),
    'in_progress': ('task in progress', 'tasks in progress'),
    'blocked': ('task blocked', 'tasks blocked'),
    'questions': ('question open', 'questions open'),
    'approvals': ('approval waiting', 'approvals waiting'),
}


def _value(value):
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if value is None:
        return 'none'
    if isinstance(value, (list, tuple)):
        return ', '.join(_value(v) for v in value) or 'none'
    if isinstance(value, dict):
        return '; '.join(f'{k.replace("_", " ")} {_value(v)}' for k, v in value.items()) or 'none'
    return _short(value)


def _options_text(options):
    if not options:
        return 'default options'
    return 'options: ' + ', '.join(f'{str(k).replace("_", " ")} {_value(v)}' for k, v in options.items())


def _summary_text(summary):
    parts = []
    for key, value in (summary or {}).items():
        count = len(value) if isinstance(value, (list, tuple)) else value
        if key in _PLURALS and isinstance(count, int) and not isinstance(count, bool):
            one, many = _PLURALS[key]
            text = f'{count} {one if count == 1 else many}'
            if isinstance(value, (list, tuple)) and value:
                text += f' ({_value(value)})'
            parts.append(text)
        else:
            parts.append(f'{str(key).replace("_", " ")}: {_value(value)}')
    return ', '.join(parts)


def _quote_arg(arg):
    arg = str(arg)
    return f'"{arg}"' if not arg or any(c.isspace() for c in arg) else arg


def _when(ts, tz):
    try:
        return local_time(ts, tz)
    except (ValueError, TypeError, OverflowError, OSError, AttributeError):
        return 'unknown time'


def describe_entry(entry, tz=None):
    """``(level, phrase)`` for one history entry, in plain English (times inside in ``tz``).

    An entry with unexpected values (another version, a manual edit) is described in a generic way."""
    try:
        return _describe(entry, tz)
    except Exception:
        kind = _clean_text(str(entry.get('kind') or 'unknown')).replace('_', ' ').capitalize()
        return 'INFO', f'{kind} (some details are not readable).'


def _describe(entry, tz):
    kind = entry.get('kind') or 'unknown'
    data = entry.get('data') or {}
    sid = entry.get('session')
    if kind == 'session_open':
        level, phrase = 'INFO', f'Session {sid} started, {_options_text(data.get("options"))}.'
        if data.get('argv'):
            phrase += ' Command: ork ' + ' '.join(_quote_arg(a) for a in data['argv']) + '.'
    elif kind == 'session_close':
        level, how = OUTCOMES[_outcome(data.get('outcome'))]
        phrase = f'Session {sid} {how}.'
        if data.get('detected'):
            phrase += ' Found when Orchestrator started again.'
            if data.get('last_seen'):
                phrase += f' Last activity at {_when(data["last_seen"], tz)}.'
        summary = _summary_text(data.get('summary'))
        if summary:
            phrase += f' Summary: {summary}.'
    elif kind == 'command':
        argv = data.get('argv')
        if isinstance(argv, (list, tuple)):
            text = ' '.join(_quote_arg(a) for a in argv)
        else:
            text = str(data.get('command') or argv or '')
        level, phrase = 'INFO', f'Command: ork {_short(text)}'.rstrip() + '.'
    elif kind == 'settings':
        changes = data.get('changes') if isinstance(data.get('changes'), dict) else {
            k: v for k, v in data.items()}
        parts = []
        for name, change in changes.items():
            label = str(name).replace('_', ' ')
            if isinstance(change, (list, tuple)) and len(change) == 2:
                parts.append(f'{label} from {_value(change[0])} to {_value(change[1])}')
            else:
                parts.append(f'{label} set to {_value(change)}')
        level, phrase = 'INFO', 'Settings changed: ' + ('; '.join(parts) or 'no details') + '.'
    elif kind == 'task_added':
        task = data.get('task') or data.get('id')
        title = data.get('title')
        subject = ' '.join(x for x in (str(task) if task else '', f'"{_short(title)}"' if title else '') if x)
        level, phrase = 'OK', f'Task added: {subject or "no details"}.'
    elif kind == 'answer':
        question = data.get('question') or data.get('id') or 'a question'
        phrase = f'Answer given to {question}'
        if data.get('text'):
            phrase += f': "{_short(data["text"])}"'
        level, phrase = 'OK', phrase + '.'
    elif kind == 'approval':
        subject = data.get('task') or data.get('id') or 'a request'
        stage = f' ({data["stage"]})' if data.get('stage') else ''
        if data.get('approved') is False:
            level, phrase = 'WARN', f'Not approved: {subject}{stage}.'
        else:
            level, phrase = 'OK', f'Approved: {subject}{stage}.'
    else:
        details = ', '.join(f'{str(k).replace("_", " ")} {_value(v)}' for k, v in data.items())
        level = 'INFO'
        phrase = f'{kind.replace("_", " ").capitalize()}' + (f': {details}.' if details else '.')
    return level, _clean_text(phrase)


def format_entry(entry, tz=None):
    """``(level, line)``: the ``history.log`` line of an entry (activity.log format, local time)."""
    level, phrase = describe_entry(entry, tz)
    return level, f'{_when(entry.get("ts"), tz):<26}  {level:<10}{phrase}'


def format_warning(warning):
    where = f'{warning["file"]}, line {warning["line"]}' if warning.get('line') else warning['file']
    if warning.get('tail'):
        return f'The last line of the history was incomplete and was skipped ({where}).'
    return f'A damaged line of the history was skipped ({where}).'


def format_session_header(group, tz=None):
    """``(level, line)`` heading a session in ``ork history``."""
    if group['id'] is None:
        return 'INFO', 'Actions outside a session'
    text = f'Session {group["id"]} — started {_when(group["started"], tz)}'
    if group['open']:
        return 'INFO', text + ', still open'
    level, how = OUTCOMES[_outcome(group['outcome'])]
    return level, text + f', {how}' + (f' at {_when(group["ended"], tz)}' if group.get('ended') else '')


def format_query(result, tz=None):
    """Readable lines of a ``QueryResult``: a list of ``(level, line)``, without colours."""
    lines = []
    for w in result.warnings:
        lines.append(('WARN', format_warning(w)))
    if not result.groups:
        lines.append(('INFO', 'No history found.'))
        return lines
    for i, group in enumerate(result.groups):
        if i or result.warnings:
            lines.append((None, ''))
        lines.append(format_session_header(group, tz))
        for e in group['events']:
            lines.append(format_entry(e, tz))
    return lines


def render(result, tz=None, stream=None):
    """Text for ``ork history``, coloured like ``activity.log`` when ``stream`` is a colour terminal."""
    return '\n'.join(colorize(text, level, stream) if level else text for level, text in format_query(result, tz))
