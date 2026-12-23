"""State and coordination of several projects (instances) that use this engine (V14B).

A read-only look at project folders: nothing here starts an engine, takes a lock for longer than
a probe, creates a file or changes state in a project. It answers:

- ``project_status(instance)``: engine running / paused / starting / stopped / unknown, step in
  progress yes / no / unknown, tasks done and total, open questions;
- ``any_step_running(instances)`` and ``active_projects(instances)`` for the engine update (V11)
  and the installer. When in doubt they answer "busy" / "active": never a go-ahead without proof;
- ``ProjectsSource``: the V11A extension point (``supervisor_runtime.projects.ActivityGate``);
- ``read_logs`` / ``LogFollower``: the ``activity.log`` lines of several projects, merged in time
  order with the project name in front, tolerant of rotated, truncated or missing files;
- ``pending_questions(instances)``: open questions of every project, in total and per project.

The engine is "stopped" only with proof: its process locks (``instance.lock``, ``supervisor.lock``)
are free, no background start is under way, no worker process is registered, and neither a recent
heartbeat nor the recorded engine process says otherwise (the same evidence used by the engine,
the watchdog and ``ork status``). Anything that cannot be read counts as "unknown", which the
coordination functions treat as active.

Only the standard library. Works the same on Linux, macOS and Windows (process locks with
``fcntl``/``msvcrt`` through ``util.ProcessLock``; paths with ``pathlib``).
"""
import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .util import is_locked, pid_alive as _pid_alive, safe_name

HEARTBEAT_FRESH_SECONDS = 180      # same grace as the watchdog and the RC7 parent
HEARTBEAT_SKEW_SECONDS = 60        # a heartbeat slightly "in the future" (clock adjusted) is still fresh
STARTING_GRACE_SECONDS = 120       # ork start: a fresh background start counts as running before it locks
LAUNCHER_RECORD = 'launcher.json'  # state/launcher.json, written by ork start
ENGINE_LOCKS = ('instance.lock', 'supervisor.lock')
SWITCH_PHASES = ('DRAIN', 'PROBATION', 'ABORT')  # RC7 parent changing the engine version

RUNNING, PAUSED, STARTING, STOPPED, UNKNOWN = 'running', 'paused', 'starting', 'stopped', 'unknown'
ENGINE_STATES = (RUNNING, PAUSED, STARTING, STOPPED, UNKNOWN)

_STAMP = re.compile(r'^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) ([+-]\d{2}:\d{2})(?:\s|$)')


# --- small readers ---------------------------------------------------------------------------

class _Unreadable(Exception):
    """A file exists but cannot be read or understood."""


def _json(path, default):
    """Content of a JSON file; ``default`` if missing; _Unreadable if damaged, unreadable or of
    another type than ``default``."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return default
    except (OSError, ValueError, RecursionError) as ex:
        raise _Unreadable(f'{Path(path).name}: {type(ex).__name__}') from ex
    if not isinstance(data, type(default)):
        raise _Unreadable(f'{Path(path).name}: unexpected content')
    return data


def _soft(path, default):
    """Like _json, but ``default`` also when unreadable. Only for names and display details, never for
    the evidence that an engine is stopped or that no step runs."""
    try:
        return _json(path, default)
    except _Unreadable:
        return default


def _number(value):
    return value if type(value) in (int, float) else None


def _now(clock):
    value = clock.now() if hasattr(clock, 'now') else clock()
    return float(value)


# --- instances -------------------------------------------------------------------------------

@dataclass(frozen=True)
class Project:
    """A project folder, with an optional display name."""
    path: Path
    name: str = ''


def _projects(instances):
    """Normalise ``instances`` (paths, Project, (name, path) pairs, or a callable returning them)
    to a list of Project with unique display names."""
    if callable(instances):
        instances = instances()
    out, used = [], set()
    for item in instances or ():
        if isinstance(item, Project):
            path, name = Path(item.path), item.name
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            name, path = str(item[0] or ''), Path(item[1])
        else:
            path, name = Path(item), ''
        base = name = name or _display_name(path)
        k = 2
        while name in used:
            name, k = f'{base} ({k})', k + 1
        used.add(name)
        out.append(Project(path, name))
    return out


def _display_name(path):
    svc = _soft(path / 'state' / 'service.json', {})
    name = svc.get('project_name')
    if not (isinstance(name, str) and name.strip()):
        project = _soft(path / 'project.json', {}).get('project')
        name = project.get('name') if isinstance(project, dict) else None
    return name.strip() if isinstance(name, str) and name.strip() else (path.name or str(path))


# --- state of one project --------------------------------------------------------------------

@dataclass(frozen=True)
class ProjectStatus:
    """State of one project, read without starting anything.

    engine: 'running', 'paused', 'starting', 'stopped' or 'unknown' ('stopped' only with proof).
    step_running: True (a step is in progress), False (none) or None (unknown).
    tasks_done / tasks_total / questions: numbers, or None when they could not be read.
    """
    name: str
    path: Path
    engine: str
    step_running: object
    tasks_done: object = None
    tasks_total: object = None
    questions: object = None
    jobs: tuple = ()
    detail: str = ''
    problems: tuple = field(default_factory=tuple)

    @property
    def active(self):
        """False only if the engine is proven stopped and steps are proven absent: the safe answer."""
        return self.engine != STOPPED or self.step_running is not False

    @property
    def busy(self):
        """True when a step runs or it is not known (used before an update)."""
        return self.step_running is not False


def _held(path):
    """True if a process holds the lock of ``path``. A missing lock file is not held (and is not
    created); one that cannot be examined raises OSError."""
    try:
        path.stat()        # not is_file(): it may hide access errors, depending on the Python version
    except FileNotFoundError:
        return False
    return is_locked(path)


def _alive(probe, pid):
    """Answer of the process probe; _Unreadable if the probe itself fails (e.g. an absurd PID)."""
    if pid is None:
        return False
    try:
        return bool(probe(pid))
    except Exception as ex:
        raise _Unreadable(f'process check: {type(ex).__name__}') from ex


def _registered_workers(instance):
    """True if worker processes are registered. OSError if the registry exists but cannot be listed
    (Path.glob would hide that error and look empty)."""
    try:
        names = os.listdir(instance / 'state' / 'processes')
    except FileNotFoundError:
        return False
    return any(name.lower().endswith('.json') for name in names)


def _engine_evidence(instance, now, probe):
    """(state, detail) of the engine process, from the locks and the heartbeat. Raises _Unreadable or
    OSError when a piece of evidence exists but cannot be read: the caller answers 'unknown'."""
    if any(_held(instance / name) for name in ENGINE_LOCKS):
        return RUNNING, 'engine lock held'
    launcher = _json(instance / 'state' / LAUNCHER_RECORD, {})
    epoch = _number(launcher.get('epoch'))
    if epoch is not None and 0 <= now - epoch < STARTING_GRACE_SECONDS and _alive(probe, launcher.get('pid')):
        return STARTING, 'engine is starting'
    legacy = _json(instance / 'RUNNING.lock', {})
    if _alive(probe, legacy.get('pid')):
        return UNKNOWN, 'an older engine marker names a live process'
    svc = _json(instance / 'state' / 'service.json', {})
    hb = _json(instance / 'state' / 'heartbeat.json', {})
    # The heartbeat may be of an earlier session: it proves a clean stop only if service.json,
    # rewritten at every start, does not say otherwise.
    stopped_cleanly = (svc.get('status') or hb.get('status')) == 'STOPPED'
    beat = _number(hb.get('epoch'))
    if not stopped_cleanly and beat is not None and -HEARTBEAT_SKEW_SECONDS <= now - beat < HEARTBEAT_FRESH_SECONDS:
        hb_pid = hb.get('pid')
        if hb_pid is None or _alive(probe, hb_pid):
            return UNKNOWN, 'recent heartbeat without engine lock'
    if not stopped_cleanly and _alive(probe, svc.get('pid')):
        return UNKNOWN, 'the recorded engine process still exists'
    return STOPPED, 'not running'


def _heartbeat_jobs(instance, now, probe):
    """Jobs of a fresh heartbeat of the engine that is running now, or None if that is not known:
    heartbeat missing, stale, unreadable or left by an earlier session."""
    try:
        hb = _json(instance / 'state' / 'heartbeat.json', {})
        svc = _json(instance / 'state' / 'service.json', {})
        beat = _number(hb.get('epoch'))
        if beat is None or not -HEARTBEAT_SKEW_SECONDS <= now - beat < HEARTBEAT_FRESH_SECONDS:
            return None
        pid, engine_pid = hb.get('pid'), svc.get('pid')
        if pid is not None and (engine_pid not in (None, pid) or not _alive(probe, pid)):
            return None                # written by another process, or by one that has ended
    except _Unreadable:
        return None
    jobs = hb.get('jobs') or []
    if not isinstance(jobs, list):
        return None
    if not jobs and hb.get('status') == 'STOPPED':
        return None                    # last heartbeat of a clean stop: the engine has started again
    return tuple(str(j) for j in jobs)  # (an engine that is stopping still lists the steps it waits for)


def _tasks(instance):
    """(done, total) of the approved tasks of the installed plan, like ``ork status``."""
    plan = _json(instance / 'state' / 'plan' / 'current.json', {})
    tasks = plan.get('tasks') or []
    if not isinstance(tasks, list):
        raise _Unreadable('current.json: unexpected content')
    done = total = 0
    for task in tasks:
        if not isinstance(task, dict) or task.get('status', 'approved') != 'approved':
            continue
        total += 1
        state = _json(instance / 'state' / 'tasks' / f"{safe_name(str(task.get('id')))}.json", {})
        done += state.get('status') == 'DONE'
    return done, total


def _open_questions(instance):
    items = _json(instance / 'questions' / 'questions.json', {}).get('items') or []
    if not isinstance(items, list):
        raise _Unreadable('questions.json: unexpected content')
    return sum(1 for q in items if isinstance(q, dict) and q.get('status') == 'open')


def project_status(instance, *, name=None, clock=time.time, pid_alive=_pid_alive):
    """State of one project folder. Never raises for an unreadable project: it answers 'unknown'.

    ``clock``: function (or object with ``now()``) giving epoch seconds. ``pid_alive(pid)``: True
    unless the process is proven absent (injectable for tests).
    """
    path = Path(instance)
    name = name or _display_name(path)
    if not os.path.isdir(path):
        return ProjectStatus(name, path, UNKNOWN, None, detail='project folder not found')
    now = _now(clock)
    problems = []
    try:
        engine, detail = _engine_evidence(path, now, pid_alive)
    except (_Unreadable, OSError, ValueError) as ex:
        engine, detail = UNKNOWN, f'could not be checked ({ex})'
        problems.append(str(ex))
    jobs = ()
    try:
        manager = _json(path / 'manager' / 'state.json', {})
        switching = manager.get('phase') in SWITCH_PHASES
        workers = _registered_workers(path)
    except (_Unreadable, OSError) as ex:
        switching, workers = None, None
        problems.append(f'steps could not be checked ({ex})')
    if switching:
        step, detail = True, 'engine is restarting'
        if engine == STOPPED:
            engine = UNKNOWN
    elif workers:
        step, detail = True, 'worker processes are running'
    elif switching is None:
        step, detail = None, f'{detail}; steps could not be checked'
    elif engine in (RUNNING, STARTING):
        jobs = _heartbeat_jobs(path, now, pid_alive)
        if jobs:
            step, detail = True, 'working on ' + ', '.join(jobs)
        elif engine == STARTING:
            step, jobs = None, ()      # a starting engine may take a step at any moment
        elif jobs is None:
            step, jobs, detail = None, (), 'no recent heartbeat from the running engine'
        else:
            step, detail = False, 'running, no step in progress'
    elif engine == STOPPED:
        step = False
    else:
        step = None
    if engine == RUNNING:
        svc = _soft(path / 'state' / 'service.json', {})
        if svc.get('paused') or svc.get('safe_mode') or svc.get('status') == 'PAUSED':
            engine = PAUSED
    done = total = questions = None
    try:
        done, total = _tasks(path)
    except (_Unreadable, OSError, ValueError) as ex:
        problems.append(str(ex))
    try:
        questions = _open_questions(path)
    except (_Unreadable, OSError) as ex:
        problems.append(str(ex))
    return ProjectStatus(name, path, engine, step, done, total, questions, tuple(jobs), detail, tuple(problems))


def statuses(instances, *, clock=time.time, pid_alive=_pid_alive):
    """ProjectStatus of every instance, in the given order."""
    out = []
    for p in _projects(instances):
        try:
            out.append(project_status(p.path, name=p.name, clock=clock, pid_alive=pid_alive))
        except Exception as ex:  # never let one project hide the others or give a false "stopped"
            out.append(ProjectStatus(p.name, p.path, UNKNOWN, None, detail=f'could not be checked ({type(ex).__name__})'))
    return out


def any_step_running(instances, *, clock=time.time, pid_alive=_pid_alive):
    """True if some project has a step in progress or cannot be checked. False only with proof."""
    try:
        return any(s.busy for s in statuses(instances, clock=clock, pid_alive=pid_alive))
    except Exception:
        return True


def active_projects(instances, *, clock=time.time, pid_alive=_pid_alive):
    """Projects whose engine is not proven stopped or whose steps are not proven finished.

    If the list of projects itself cannot be obtained, one 'unknown' entry is returned, so that the
    caller never sees an empty list (= "all clear") without proof.
    """
    try:
        return [s for s in statuses(instances, clock=clock, pid_alive=pid_alive) if s.active]
    except Exception as ex:
        return [ProjectStatus('projects', Path(), UNKNOWN, None,
                              detail=f'the list of projects could not be read ({type(ex).__name__})')]


# --- V11A extension point --------------------------------------------------------------------

class ProjectsSource:
    """Source for ``supervisor_runtime.projects.ActivityGate.add_source``.

    ``instances``: the project folders (or a callable returning them, asked at every call, so that
    projects added later are included). Each call returns one ``ProjectActivity`` per project:
    busy True / False / None (unknown, which keeps the gate closed).
    """

    name = 'projects'

    def __init__(self, instances, *, clock=time.time, pid_alive=_pid_alive):
        self.instances = instances
        self.clock = clock
        self.pid_alive = pid_alive

    def __call__(self):
        from supervisor_runtime.projects import ProjectActivity
        out = []
        for s in statuses(self.instances, clock=self.clock, pid_alive=self.pid_alive):
            out.append(ProjectActivity(s.name, s.step_running, s.detail))
        return out


# --- questions -------------------------------------------------------------------------------

@dataclass(frozen=True)
class QuestionCount:
    """Open questions of several projects. ``unreadable``: projects whose questions could not be read
    (not counted in ``total``)."""
    total: int
    by_project: dict
    unreadable: tuple = ()


def pending_questions(instances):
    total, by_project, unreadable = 0, {}, []
    for p in _projects(instances):
        try:
            if not p.path.is_dir():
                raise _Unreadable('project folder not found')
            n = _open_questions(p.path)
        except (_Unreadable, OSError):
            unreadable.append(p.name)
            continue
        by_project[p.name] = n
        total += n
    return QuestionCount(total, by_project, tuple(unreadable))


# --- activity logs ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LogLine:
    """One line of an activity.log. ``epoch`` is None for a line without a readable time."""
    project: str
    epoch: object
    text: str

    def __str__(self):
        return f'[{self.project}] {self.text}'


def line_epoch(text):
    """Epoch seconds of a line written as ``2026-12-21 15:04:05 +01:00  OK  ...``, or None."""
    m = _STAMP.match(text)
    if not m:
        return None
    try:
        return datetime.fromisoformat(f'{m.group(1)}T{m.group(2)}{m.group(3)}').timestamp()
    except ValueError:
        return None


def _activity(instance):
    return Path(instance) / 'logs' / 'activity.log'


def _decode(raw):
    return raw.decode('utf-8', 'replace').rstrip('\r')


def _with_times(project, texts, carry=None):
    """LogLines; a line without a time (a cut or odd line) takes the time of the line before."""
    out = []
    for text in texts:
        epoch = line_epoch(text)
        if epoch is None:
            epoch = carry
        else:
            carry = epoch
        out.append(LogLine(project, epoch, text))
    return out, carry


def merge(groups):
    """Merge lists of LogLine (each in file order) by time. Equal times keep the order of the
    groups; lines of one project keep their file order; lines without any time come first."""
    keyed = []
    for g, lines in enumerate(groups):
        last = float('-inf')
        for i, line in enumerate(lines):
            if line.epoch is not None:
                last = max(last, line.epoch)
            keyed.append(((last, g, i), line))
    keyed.sort(key=lambda kv: kv[0])
    return [line for _, line in keyed]


def _tail(path, limit, block=65536):
    """Last ``limit`` complete lines of a file (all if limit is None), read from the end."""
    with open(path, 'rb') as f:
        end = os.fstat(f.fileno()).st_size
        if limit is None:
            data = f.read(end)
            lines = data.split(b'\n')
        else:
            pos, data = end, b''
            while pos > 0 and data.count(b'\n') <= limit:
                size = min(block, pos)
                pos -= size
                f.seek(pos)
                data = f.read(size) + data
            lines = data.split(b'\n')
            if pos > 0:
                lines = lines[1:]  # first piece may be the end of an older line
    if lines and lines[-1] == b'':
        lines.pop()
    lines = [_decode(raw) for raw in lines]
    return lines if limit is None else lines[-limit:] if limit else []


def read_logs(instances, *, limit=None):
    """Lines of the activity.log of every project, merged in time order.

    ``limit``: at most this many lines per project (the most recent) and in all. A missing or
    unreadable log is skipped. Each LogLine prints as ``[project] line``.
    """
    groups = []
    for p in _projects(instances):
        try:
            texts = _tail(_activity(p.path), limit)
        except OSError:
            continue
        groups.append(_with_times(p.name, texts)[0])
    lines = merge(groups)
    return lines[-limit:] if limit else lines if limit is None else []


def _identity(st):
    """(device, file id) or None where the file system gives no file id (e.g. FAT on Windows)."""
    return (st.st_dev, st.st_ino) if st.st_ino else None


class LogFollower:
    """Follow the activity.log of several projects: each ``poll()`` returns the new lines, merged
    in time order, with the project name.

    Files are opened only while reading, so that Windows can rotate them. Tolerates:
    - a missing log (read from its start when it appears);
    - a truncated log (size below the last position: read again from the start);
    - a replaced (rotated) log, recognised by its file id or by its first bytes: the rest of the old
      file is read if it is found next to it (``activity.log.*`` or ``logs/archive/activity*``,
      same file id), then the new file from its start;
    - a line still being written (kept until its end of line arrives).
    ``from_end=True`` starts after the content present at the first look (like ``tail -f``).
    """

    HEAD = 64  # bytes compared to recognise a different file when the file system gives no file id

    def __init__(self, instances, *, from_end=True):
        self.instances = instances
        self.from_end = from_end
        self._pos = {}       # path -> (identity, head, offset, partial bytes, last epoch)

    def _rotated(self, path, identity):
        if identity is None:
            return None
        folder = path.parent
        try:
            candidates = sorted(folder.glob(path.name + '.*')) + sorted((folder / 'archive').glob('activity*'))
        except OSError:
            return None
        for c in candidates:
            try:
                if _identity(c.stat()) == identity:
                    return c
            except OSError:
                continue
        return None

    def _follow(self, path, known):
        """(new complete lines as text, new position) of one log, or None if it cannot be read."""
        with open(path, 'rb') as f:
            st = os.fstat(f.fileno())
            ident, size = _identity(st), st.st_size
            head = f.read(self.HEAD)
            if known is None:
                start = size if self.from_end else 0
                old_ident, old_head, offset, partial, carry = ident, head, start, b'', None
            else:
                old_ident, old_head, offset, partial, carry = known
            chunks = []
            other_file = (old_ident is not None and ident is not None and old_ident != ident) \
                or head[:len(old_head)] != old_head
            if other_file:
                old = self._rotated(path, old_ident) if old_ident != ident else None
                if old is not None:
                    try:
                        with open(old, 'rb') as g:
                            g.seek(offset)
                            chunks.append(g.read())
                    except OSError:
                        pass
                if not (partial + b''.join(chunks)).endswith(b'\n') and (partial or chunks):
                    chunks.append(b'\n')          # end the unfinished last line of the old file
                offset = 0
            elif size < offset:
                offset, partial = 0, b''            # truncated in place: start again
            f.seek(offset)
            data = f.read()
        chunks.append(data)
        *complete, partial = (partial + b''.join(chunks)).split(b'\n')
        return [_decode(raw) for raw in complete], (ident, head, offset + len(data), partial, carry)

    def poll(self):
        groups = []
        for p in _projects(self.instances):
            path = _activity(p.path)
            key = str(path)
            known = self._pos.get(key)
            try:
                texts, (ident, head, offset, partial, carry) = self._follow(path, known)
            except FileNotFoundError:
                if known is None:                   # absent at the first look: read it all when it appears
                    self._pos[key] = (None, b'', 0, b'', None)
                continue                            # removed: keep the position for the rest of the old file
            except OSError:
                continue
            lines, carry = _with_times(p.name, texts, carry)
            self._pos[key] = (ident, head, offset, partial, carry)
            groups.append(lines)
        return merge(groups)
