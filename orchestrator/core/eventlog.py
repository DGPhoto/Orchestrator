"""Registro operativo: orchestrator.log (leggibile) ed events.jsonl (strutturato) dallo stesso evento.

Ripreso dalla v2 (rc3.1): append serializzato fra processi con un lock su file separato
(msvcrt su Windows, fcntl su Linux), nessuna eccezione verso lo scheduler.
Nuovo: livelli, campi strutturati, rotazione, mascheramento dei secret, stato di audit.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

from ..ui.activity import format_activity
from .util import display_timestamp, iso, stamp

LEVELS = {'DEBUG': 10, 'INFO': 20, 'WARN': 30, 'ERROR': 40, 'CRITICAL': 50}

SECRET_PATTERNS = [
    re.compile(r'sk-ant-[A-Za-z0-9_\-]{8,}'),
    re.compile(r'\bsk-[A-Za-z0-9_\-]{20,}'),
    re.compile(r'\bgh[pousr]_[A-Za-z0-9]{20,}'),
    re.compile(r'github_pat_[A-Za-z0-9_]{20,}'),
    re.compile(r'xox[abpr]-[A-Za-z0-9\-]{10,}'),
    re.compile(r'AKIA[0-9A-Z]{16}'),
    re.compile(r'(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}'),
    re.compile(r'(?i)((?:api[_-]?key|token|secret|password|passwd)\s*[=:]\s*)["\']?[^\s"\',;]{6,}'),
]
SENSITIVE_ENV = re.compile(r'(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)')


def _secret_values():
    values = []
    for k, v in os.environ.items():
        if SENSITIVE_ENV.search(k) and v and len(v) >= 8:
            values.append(v)
    return sorted(set(values), key=len, reverse=True)


def redact(text):
    if not isinstance(text, str):
        return text
    for v in _secret_values():
        if v in text:
            text = text.replace(v, '***')
    for pat in SECRET_PATTERNS:
        if pat.groups:
            text = pat.sub(lambda m: m.group(1) + '***', text)
        else:
            text = pat.sub('***', text)
    return text


def _redact_obj(obj):
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: _redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_redact_obj(v) for v in obj]
    return obj


def _write_all(path, data, extra_flags=0):
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_BINARY', 0)
    fd = os.open(path, flags | extra_flags)
    try:
        while data:
            count = os.write(fd, data)
            if not count:
                raise OSError('No bytes written')
            data = data[count:]
    finally:
        os.close(fd)


def _locked(lock_path, fn):
    fd = os.open(lock_path, os.O_RDWR | os.O_CREAT)
    try:
        if os.name == 'nt':
            import msvcrt
            for _ in range(50):
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.01)
            else:
                raise OSError('lock del registro occupato')
            try:
                fn()
            finally:
                os.lseek(fd, 0, 0)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            for _ in range(50):
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    time.sleep(0.01)
            else:
                raise OSError('lock del registro occupato')
            try:
                fn()
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class EventLog:
    """Scrive ogni evento subito: nessuna attesa della fine delle sessioni degli agenti."""

    def __init__(self, log_dir, project='-', clock=None, max_bytes=10 * 1024 * 1024,
                 keep_archives=None, min_level='INFO', echo=True, failure_threshold=5, activity_tz=None):
        self.dir = Path(log_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / 'archive').mkdir(exist_ok=True)
        self.text_path = self.dir / 'orchestrator.log'
        self.json_path = self.dir / 'events.jsonl'
        self.activity_path = self.dir / 'activity.log'
        self.activity_tz = activity_tz
        self._activity_warned = False
        self.lock_path = self.dir / '.log.lock'
        self.project = project
        self.clock = clock
        self.max_bytes = max_bytes
        self.keep_archives = keep_archives
        self.min_level = LEVELS.get(min_level, 20)
        self.echo = echo
        self.failures = 0
        self.failure_threshold = failure_threshold
        self.listeners = []
        self.seq = 0

    @property
    def audit_ok(self):
        return self.failures < self.failure_threshold

    def _now(self):
        return self.clock.now() if self.clock else time.time()

    def emit(self, level, component, message, task=None, agent=None, event=None, **data):
        level = level.upper()
        if level == 'WARNING':
            level = 'WARN'
        now = self._now()
        self.seq += 1
        record = {'ts': iso(now), 'level': level, 'project': self.project, 'component': component,
                  'task': task, 'agent': agent, 'event': event or component.lower(),
                  'message': message, 'pid': os.getpid(), 'seq': self.seq}
        if data:
            record['data'] = data
        record = _redact_obj(record)
        for fn in list(self.listeners):
            try:
                fn(record)
            except Exception:
                pass
        if LEVELS.get(level, 20) < self.min_level:
            return record
        subject = task or agent or component
        line = f"{record['ts']} {level:<8} {subject:<12} {record['message']}"
        if self.echo:
            try:
                print(line, flush=True)
            except Exception:
                pass
        payload_text = (line + '\n').encode('utf-8')
        payload_json = (json.dumps(record, ensure_ascii=False) + '\n').encode('utf-8')
        for attempt in range(3):
            try:
                def write():
                    try:
                        self._rotate_if_needed()
                    except OSError:
                        pass  # file aperto da un lettore (Windows): si ruota al prossimo evento, si scrive comunque
                    _write_all(self.text_path, payload_text)
                    _write_all(self.json_path, payload_json)
                    self._append_activity(record)
                _locked(self.lock_path, write)
                if self.failures:
                    self.failures = 0
                return record
            except Exception as ex:
                err = ex
                time.sleep(0.02 * (attempt + 1))
        self.failures += 1
        try:
            print(f'[registro] scrittura non riuscita ({self.failures}): {err}', file=sys.stderr, flush=True)
            with open(self.dir / 'diagnostic-fallback.log', 'ab') as f:
                f.write(payload_text)
        except Exception:
            pass
        return record

    def _append_activity(self, record):
        # Already serialized by the audit lock. Never retry the audit writes here.
        try:
            line = format_activity(record, self.activity_tz)
            _write_all(self.activity_path, (line + '\n').encode('utf-8'),
                       getattr(os, 'O_NONBLOCK', 0))
        except Exception:
            if not self._activity_warned:
                self._activity_warned = True
                try:
                    print('Could not write activity.log. Check disk space and permissions.',
                          file=sys.stderr, flush=True)
                except Exception:
                    pass

    def _rotate_if_needed(self):
        if not self.max_bytes:
            return
        try:
            size = self.text_path.stat().st_size
        except FileNotFoundError:
            return
        if size < self.max_bytes:
            return
        tag = stamp(self._now())
        for p in (self.text_path, self.json_path):
            if p.exists():
                os.replace(p, self.dir / 'archive' / f'{p.stem}-{tag}{p.suffix}')
        if self.keep_archives:
            archives = sorted((self.dir / 'archive').glob('orchestrator-*.log'))
            for old in archives[:-self.keep_archives]:
                old.unlink(missing_ok=True)
                (old.with_name(old.name.replace('orchestrator-', 'events-').replace('.log', '.jsonl'))).unlink(missing_ok=True)

    # scorciatoie
    def info(self, component, message, **kw):
        return self.emit('INFO', component, message, **kw)

    def warn(self, component, message, **kw):
        return self.emit('WARN', component, message, **kw)

    def error(self, component, message, **kw):
        return self.emit('ERROR', component, message, **kw)

    def critical(self, component, message, **kw):
        return self.emit('CRITICAL', component, message, **kw)

    def debug(self, component, message, **kw):
        return self.emit('DEBUG', component, message, **kw)


def read_events(log_dir, include_archive=False):
    d = Path(log_dir)
    files = []
    if include_archive:
        files += sorted((d / 'archive').glob('events-*.jsonl'))
    files.append(d / 'events.jsonl')
    for f in files:
        try:
            with open(f, encoding='utf-8') as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        yield json.loads(line)
                    except ValueError:
                        continue
        except FileNotFoundError:
            continue


def format_event(r):
    subject = r.get('task') or r.get('agent') or r.get('component', '')
    return f"{display_timestamp(r.get('ts', ''))} {r.get('level', ''):<8} {subject:<12} {r.get('message', '')}"


def match(r, task=None, agent=None, level=None, component=None):
    if task and r.get('task') != task:
        return False
    if agent and r.get('agent') != agent and r.get('component', '').lower() != agent.lower():
        return False
    if level and LEVELS.get(r.get('level', 'INFO'), 20) < LEVELS.get(level.upper().replace('WARNING', 'WARN'), 20):
        return False
    if component and r.get('component') != component:
        return False
    return True
