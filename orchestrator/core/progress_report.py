"""Progress report of a project, for people (V13A): a model read from the instance, and three renderings.

    model = collect(instance, clock, tz)           # one project
    multi = collect_all([inst1, inst2], clock, tz) # one section per project
    render_terminal(model, color=None)             # coloured lines (no colours if not a terminal or NO_COLOR)
    render_markdown(model)                         # readable on GitHub
    render_html(model)                             # one self-contained, printable file

Read-only: nothing in the instance is created, locked or changed (no ``Store``, no locks). Every
file is read tolerantly: missing, partial or corrupt state still gives a report, with the missing
part named in ``model['problems']``. Texts are cleaned of secrets (same patterns as the event log)
and of the home folder path (shown as ``~``). Times are shown in the local time zone ``tz``
(the state files stay in UTC). The model holds only JSON values, so it can be saved or compared.
"""
import datetime as dt
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .eventlog import redact
from .plan import autonomy_role, priority_rank, task_approvals

SCHEMA = 1
HEARTBEAT_FRESH_SECONDS = 180     # a heartbeat older than this means the engine is not running
TEXT_LIMIT = 600                  # longest text shown for a single item (problem, answer, summary)
NEXT_UP = 3
MAX_FILES = 50

# Plain-English phase of a task (the words of the report)
WRITING, TESTING, REVIEWING, MERGING = 'writing code', 'running tests', 'being reviewed', 'merging'
WAITING_YOU, BLOCKED, NOT_STARTED, DONE = 'waiting for your answer', 'blocked', 'not started', 'done'
WAITING_AI, WAITING_TASKS, UNKNOWN = 'waiting for the AI service', 'waiting for other tasks', 'unknown'
STEP_PHASE = {'develop': WRITING, 'publish': TESTING, 'review': REVIEWING, 'integrate': MERGING}
STATUS_PHASE = {'DEVELOPING': WRITING, 'FIXING': WRITING, 'VALIDATING': TESTING, 'REVIEWING': REVIEWING,
                'INTEGRATING': MERGING, 'BLOCKED_TECHNICAL': BLOCKED, 'SUSPENDED': BLOCKED,
                'BLOCKED_DEPENDENCY': WAITING_TASKS, 'WAITING_SERVICE': WAITING_AI, 'WAITING_BUDGET': WAITING_AI}
ACTIVE = (WRITING, TESTING, REVIEWING, MERGING)
# Level of each phase, for colours (same names as the activity log)
PHASE_LEVEL = {DONE: 'OK', WAITING_YOU: 'QUESTION', BLOCKED: 'ERROR', UNKNOWN: 'ERROR', WAITING_AI: 'WARN',
               WRITING: 'INFO', TESTING: 'INFO', REVIEWING: 'INFO', MERGING: 'INFO', WAITING_TASKS: 'INFO',
               NOT_STARTED: 'INFO'}

VERDICT_TEXT = {'APPROVED': 'approved', 'CHANGES_REQUIRED': 'changes requested',
                'VERIFICATION_PENDING': 'approved, final checks pending', 'STOP': 'asked to stop the work'}
STAGE_TEXT = {'start': 'permission to start the work on this task',
              'integrate': 'permission to put the finished work into the project'}
ENGINE_REASON = {
    'RUNNING': 'working', 'IDLE': 'no work to do right now', 'WAITING_QUOTA': 'waiting for the AI subscription limit to reset',
    'WAITING_HUMAN': 'waiting for your answer', 'WAITING_TASKS': 'waiting for tasks', 'WAITING_BUDGET': 'waiting for more budget',
    'DEGRADED': 'some AI services are unavailable', 'SAFE_MODE': 'paused for safety, see the questions',
    'PAUSED': 'work is paused', 'STOPPED': 'stopped'}
SERVICE_TEXT = {'WAITING_QUOTA': 'subscription limit reached', 'WAITING_RATE_LIMIT': 'too many requests, short pause',
                'TEMPORARILY_UNAVAILABLE': 'temporarily unavailable', 'REQUIRES_HUMAN': 'needs your attention'}
# Events that close a step of a task (for the time worked)
STEP_END_EVENTS = {'develop_done', 'develop_timeout', 'no_change', 'validation_ok', 'validation_failed', 'gate',
                   'integrated', 'step_error', 'agent_error', 'protocol_error', 'interrupted', 'blocked',
                   'quarantine', 'service_wait', 'published', 'refresh', 'process_registry_error', 'regate',
                   'validation_diagnosed'}
# Written when a new engine process takes over: steps still open belong to a process that died
ENGINE_START_EVENTS = {'stale_lock', 'start'}


# --- small tolerant readers ---------------------------------------------------------------------

class _Reader:
    """Reads the instance files and notes what is missing or unreadable."""

    def __init__(self, root):
        self.root = Path(root)
        self.problems = []

    def json(self, rel, default, what, required=False):
        path = self.root / rel
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            if required:
                self.problems.append(f'{what} could not be found.')
            return default
        except (OSError, ValueError, UnicodeError):
            self.problems.append(f'{what} could not be read (the file is damaged or incomplete).')
            return default
        if not isinstance(data, type(default)):
            self.problems.append(f'{what} could not be read (unexpected content).')
            return default
        return data

    def events(self):
        """Event records of the log (archives first), skipping damaged lines."""
        d = self.root / 'logs'
        try:
            files = sorted((d / 'archive').glob('events-*.jsonl'))
        except OSError:
            files = []
        out, damaged = [], False
        for f in files + [d / 'events.jsonl']:
            try:
                with open(f, encoding='utf-8', errors='replace') as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            r = json.loads(line)
                        except ValueError:
                            damaged = True
                            continue
                        if isinstance(r, dict):
                            out.append(r)
            except FileNotFoundError:
                continue
            except OSError:
                damaged = True
        if damaged:
            self.problems.append('Part of the activity history could not be read, so some times may be missing.')
        return out


def _list(value):
    """The value if it is a list, else an empty list (damaged state)."""
    return value if isinstance(value, list) else []


def _word(value):
    """The value if it is a text, else None (damaged state: a list cannot be looked up in a table)."""
    return value if isinstance(value, str) else None


def _now(clock):
    value = clock.now() if hasattr(clock, 'now') else clock()
    return float(value)


def _epoch(value):
    """Epoch seconds of a persisted time (ISO text, with or without zone = UTC, or a number), or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value == value and abs(value) < 1e11 else None
    if isinstance(value, str) and value.strip():
        try:
            t = dt.datetime.fromisoformat(value.strip().replace('Z', '+00:00'))
        except ValueError:
            return None
        if t.tzinfo is None:
            t = t.replace(tzinfo=dt.timezone.utc)
        try:
            return t.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    return None


def local_time(value, tz=None):
    """'2026-12-21 15:04 +01:00' in the zone ``tz`` (None: the computer's zone), or None."""
    epoch = _epoch(value)
    if epoch is None:
        return None
    try:
        t = dt.datetime.fromtimestamp(epoch, dt.timezone.utc).astimezone(tz)
    except (OverflowError, OSError, ValueError):
        return None
    return t.strftime('%Y-%m-%d %H:%M ') + t.isoformat()[-6:]


def duration_text(seconds):
    if seconds is None:
        return None
    minutes = int(round(max(0.0, seconds) / 60))
    if minutes < 1:
        return 'less than a minute'
    hours, minutes = divmod(minutes, 60)
    if not hours:
        return f'{minutes} min'
    return f'{hours} h {minutes:02d} min'


class _Cleaner:
    """Removes secrets, control characters and the home folder from texts."""

    def __init__(self, home):
        self.homes = []
        if home:
            text = str(home).rstrip('/\\')
            if len(text) > 1:
                self.homes = sorted({text, text.replace('\\', '/'), text.replace('/', '\\')}, key=len, reverse=True)

    def __call__(self, value, limit=TEXT_LIMIT, one_line=False):
        if value is None:
            return None
        text = redact(str(value))
        for h in self.homes:
            text = re.sub(re.escape(h) + r'(?![\w-])', '~', text, flags=re.IGNORECASE if os.name == 'nt' else 0)
        text = re.sub(r'(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]', '', text)
        text = ''.join(c if c.isprintable() or c in '\n\t' else ' ' for c in text)
        if one_line:
            text = ' '.join(text.split())
        else:
            text = '\n'.join(line.rstrip() for line in text.strip().splitlines())
        if limit and len(text) > limit:
            text = text[:limit - 3].rstrip() + '...'
        return text


# --- model --------------------------------------------------------------------------------------

def default_changed_files(repo_dir, base, head, timeout=15):
    """Files changed between ``base`` and ``head`` in the task folder (read-only ``git diff``), or None."""
    if not (isinstance(base, str) and isinstance(head, str) and re.fullmatch(r'[0-9a-fA-F]{7,64}', base)
            and re.fullmatch(r'[0-9a-fA-F]{7,64}', head)) or not (Path(repo_dir) / '.git').exists():
        return None
    flags = 0x08000000 if os.name == 'nt' else 0   # CREATE_NO_WINDOW: no console flashing on Windows
    try:
        res = subprocess.run(['git', '-C', str(repo_dir), 'diff', '--name-only', '-z', base, head],
                             capture_output=True, timeout=timeout, creationflags=flags,
                             stdin=subprocess.DEVNULL, env={**os.environ, 'GIT_OPTIONAL_LOCKS': '0'})
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if res.returncode != 0:
        return None
    return sorted(p for p in res.stdout.decode('utf-8', 'replace').split('\0') if p)


def _safe(tid):
    return ''.join(c if c.isalnum() or c in '-_.' else '_' for c in str(tid))


def _beat(heartbeat):
    """Epoch of the last heartbeat of the engine, or None."""
    beat = _epoch(heartbeat.get('epoch'))
    return beat if beat is not None else _epoch(heartbeat.get('utc'))


def _engine(reader, svc, heartbeat, now, engine_state):
    state = None
    if engine_state is not None:
        try:
            state = engine_state(reader.root)
        except Exception:
            state = None
    if state not in ('running', 'starting', 'stopped'):
        beat = _beat(heartbeat)
        fresh = beat is not None and -60 <= now - beat <= HEARTBEAT_FRESH_SECONDS
        state = 'running' if fresh and svc.get('status') != 'STOPPED' else 'stopped'
    status = svc.get('status') if isinstance(svc.get('status'), str) else None
    if state == 'stopped':
        return {'state': 'stopped', 'text': 'Stopped', 'reason': 'not running (start it with: ork start)', 'level': 'WARN'}
    if state == 'starting':
        return {'state': 'starting', 'text': 'Starting', 'reason': 'the engine is starting', 'level': 'WARN'}
    if svc.get('safe_mode'):
        return {'state': 'paused', 'text': 'Paused', 'reason': ENGINE_REASON['SAFE_MODE'], 'level': 'ERROR'}
    if svc.get('paused') or status == 'PAUSED':
        return {'state': 'paused', 'text': 'Paused', 'reason': 'work is paused (continue with: ork resume)', 'level': 'WARN'}
    reason = ENGINE_REASON.get(status, 'working')
    level = 'QUESTION' if status == 'WAITING_HUMAN' else 'WARN' if status in (
        'WAITING_QUOTA', 'WAITING_BUDGET', 'DEGRADED') else 'OK'
    return {'state': 'running', 'text': 'Running', 'reason': reason, 'level': level}


def _approvals(plan_tasks, states, recorded, project, rev):
    """Pending approvals, with the same rules as the engine and the menu (V06)."""
    level, role = project.get('autonomy'), autonomy_role(project)
    pending = []
    for task in plan_tasks:
        tid = task.get('id')
        state = states.get(tid) if isinstance(states.get(tid), dict) else {}
        if state.get('status') == 'DONE':
            continue
        try:
            wanted = task_approvals(task, level, role, state)
        except Exception:
            continue
        for ap in wanted:
            if not isinstance(ap, dict) or not ap.get('id'):
                continue
            stage = _word(ap.get('stage', 'start')) or 'start'
            key = json.dumps([rev, tid, ap['id'], stage], separators=(',', ':'))
            if key in recorded:
                continue
            if stage != 'integrate' or state.get('step') == 'integrate':
                pending.append({'id': str(ap['id']), 'task': tid, 'title': str(task.get('title') or ''), 'stage': stage})
    return pending


def _work_times(events, now, running, alive, heartbeat):
    """(first start, seconds worked, tasks whose time is only a minimum) from the step events of the log.

    Time in which the engine was not running is never counted. A step cut short by a crash or a power-off
    has no closing event: it counts up to the last sign of life of the engine process that ran it (its last
    event, or the heartbeat if no later process has replaced it). ``alive``: the engine is running now.
    """
    first, worked, open_, partial = {}, {}, {}, set()
    beat = _beat(heartbeat)

    def close(tid, end):
        step = open_.pop(tid)
        worked[tid] = worked.get(tid, 0.0) + max(0.0, end - step['start'])

    def close_ended(tid, end):
        """The step ended without an event of its own: at the service failure seen meanwhile, if any."""
        failure = open_[tid]['failure']
        close(tid, end if failure is None else failure)

    def close_dead(tid, limit):
        """The engine process died during the step, some time before ``limit``."""
        step = open_[tid]
        if step['failure'] is not None:
            close_ended(tid, limit)
        elif beat is not None and step['start'] <= beat <= limit:
            close(tid, max(step['last'], beat))
        else:
            partial.add(tid)
            close(tid, min(step['last'], limit))

    for r in events:
        tid, ev, ts, pid = r.get('task'), _word(r.get('event')), _epoch(r.get('ts')), r.get('pid')
        if ts is None:
            continue
        if ev in ENGINE_START_EVENTS:
            for t in list(open_):
                close_dead(t, ts)
            continue
        if ev == 'stopped':          # orderly stop: the engine waits for its steps before writing this
            for t in list(open_):
                close_ended(t, ts)
            continue
        if ev == 'recovered' and isinstance(tid, str) and tid in open_:   # written after the downtime
            close_dead(tid, ts)
        for step in open_.values():
            if step['pid'] == pid:   # only the process that runs the step proves that it was alive
                step['last'] = max(step['last'], ts)
                if ev == 'service_requires_human' and step['failure'] is None:
                    step['failure'] = ts
        if not isinstance(tid, str):
            continue
        if ev in ('step_start', 'selected', 'develop_start') and tid not in first:
            first[tid] = ts
        if ev == 'step_start':
            if tid in open_:
                if open_[tid]['pid'] == pid:
                    close_ended(tid, ts)
                else:                # the start of the new process is missing from the log
                    close_dead(tid, ts)
            open_[tid] = {'start': ts, 'last': ts, 'pid': pid, 'failure': None}
        elif ev in STEP_END_EVENTS and tid in open_:
            close(tid, ts)
    for tid in list(open_):
        if tid in running and alive:             # still working on this step: count until now
            close(tid, now)
        elif tid in running:                     # the engine died during this step
            close_dead(tid, now)
        elif open_[tid]['failure'] is not None:
            close_ended(tid, now)
        else:                                    # ended, but when is not known
            partial.add(tid)
            close(tid, open_[tid]['last'])
    return first, worked, partial


def _time_worked(seconds, partial):
    """Words for the time worked; a time that is only a minimum says so (None if nothing is known)."""
    if seconds is None or (partial and seconds < 60):
        return None
    return ('at least ' if partial else '') + duration_text(seconds)


# First line of a gate report: written by pipeline.py today, and before 4.0 ("# Gate automatico (agent)").
REVIEW_HEADER = re.compile(r'\s*#+\s*(automatic review|gate)\b', re.IGNORECASE)


def _review_summary(text, clean):
    """Short summary of a gate report: the reviewer's own text, without the header written by the engine."""
    if not isinstance(text, str) or not text.strip():
        return None
    lines = text.strip().splitlines()
    i = 0
    if lines and REVIEW_HEADER.match(lines[0]):
        i = 1
        while i < len(lines) and not lines[i].strip():
            i += 1
        while i < len(lines) and lines[i].lstrip().startswith('- '):
            i += 1
    body = [ln for ln in lines[i:]]
    for n, ln in enumerate(body):   # a section called summary / sintesi wins
        if re.match(r'\s*#*\s*\**\s*(summary|sintesi|riepilogo)\b', ln, re.IGNORECASE):
            rest = re.sub(r'^\s*#*\s*\**\s*(summary|sintesi|riepilogo)\s*\**\s*:?\s*\**', '', ln, flags=re.IGNORECASE)
            tail = [rest] if rest.strip() else []
            for nxt in body[n + 1:]:
                if not nxt.strip() and tail:
                    break
                if nxt.lstrip().startswith('#') and tail:
                    break
                tail.append(nxt)
            if ' '.join(tail).strip():
                return clean(' '.join(t.strip().lstrip('#').strip() for t in tail), one_line=True)
    paras, cur = [], []
    for ln in body:
        if ln.strip():
            cur.append(ln.strip().lstrip('#').strip())
        elif cur:
            paras.append(' '.join(cur))
            cur = []
    if cur:
        paras.append(' '.join(cur))
    paras = [p for p in paras if p]
    return clean(paras[0], one_line=True) if paras else None


def _gate_text(reader, state):
    """Text of the last gate report: the copy in the task state, else the report file inside the instance."""
    text = state.get('report')
    if isinstance(text, str) and text.strip():
        return text
    gate = state.get('gate_file')
    if isinstance(gate, str) and gate:
        path = Path(gate)
        try:
            inside = path.resolve().is_relative_to(reader.root.resolve())
        except (OSError, ValueError):
            inside = False
        if inside:
            try:
                return path.read_text(encoding='utf-8', errors='replace')
            except OSError:
                return None
    return None


def _checks(state, clean):
    items = []
    for v in _list(state.get('validation')):
        if not isinstance(v, dict):
            continue
        name = clean(v.get('name') or v.get('command') or 'check', 120, one_line=True)
        code = v.get('exit')
        ok = code == 0 if isinstance(code, int) and not isinstance(code, bool) else None
        items.append({'name': name, 'passed': ok})
    if not items:
        return {'result': None, 'text': 'not run yet', 'items': []}
    if any(i['passed'] is False for i in items):
        return {'result': 'failed', 'text': 'some checks failed', 'items': items}
    if state.get('validation_ok') or all(i['passed'] for i in items):
        return {'result': 'passed', 'text': 'all checks passed', 'items': items}
    return {'result': None, 'text': 'result not known', 'items': items}


def _phase(state, open_questions, pending_stages, deps_done):
    status = _word(state.get('status'))
    if status == 'DONE':
        return DONE
    if open_questions or pending_stages or status == 'BLOCKED_HUMAN':
        return WAITING_YOU if (open_questions or pending_stages) else BLOCKED
    if status in STATUS_PHASE:
        return STATUS_PHASE[status]
    job = state.get('job')
    if isinstance(job, dict) and _word(job.get('step')) in STEP_PHASE:
        return STEP_PHASE[job['step']]
    if not state or not state.get('started'):
        return NOT_STARTED if deps_done else WAITING_TASKS
    return STEP_PHASE.get(_word(state.get('step')), NOT_STARTED)


def _priority_key(plan, task):
    """Order in which the engine picks tasks: the priorities declared by the plan, then the task ID.
    Without a usable list, the number in the priority (P1 before P2)."""
    declared = plan.get('priorities')
    if isinstance(declared, list) and any(isinstance(p, str) for p in declared):
        return priority_rank(plan, task), task['id']
    m = re.search(r'\d+', str(task.get('priority') or ''))
    return int(m.group()) if m else 99, task['id']


def collect(instance, clock, tz=None, *, engine_state=None, changed_files=default_changed_files, home=None):
    """Model of the progress report of one instance.

    ``clock``: object with ``now()`` (or a function) giving epoch seconds; ``tz``: zone of the shown times
    (None = the computer's zone). ``engine_state(instance)`` may say 'running', 'starting' or 'stopped'
    (the commands use the process locks); without it a recent heartbeat means running.
    ``changed_files(repo_dir, base, head)`` lists the files changed by a task (None = not known).
    ``home``: folder shown as ``~`` (default: the user's home).
    """
    root = Path(instance)
    now = _now(clock)
    if home is None:
        try:
            home = Path.home()
        except (RuntimeError, KeyError, OSError):
            home = None
    clean = _Cleaner(home)
    r = _Reader(root)
    if not root.is_dir():
        r.problems.append('The project folder could not be found.')
    project = r.json('project.json', {}, 'The project settings (project.json)', required=True)
    svc = r.json('state/service.json', {}, 'The engine status (state/service.json)')
    heartbeat = r.json('state/heartbeat.json', {}, 'The engine heartbeat (state/heartbeat.json)')
    plan = r.json('state/plan/current.json', {}, 'The installed plan (state/plan/current.json)')
    if not plan:
        draft = r.json('plan.json', {}, 'The plan (plan.json)')
        if draft.get('tasks'):
            plan = draft
            r.problems.append('The plan has not been installed by the engine yet; the tasks shown come from plan.json.')
    raw_tasks = plan.get('tasks') if isinstance(plan.get('tasks'), list) else []
    if plan and not isinstance(plan.get('tasks'), list):
        r.problems.append('The plan could not be read (no list of tasks).')
    tasks = [t for t in raw_tasks if isinstance(t, dict) and isinstance(t.get('id'), str)
             and t.get('status', 'approved') == 'approved']
    if len([t for t in raw_tasks if not isinstance(t, dict) or not isinstance(t.get('id'), str)]):
        r.problems.append('Some tasks of the plan could not be read and are not shown.')
    questions_doc = r.json('questions/questions.json', {}, 'The questions (questions/questions.json)')
    questions = [q for q in questions_doc.get('items') or [] if isinstance(q, dict)] \
        if isinstance(questions_doc.get('items'), list) else []
    services = r.json('state/services.json', {}, 'The AI services status (state/services.json)')
    recorded = r.json('state/approvals.json', {}, 'The approvals (state/approvals.json)')

    states, damaged = {}, []
    for t in tasks:
        path = root / 'state' / 'tasks' / f"{_safe(t['id'])}.json"
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            valid = isinstance(data, dict) and isinstance(data.get('status', ''), str)
            states[t['id']] = data if valid else None
            if not valid:
                damaged.append(t['id'])
        except FileNotFoundError:
            states[t['id']] = {}
        except (OSError, ValueError, UnicodeError):
            states[t['id']] = None
            damaged.append(t['id'])
    if damaged:
        r.problems.append('The progress of task(s) ' + ', '.join(damaged) + ' could not be read.')

    meta = svc.get('plan') if isinstance(svc.get('plan'), dict) else {}
    rev = meta.get('rev')
    pending = _approvals(tasks, {k: v or {} for k, v in states.items()}, recorded, project, rev)
    open_q = [q for q in questions if q.get('status') == 'open']
    running = {tid for tid, s in states.items() if isinstance(s, dict) and isinstance(s.get('job'), dict)}
    engine = _engine(r, svc, heartbeat, now, engine_state)
    first, worked, partial = _work_times(r.events(), now, running, engine['state'] in ('running', 'paused'), heartbeat)

    done_ids = {tid for tid, s in states.items() if isinstance(s, dict) and s.get('status') == 'DONE'}
    out_tasks = []
    for index, t in enumerate(tasks):
        tid = t['id']
        s = states.get(tid)
        known = s is not None
        s = s or {}
        tq = [q for q in questions if q.get('task') == tid]
        t_open = [q for q in tq if q.get('status') == 'open']
        stages = [ap['stage'] for ap in pending if ap['task'] == tid]
        deps = [d for d in _list(t.get('depends_on')) if isinstance(d, str)]
        phase = _phase(s, t_open, stages, all(d in done_ids for d in deps)) if known else UNKNOWN
        verdict = s.get('verdict') if isinstance(s.get('verdict'), str) else None
        gate = _gate_text(r, s) if verdict or s.get('gate_file') else None
        blocked = s.get('blocked') if isinstance(s.get('blocked'), dict) else {}
        counters = s.get('counters') if isinstance(s.get('counters'), dict) else {}
        fix_rounds = counters.get('fix_rounds')
        files = None
        head = s.get('integrated_sha') or s.get('candidate') or s.get('expected_head')
        if isinstance(s.get('changed_files'), list):
            files = [str(f) for f in s['changed_files']]
        elif changed_files is not None and s.get('started') and s.get('base') and head and head != s.get('base'):
            try:
                files = changed_files(root / 'worktrees' / _safe(tid) / 'repo', s.get('base'), head)
            except Exception:
                files = None
        if files is not None:
            files = [clean(f, 300, one_line=True) for f in files[:MAX_FILES]] + (
                [f'... and {len(files) - MAX_FILES} more'] if len(files) > MAX_FILES else [])
        started = first.get(tid)
        if started is None and s.get('started'):
            hist = [h for h in _list(s.get('history')) if isinstance(h, dict)]
            started = _epoch(hist[0].get('ts')) if hist else None
        merged = s.get('integrated_sha') if isinstance(s.get('integrated_sha'), str) else None
        out_tasks.append({
            'id': clean(tid, 80, one_line=True),
            'title': clean(t.get('title') or '', 200, one_line=True),
            'objective': clean(t.get('objective') or t.get('description') or '', one_line=True),
            'phase': phase,
            'level': PHASE_LEVEL.get(phase, 'INFO'),
            'priority': clean(t.get('priority') or '', 20, one_line=True),
            'criteria': [clean(c, 300, one_line=True) for c in _list(t.get('acceptance_criteria')) if str(c).strip()],
            'started': local_time(started, tz),
            'finished': local_time(s.get('done_at'), tz) if phase == DONE else None,
            'time_worked': _time_worked(worked.get(tid), tid in partial),
            'time_partial': tid in partial,
            'fix_rounds': fix_rounds if isinstance(fix_rounds, int) and not isinstance(fix_rounds, bool) else 0,
            'checks': _checks(s, clean),
            'review': None if not verdict else {
                'verdict': VERDICT_TEXT.get(verdict, verdict.replace('_', ' ').lower()),
                'summary': _review_summary(gate, clean)},
            'blocked_reason': ('Its progress could not be read.' if phase == UNKNOWN else
                               clean(blocked.get('reason'), one_line=True) if phase in (BLOCKED, WAITING_YOU) else None),
            'approvals': [STAGE_TEXT.get(st, f'approval for the step {st!r}') for st in stages],
            'questions': [{'id': clean(q.get('id'), 40, one_line=True),
                           'status': q.get('status') if q.get('status') in ('open', 'answered', 'withdrawn') else 'unknown',
                           'question': clean(q.get('problem'), one_line=True),
                           'answer': clean(q.get('answer') if q.get('status') == 'answered' else q.get('decision'), one_line=True),
                           'answered': local_time(q.get('answered_at'), tz)} for q in tq],
            'files': files,
            'merged': merged[:12] if merged else None,
        })
    if not tasks and not plan:
        r.problems.append('There is no plan yet, so there are no tasks to show.')

    counts = {}
    for t in out_tasks:
        counts[t['phase']] = counts.get(t['phase'], 0) + 1
    total = len(out_tasks)
    done = counts.get(DONE, 0)
    progress = {'total': total, 'done': done, 'percent': int(100 * done / total) if total else 0,
                'in_progress': sum(counts.get(p, 0) for p in ACTIVE),
                'waiting_for_you': counts.get(WAITING_YOU, 0),
                'blocked': counts.get(BLOCKED, 0) + counts.get(UNKNOWN, 0),
                'not_started': counts.get(NOT_STARTED, 0) + counts.get(WAITING_TASKS, 0) + counts.get(WAITING_AI, 0),
                'revision': rev if isinstance(rev, int) and not isinstance(rev, bool) else None}

    titles = {t['id']: t.get('title') or '' for t in tasks}
    waiting_q = [{'id': clean(q.get('id'), 40, one_line=True), 'task': clean(q.get('task'), 80, one_line=True),
                  'question': clean(q.get('problem'), one_line=True), 'asked': local_time(q.get('created'), tz),
                  'answer_with': f"ork answer {clean(q.get('id'), 40, one_line=True)} \"your answer\""} for q in open_q]
    waiting_a = [{'id': clean(ap['id'], 40, one_line=True), 'task': clean(ap['task'], 80, one_line=True),
                  'title': clean(titles.get(ap['task'], ''), 200, one_line=True),
                  'asked_for': STAGE_TEXT.get(ap['stage'], f"approval for the step {ap['stage']!r}")} for ap in pending]

    quotas = []
    for sid, sv in sorted(services.items()):
        if not isinstance(sv, dict):
            continue
        status = sv.get('status')
        if status is not None and not isinstance(status, str):
            status = 'UNKNOWN'   # damaged: shown as not available
        when = sv.get('next_attempt') if sv.get('next_attempt') is not None else sv.get('until')
        quotas.append({'service': clean(sid, 60, one_line=True),
                       'state': 'available' if status in (None, 'AVAILABLE') else SERVICE_TEXT.get(status, 'not available'),
                       'renews': None if status in (None, 'AVAILABLE') else local_time(when, tz),
                       'level': 'OK' if status in (None, 'AVAILABLE') else 'ERROR' if status == 'REQUIRES_HUMAN' else 'WARN'})

    order = sorted(range(len(tasks)), key=lambda i: _priority_key(plan, tasks[i]))
    next_up = [{'id': out_tasks[i]['id'], 'title': out_tasks[i]['title']} for i in order
               if out_tasks[i]['phase'] == NOT_STARTED][:NEXT_UP]

    meta_project = project.get('project') if isinstance(project.get('project'), dict) else {}
    name = (meta_project.get('name') or meta_project.get('id') or svc.get('project_name') or root.name)
    return {'schema': SCHEMA, 'project': clean(name, 120, one_line=True), 'folder': clean(str(root), 400, one_line=True),
            'generated': local_time(now, tz), 'engine': engine,
            'progress': progress, 'tasks': out_tasks,
            'waiting': {'questions': waiting_q, 'approvals': waiting_a},
            'quotas': quotas, 'next_up': next_up, 'problems': [clean(p, one_line=True) for p in r.problems]}


def collect_all(instances, clock, tz=None, **options):
    """Report of several projects: one section per project. A project that cannot be read at all still
    gets a section that says so."""
    projects = []
    for inst in instances:
        try:
            projects.append(collect(inst, clock, tz, **options))
        except Exception as ex:   # never lose the other projects because of one
            clean = _Cleaner(options.get('home') or _home())
            projects.append({'schema': SCHEMA, 'project': clean(Path(inst).name, 120, one_line=True),
                             'folder': clean(str(inst), 400, one_line=True), 'generated': local_time(_now(clock), tz),
                             'engine': {'state': 'unknown', 'text': 'Unknown', 'reason': 'the project could not be read', 'level': 'ERROR'},
                             'progress': {'total': 0, 'done': 0, 'percent': 0, 'in_progress': 0, 'waiting_for_you': 0,
                                          'blocked': 0, 'not_started': 0, 'revision': None},
                             'tasks': [], 'waiting': {'questions': [], 'approvals': []}, 'quotas': [], 'next_up': [],
                             'problems': [clean(f'The report of this project could not be made ({type(ex).__name__}).', one_line=True)]})
    return {'schema': SCHEMA, 'generated': local_time(_now(clock), tz), 'projects': projects}


def _home():
    try:
        return Path.home()
    except (RuntimeError, KeyError, OSError):
        return None


def _projects(model):
    return model['projects'] if isinstance(model, dict) and 'projects' in model else [model]


# --- terminal -----------------------------------------------------------------------------------

COLORS = {'OK': 32, 'INFO': None, 'WARN': 33, 'ERROR': 31, 'QUESTION': 34}


def use_color(stream=None, env=None):
    """Colours only for a terminal and without NO_COLOR (on Windows only if the console accepts them)."""
    env = os.environ if env is None else env
    stream = sys.stdout if stream is None else stream
    if 'NO_COLOR' in env:
        return False
    try:
        if not stream.isatty():
            return False
    except (AttributeError, ValueError, OSError):
        return False
    if sys.platform == 'win32':
        try:
            from ..ui.term import _enable_vt
            return _enable_vt(stream)
        except Exception:
            return False
    return True


def render_terminal(model, color=None, stream=None, env=None):
    """Lines for the terminal. ``color``: True/False, or None to decide from ``stream`` and ``NO_COLOR``."""
    if color is None:
        color = use_color(stream, env)

    def paint(text, level):
        code = COLORS.get(level)
        return f'\033[{code}m{text}\033[0m' if color and code else text

    out = []
    for n, p in enumerate(_projects(model)):
        if n:
            out.append('')
        out.append(paint(f"Project: {p['project']}", None) + (f"  (report of {p['generated']})" if p.get('generated') else ''))
        e = p['engine']
        out.append(paint(f"Orkestrator: {e['text'].lower()}, {e['reason']}", e.get('level')))
        g = p['progress']
        out.append(f"Plan: {g['done']} of {g['total']} tasks done ({g['percent']}%)"
                   f" · {g['in_progress']} in progress · {g['waiting_for_you']} waiting for you"
                   f" · {g['blocked']} blocked · {g['not_started']} not started")
        for prob in p['problems']:
            out.append(paint(f'Note: {prob}', 'WARN'))
        w = p['waiting']
        if w['questions'] or w['approvals']:
            out.append('')
            out.append(paint(f"Waiting for you: {len(w['questions'])} question(s), {len(w['approvals'])} approval(s)", 'QUESTION'))
            for q in w['questions']:
                about = f"Task {q['task']}" if q.get('task') else 'General'
                out.append(paint(f"  {q['id']}  {about}: {q['question']}", 'QUESTION'))
                out.append(f"     Answer with: {q['answer_with']}")
            for a in w['approvals']:
                out.append(paint(f"  {a['id']}  Task {a['task']} \"{a['title']}\": {a['asked_for']}", 'QUESTION'))
                out.append('     Give it with: ork menu, then choice 4')
        if p['tasks']:
            out.append('')
            out.append('Tasks:')
        for t in p['tasks']:
            out.append(paint(f"  [{t['phase']}] {t['id']} {t['title']}", t['level']))
            if t['objective']:
                out.append(f"     Goal: {t['objective']}")
            when = []
            if t['started']:
                when.append(f"started {t['started']}")
            if t['finished']:
                when.append(f"finished {t['finished']}")
            if t['time_worked']:
                when.append(f"worked {t['time_worked']}")
            if t['fix_rounds']:
                when.append(f"{t['fix_rounds']} correction round(s)")
            if when:
                out.append('     ' + ' · '.join(when))
            if t['checks']['result']:
                out.append(paint(f"     Tests: {t['checks']['text']}", 'OK' if t['checks']['result'] == 'passed' else 'WARN'))
            if t['review']:
                out.append(f"     Review: {t['review']['verdict']}" + (f" — {t['review']['summary']}" if t['review']['summary'] else ''))
            if t['blocked_reason']:
                out.append(paint(f"     Why: {t['blocked_reason']}", t['level']))
            if t['merged']:
                out.append(paint(f"     Merged into the project (version {t['merged']})", 'OK'))
            if t['files']:
                shown = t['files'][:5]
                out.append(f"     Files changed: {', '.join(shown)}" + (f" and {len(t['files']) - 5} more" if len(t['files']) > 5 else ''))
        if p['quotas']:
            out.append('')
            out.append('AI services:')
            for q in p['quotas']:
                out.append(paint(f"  {q['service']}: {q['state']}" + (f", available again at {q['renews']}" if q['renews'] else ''), q['level']))
        if p['next_up']:
            out.append('')
            out.append('Next up: ' + ', '.join(f"{t['id']} {t['title']}" for t in p['next_up']))
    return '\n'.join(out) + '\n'


# --- markdown -----------------------------------------------------------------------------------

_MD_SPECIAL = re.compile(r'([\\`*_\[\]#|~])')


def md(text):
    """Text safe inside Markdown on GitHub: no formatting, links, HTML or table breaks from the data."""
    text = '' if text is None else str(text)
    text = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    text = _MD_SPECIAL.sub(r'\\\1', text)
    return ' '.join(text.split())


def render_markdown(model):
    out = []
    projects = _projects(model)
    if 'projects' in model:
        out += ['# Progress report', '', f"Report of {md(model.get('generated'))}", '']
    level = '##' if 'projects' in model else '#'
    for p in projects:
        out += [f"{level} Progress: {md(p['project'])}", '']
        e, g = p['engine'], p['progress']
        out += [f"- Report of: {md(p['generated'])}",
                f"- Orkestrator: **{md(e['text'])}** — {md(e['reason'])}",
                f"- Plan: **{g['done']} of {g['total']}** tasks done ({g['percent']}%) · {g['in_progress']} in progress · "
                f"{g['waiting_for_you']} waiting for you · {g['blocked']} blocked · {g['not_started']} not started", '']
        if p['problems']:
            out += [f'{level}# Notes', '']
            out += [f'- {md(x)}' for x in p['problems']] + ['']
        w = p['waiting']
        out += [f'{level}# Waiting for you', '']
        if not (w['questions'] or w['approvals']):
            out += ['Nothing is waiting for you.', '']
        for q in w['questions']:
            about = f"task {md(q['task'])}" if q.get('task') else 'general'
            out.append(f"- **{md(q['id'])}** ({about}, asked {md(q['asked'] or '-')}): {md(q['question'])}")
            out.append(f"  - Answer with: `{q['answer_with'].replace('`', '')}`")
        for a in w['approvals']:
            out.append(f"- **{md(a['id'])}** (task {md(a['task'])} \"{md(a['title'])}\"): {md(a['asked_for'])}")
            out.append('  - Give it with: `ork menu`, then choice 4')
        if w['questions'] or w['approvals']:
            out.append('')
        out += [f'{level}# Tasks', '']
        if not p['tasks']:
            out += ['No tasks yet.', '']
        if p['tasks']:
            out += ['| Task | State | Tests | Review |', '| --- | --- | --- | --- |']
            for t in p['tasks']:
                out.append(f"| {md(t['id'])} {md(t['title'])} | {md(t['phase'])} | {md(t['checks']['text'])} | "
                           f"{md(t['review']['verdict']) if t['review'] else '-'} |")
            out.append('')
        for t in p['tasks']:
            out += [f"{level}## {md(t['id'])} — {md(t['title'])}", '', f"- State: **{md(t['phase'])}**"]
            if t['objective']:
                out.append(f"- Goal: {md(t['objective'])}")
            if t['priority']:
                out.append(f"- Priority: {md(t['priority'])}")
            out.append(f"- Started: {md(t['started'] or '-')} · finished: {md(t['finished'] or '-')} · "
                       f"time worked: {md(t['time_worked'] or '-')} · correction rounds: {t['fix_rounds']}")
            checks = ', '.join(f"{md(c['name'])} {'passed' if c['passed'] else 'failed' if c['passed'] is False else 'unknown'}"
                               for c in t['checks']['items'])
            out.append(f"- Tests: {md(t['checks']['text'])}" + (f" ({checks})" if checks else ''))
            if t['review']:
                out.append(f"- Review: {md(t['review']['verdict'])}" + (f" — {md(t['review']['summary'])}" if t['review']['summary'] else ''))
            if t['blocked_reason']:
                out.append(f"- Why: {md(t['blocked_reason'])}")
            for a in t['approvals']:
                out.append(f"- Waiting for {md(a)}")
            if t['merged']:
                out.append(f"- Merged into the project: version `{t['merged']}`")
            if t['criteria']:
                out.append('- Acceptance criteria:')
                out += [f'  - {md(c)}' for c in t['criteria']]
            if t['questions']:
                out.append('- Questions:')
                for q in t['questions']:
                    line = f"  - {md(q['id'])} ({md(q['status'])}): {md(q['question'])}"
                    if q['answer']:
                        line += f" — answer: {md(q['answer'])}"
                    out.append(line)
            if t['files'] is not None:
                out.append('- Files changed:' + ('' if t['files'] else ' none'))
                out += [f'  - {md(f)}' for f in t['files']]
            out.append('')
        if p['quotas']:
            out += [f'{level}# AI services', '']
            out += [f"- {md(q['service'])}: {md(q['state'])}" + (f", available again at {md(q['renews'])}" if q['renews'] else '')
                    for q in p['quotas']] + ['']
        out += [f'{level}# Next up', '']
        out += ([f"- {md(t['id'])} {md(t['title'])}" for t in p['next_up']] or ['Nothing else is planned.']) + ['']
    return '\n'.join(out).rstrip('\n') + '\n'


# --- html ---------------------------------------------------------------------------------------

CSS = ('body{font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;margin:1.5rem auto;max-width:60rem;'
       'padding:0 1rem;color:#1d1d1f;background:#fff}h1{font-size:1.6rem}h2{font-size:1.3rem;margin-top:2rem;'
       'border-bottom:1px solid #ddd}h3{font-size:1.1rem;margin:1.2rem 0 .3rem}table{border-collapse:collapse;width:100%}'
       'td,th{padding:.35rem .5rem;border-bottom:1px solid #e3e3e3;text-align:left;vertical-align:top}th{background:#f4f4f4}'
       '.OK{color:#18794e}.WARN{color:#8a5a00}.ERROR{color:#c0262d}.QUESTION{color:#1f5fbf}.INFO{color:#1d1d1f}'
       '.task{border:1px solid #e3e3e3;border-radius:6px;padding:.4rem .9rem;margin:.8rem 0;break-inside:avoid}'
       '.muted{color:#666}.bar{background:#eee;border-radius:4px;height:.7rem;overflow:hidden}'
       '.bar span{display:block;height:100%;background:#18794e}code{font-family:ui-monospace,Consolas,monospace}'
       '@media print{body{margin:0;max-width:none;font-size:11pt}.task{page-break-inside:avoid}a{color:inherit}}')


def render_html(model):
    e = lambda x: html.escape('' if x is None else str(x), quote=True)  # noqa: E731
    projects = _projects(model)
    multi = 'projects' in model
    title = 'Progress report' if multi else f"Progress: {projects[0]['project']}"
    out = ['<!doctype html>', '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">', f'<title>{e(title)}</title>',
           f'<style>{CSS}</style></head><body>']
    if multi:
        out.append(f"<h1>Progress report</h1><p class=\"muted\">Report of {e(model.get('generated'))}</p>")
    h = 'h2' if multi else 'h1'
    sub = 'h3' if multi else 'h2'
    for p in projects:
        en, g = p['engine'], p['progress']
        out.append(f"<section><{h}>Progress: {e(p['project'])}</{h}>")
        out.append(f"<p class=\"muted\">Report of {e(p['generated'])}</p>")
        out.append(f"<p class=\"{e(en.get('level'))}\">Orkestrator: <b>{e(en['text'])}</b> — {e(en['reason'])}</p>")
        out.append(f"<p>Plan: <b>{g['done']} of {g['total']}</b> tasks done ({g['percent']}%) · {g['in_progress']} in progress · "
                   f"{g['waiting_for_you']} waiting for you · {g['blocked']} blocked · {g['not_started']} not started</p>"
                   f"<div class=\"bar\" role=\"img\" aria-label=\"{g['percent']}% done\"><span style=\"width:{g['percent']}%\"></span></div>")
        if p['problems']:
            out.append(f'<{sub}>Notes</{sub}><ul>' + ''.join(f'<li class="WARN">{e(x)}</li>' for x in p['problems']) + '</ul>')
        w = p['waiting']
        out.append(f'<{sub}>Waiting for you</{sub}>')
        if not (w['questions'] or w['approvals']):
            out.append('<p>Nothing is waiting for you.</p>')
        else:
            out.append('<ul>')
            for q in w['questions']:
                about = f"task {e(q['task'])}" if q.get('task') else 'general'
                out.append(f"<li class=\"QUESTION\"><b>{e(q['id'])}</b> ({about}, asked {e(q['asked'] or '-')}): {e(q['question'])}"
                           f"<br><span class=\"muted\">Answer with: <code>{e(q['answer_with'])}</code></span></li>")
            for a in w['approvals']:
                out.append(f"<li class=\"QUESTION\"><b>{e(a['id'])}</b> (task {e(a['task'])} &quot;{e(a['title'])}&quot;): "
                           f"{e(a['asked_for'])}<br><span class=\"muted\">Give it with: <code>ork menu</code>, then choice 4</span></li>")
            out.append('</ul>')
        out.append(f'<{sub}>Tasks</{sub}>')
        if not p['tasks']:
            out.append('<p>No tasks yet.</p>')
        else:
            out.append('<table><tr><th>Task</th><th>State</th><th>Tests</th><th>Review</th></tr>')
            for t in p['tasks']:
                out.append(f"<tr><td>{e(t['id'])} {e(t['title'])}</td><td class=\"{e(t['level'])}\">{e(t['phase'])}</td>"
                           f"<td>{e(t['checks']['text'])}</td><td>{e(t['review']['verdict']) if t['review'] else '-'}</td></tr>")
            out.append('</table>')
        for t in p['tasks']:
            out.append(f"<div class=\"task\"><h4>{e(t['id'])} — {e(t['title'])}</h4><ul>")
            out.append(f"<li>State: <b class=\"{e(t['level'])}\">{e(t['phase'])}</b></li>")
            if t['objective']:
                out.append(f"<li>Goal: {e(t['objective'])}</li>")
            if t['priority']:
                out.append(f"<li>Priority: {e(t['priority'])}</li>")
            out.append(f"<li>Started: {e(t['started'] or '-')} · finished: {e(t['finished'] or '-')} · "
                       f"time worked: {e(t['time_worked'] or '-')} · correction rounds: {e(t['fix_rounds'])}</li>")
            checks = ', '.join(f"{e(c['name'])} {'passed' if c['passed'] else 'failed' if c['passed'] is False else 'unknown'}"
                               for c in t['checks']['items'])
            out.append(f"<li>Tests: {e(t['checks']['text'])}" + (f" ({checks})" if checks else '') + '</li>')
            if t['review']:
                out.append(f"<li>Review: {e(t['review']['verdict'])}" + (f" — {e(t['review']['summary'])}" if t['review']['summary'] else '') + '</li>')
            if t['blocked_reason']:
                out.append(f"<li class=\"{e(t['level'])}\">Why: {e(t['blocked_reason'])}</li>")
            for a in t['approvals']:
                out.append(f"<li class=\"QUESTION\">Waiting for {e(a)}</li>")
            if t['merged']:
                out.append(f"<li class=\"OK\">Merged into the project: version <code>{e(t['merged'])}</code></li>")
            if t['criteria']:
                out.append('<li>Acceptance criteria:<ul>' + ''.join(f'<li>{e(c)}</li>' for c in t['criteria']) + '</ul></li>')
            if t['questions']:
                out.append('<li>Questions:<ul>' + ''.join(
                    f"<li>{e(q['id'])} ({e(q['status'])}): {e(q['question'])}" + (f" — answer: {e(q['answer'])}" if q['answer'] else '') + '</li>'
                    for q in t['questions']) + '</ul></li>')
            if t['files'] is not None:
                out.append('<li>Files changed:' + (' none' if not t['files'] else '<ul>' + ''.join(
                    f'<li><code>{e(f)}</code></li>' for f in t['files']) + '</ul>') + '</li>')
            out.append('</ul></div>')
        if p['quotas']:
            out.append(f'<{sub}>AI services</{sub}><ul>' + ''.join(
                f"<li class=\"{e(q['level'])}\">{e(q['service'])}: {e(q['state'])}"
                + (f", available again at {e(q['renews'])}" if q['renews'] else '') + '</li>' for q in p['quotas']) + '</ul>')
        out.append(f'<{sub}>Next up</{sub}>')
        out.append('<ul>' + ''.join(f"<li>{e(t['id'])} {e(t['title'])}</li>" for t in p['next_up']) + '</ul>'
                   if p['next_up'] else '<p>Nothing else is planned.</p>')
        out.append('</section>')
    out.append('</body></html>')
    return '\n'.join(out) + '\n'
