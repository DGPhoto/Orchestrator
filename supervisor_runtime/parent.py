"""The managed parent behind ``ork start`` (V11): one per project, all sharing one installation.

It starts the engine, restarts it after a crash and changes its version between two steps. The rules after a
stop, a refused start, a pause or repeated crashes are those of ``orchestrator/supervisor.py``: a person sees
no difference. What is new is the change of version, which every parent of the installation takes part in:

1. some parent finds a new version (updates.Updater: one acts at a time) and the journal says PENDING;
2. every parent asks its engine to finish the steps in progress and to begin no other (DRAIN, the same
   protocol as the RC7 parent), then waits with the engine stopped (PARKED);
3. when no project has a step in progress the updater selects the new version, and every parent starts it;
4. the new engine starts no step until its parent has seen it ready. If it does not get ready, or crashes soon
   after, that parent goes back to the version before and says so; the updater then goes back for everybody.

Files of a project: ``manager/parent.json`` (this parent, for the others), ``manager/state.json`` (RC7 protocol,
read by the engine: orchestrator/core/managed.py) and ``manager/ready.json`` (written by the engine).

An engine is never killed while it works. The only one that can be ended is a new version that did not become
ready in time: it has not started any step.

Only the standard library; no engine imports.
"""
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .inuse import EngineUse, held
from .local import locked, read, write
from .manager import BACKOFF, PROBATION_SECONDS, SHORT_CRASH
from .releases import engine_env
from .updates import SWITCH_LOCK, WAIT, read_journal, selected_engine, usable_record, version_name

MARK = 'ork'                  # manager/state.json written here, not by the RC7 parent
PARENT_FILE = 'parent.json'
MAX_SHORT_FAILURES = 6
LOOP_SECONDS = 2.0
START_LOOP_SECONDS = 0.2
UPDATE_SECONDS = 5.0          # between two looks at the update journal (the look online is every hour)
SOAK_SECONDS = 60             # a new version must work this long before it is confirmed
ABORT_SECONDS = 60            # a new version that was asked to give up has this long to end
POSTPONE_SECONDS = 900        # an installation that cannot go on (a project cannot be checked) waits this long
EXIT_STOPPED, EXIT_CRASH, EXIT_CONFIG, EXIT_BUSY = 0, 1, 2, 3
CARRIED_OUT = '.carried-out.json'  # a stop carried out that no saved state records (engine, V43)


def _dict(path):
    """Content of a JSON object; {} if missing or unreadable now."""
    try:
        data = read(path, {})
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def live_parent(instance):
    """parent.json of the managed parent that is running for this project, or None."""
    lock = Path(instance) / 'supervisor.lock'
    if not lock.exists() or not locked(lock):
        return None
    data = _dict(Path(instance) / 'manager' / PARENT_FILE)
    return data if data.get('phase') else None


def protected(instance):
    """Paused by the person or for safety: its engine is left as it is until work goes on."""
    svc = _dict(Path(instance) / 'state' / 'service.json')
    return bool(svc.get('paused') or svc.get('safe_mode'))


def trial_health(instances, default, *, clock=time.time, soak=SOAK_SECONDS):
    """``health`` for the Updater: the new version works when every project that is running has worked with it
    for ``soak`` seconds. With no project running, ``default`` (does the version start at all?) decides."""
    def health(record):
        used = waiting = False
        for instance in instances():
            parent = live_parent(instance)
            if parent is None:
                continue
            if parent.get('failed') == record['tag']:
                return False
            if protected(instance):
                continue
            if (parent.get('engine') or {}).get('tag') != record['tag'] or parent['phase'] != 'ACTIVE':
                waiting = True      # a step is ending or the engine is starting; its parent sets the limits
                continue
            beat = _dict(Path(instance) / 'state' / 'heartbeat.json')
            since, epoch = parent.get('active_since'), beat.get('epoch')
            if not all(type(x) in (int, float) for x in (since, epoch)) or clock() - since < soak:
                waiting = True
            elif beat.get('managed_nonce') != parent.get('nonce') or clock() - epoch >= PROBATION_SECONDS:
                return None
            used = True
        if waiting:
            return WAIT
        return True if used else default(record)
    return health


class UpdateWorker:
    """Runs the updater beside the parent: a slow connection never delays the engine or a stop."""

    def __init__(self, updater, results, threaded=True):
        self.updater = updater
        self.results = results          # callable(list of Result)
        self.threaded = threaded
        self.thread = None
        self.done = queue.Queue()

    def busy(self):
        return self.thread is not None and self.thread.is_alive()

    def _work(self, check, activate):
        try:
            results = self.updater.step(check=check, activate=activate)
            if any(r.kind in ('updated', 'up_to_date') for r in results):
                self.updater.prune()
            self.done.put(results)
        except Exception as ex:         # updating is never a reason to stop working
            self.done.put([])
            print('update step failed: ' + type(ex).__name__, file=sys.stderr, flush=True)

    def run(self, check, activate):
        self.collect()
        if self.busy():
            return
        if not self.threaded:
            self._work(check, activate)
            self.collect()
            return
        self.thread = threading.Thread(target=self._work, args=(check, activate), name='updates', daemon=True)
        self.thread.start()

    def collect(self):
        while True:
            try:
                results = self.done.get_nowait()
            except queue.Empty:
                return
            self.results(results)


class ProjectParent:
    """instance: project folder. root: runtime folder of the updates. base: installation folder.
    base_version: version in the base folder. policy: callable() -> object with ``auto`` (look for new versions
    and install them), ``channel`` and ``check_seconds``, read again while running. updater: updates.Updater.
    others: callable() -> the other projects, each with ``busy`` and ``cooperating``. announce: callable(results).
    denial: callable(instance) -> why an automatic restart is not allowed, or None (engine rule).
    """

    def __init__(self, instance, root, base, base_version, *, policy, updater, others, announce, denial, approve_by=None,
                 python=sys.executable, clock=time.time, monotonic=time.monotonic, sleep=time.sleep,
                 spawn=subprocess.Popen, threaded=True):
        self.instance = Path(instance)
        self.root = Path(root)
        self.base = {'tag': 'engine/' + base_version, 'path': str(base), 'base': True}
        self.policy = policy
        self.updater = updater
        self.others = others
        self.denial = denial
        self.approve_by = approve_by
        self.python = python
        self.clock, self.monotonic, self.sleep, self.spawn = clock, monotonic, sleep, spawn
        self.worker = UpdateWorker(updater, announce, threaded)
        self.directory = self.instance / 'manager'
        self.log = self.instance / 'logs' / 'supervisor.log'
        self.phase = 'STARTING'
        self.engine = None              # record being run
        self.failed = None              # tag that did not work in this project
        self.trial = False              # the engine being run is not confirmed yet
        self.nonce = None
        self.active_since = None
        self.proc = None
        self.use = None
        self.started = 0.0              # monotonic
        self.limit = None               # monotonic: end of the wait for a new version, or of the backoff
        self.failures = 0
        self.postponed = 0              # clock: no new drain before this
        self.next_update = 0.0          # monotonic
        self.handled = set()            # requests already there when an engine was last started
        self.result = None              # exit code: the parent has finished

    # -- files
    def note(self, text):
        line = datetime.fromtimestamp(self.clock(), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ ') + text
        print(line, flush=True)
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except OSError:
            pass

    def save(self):
        """Tell the other parents. If it cannot be written they see an older state, or none: they wait."""
        try:
            write(self.directory / PARENT_FILE, {
                'schema': 1, 'pid': os.getpid(), 'phase': self.phase, 'engine': self.engine, 'trial': self.trial,
                'nonce': self.nonce, 'active_since': self.active_since, 'failed': self.failed})
        except OSError as ex:
            self.note('parent state not saved: ' + type(ex).__name__)

    def tell_engine(self, phase, candidate=None):
        write(self.directory / 'state.json', {
            'schema': 1, 'parent': MARK, 'desired': 'RUN', 'phase': phase, 'nonce': self.nonce,
            'candidate': candidate})

    def _forget(self, *names):
        for name in names:
            for attempt in range(8):    # Windows: the engine may be reading it
                try:
                    (self.directory / name).unlink(missing_ok=True)
                    break
                except OSError:
                    self.sleep(.05)

    def service(self):
        return _dict(self.instance / 'state' / 'service.json')

    def stopped_by_person(self):
        svc = self.service()
        return bool(svc.get('stopped_by_operator') or svc.get('stop_requested')
                    or any(name.endswith(CARRIED_OUT) for name in self.requests()))

    def requests(self):
        try:
            return {n for n in os.listdir(self.instance / 'control' / 'inbox') if n.endswith('.json')}
        except OSError:
            return set()

    # -- which version
    def target(self):
        """The version this project should run now."""
        record = selected_engine(self.root)
        if record and record['tag'] == self.failed:
            record = usable_record(read_journal(self.root).get('previous'))
        return record or self.base

    def differs(self, record):
        return self.engine is None or record['path'] != self.engine['path']

    def pending(self):
        """Tag of a version that waits for all the projects to finish their steps, or None."""
        if self.clock() < self.postponed:
            return None
        journal = read_journal(self.root)
        if journal.get('phase') == 'TRIAL' and journal.get('notify') is True:
            chosen = usable_record(journal.get('current'))  # the change stopped halfway, before the selection
            return chosen['tag'] if chosen and chosen['tag'] != self.failed and self.differs(chosen) else None
        if not self.policy().auto:
            return None
        waiting = usable_record(journal.get('pending')) if journal.get('phase') == 'PENDING' else None
        retry = journal.get('install_retry_at')
        if not waiting or (type(retry) in (int, float) and self.clock() < retry):
            return None
        return waiting['tag']

    def together(self):
        """True if every other project is without steps or is run by a parent like this one, which also stops
        between two steps. Waiting for any other would only keep this project from working."""
        try:
            return all(p.busy is False or p.cooperating for p in self.others())
        except Exception:
            return False

    # -- engine
    def launch(self, record, recover=False, locked_already=False):
        if not locked_already:
            with held(self.root / SWITCH_LOCK):  # not while the updater is changing the version
                return self.launch(self.target() if record is None else record, recover, True)
        use = None
        if not record.get('base'):
            use = EngineUse(self.root, record['path'])
            if not use.acquire():       # removed or damaged meanwhile
                record, use = self.base, None
        journal = read_journal(self.root)
        self.trial = journal.get('phase') == 'TRIAL' and (journal.get('current') or {}).get('tag') == record['tag']
        self.engine = {k: record.get(k) for k in ('tag', 'path', 'base')}
        self.use, self.nonce, self.active_since, self.phase = use, uuid.uuid4().hex, None, 'STARTING'
        self.handled = self.requests()
        self._forget('ready.json', 'state.json')
        self.save()
        command = [self.python, '-m', 'orchestrator', '--instance', str(self.instance), 'start',
                   '--parent-token', self.nonce]
        if recover:
            command.append('--recover-only')
        elif self.approve_by:
            command += ['--approve-plan', '--as', self.approve_by]
        self.approve_by = None
        self.started = self.monotonic()
        self.limit = self.started + PROBATION_SECONDS if self.trial else None
        self.note('starting version %s%s' % (version_name(record), ' (new, on trial)' if self.trial else ''))
        try:
            self.proc = self.spawn(command, cwd=record['path'], env=engine_env(record['path']))
        except OSError as ex:
            self.note('the engine could not be started: ' + type(ex).__name__)
            self.proc = None
            self.ended(EXIT_CRASH)

    def ended(self, code):
        """The engine is not running any more: what comes next."""
        phase, was_trial = self.phase, self.trial
        self.proc = None
        if self.use:
            self.use.release()
            self.use = None
        self._forget('state.json')
        if self.stopped_by_person():
            self.note('stopped by the operator (exit %s): no restart' % code)
            return self.finish(EXIT_STOPPED)
        if code == EXIT_BUSY:
            self.note('another engine is already active: this parent ends')
            return self.finish(EXIT_BUSY)
        if was_trial and phase in ('STARTING', 'ACTIVE', 'ABORT'):
            self.failed = self.engine['tag']    # seen by trial_health: the updater goes back for everybody
            self.note('version %s did not work here (exit %s): back to the version before'
                      % (version_name(self.engine), code))
            self.save()
            return self.launch(None)
        if phase == 'DRAIN':
            self.phase = 'PARKED'
            self.save()
            return None
        svc = self.service()
        if code == EXIT_CONFIG:
            denial = self.denial(self.instance)
            if denial and denial != 'no previously installed plan':
                self.note('automatic restart refused: ' + denial)
            else:
                self.hold('configuration or startup refused (exit 2)')
            return self.finish(EXIT_CONFIG)
        if svc.get('safe_mode') or svc.get('paused'):
            self.note('protected or paused: no automatic restart')
            return self.finish(EXIT_STOPPED)
        self.failures = self.failures + 1 if self.monotonic() - self.started < SHORT_CRASH else 1
        if self.failures >= MAX_SHORT_FAILURES:
            self.hold('%d consecutive short crashes' % self.failures)
            return self.finish(EXIT_CRASH)
        delay = BACKOFF[min(self.failures - 1, len(BACKOFF) - 1)]
        self.phase, self.limit = 'BACKOFF', self.monotonic() + delay
        self.save()
        self.note('the engine ended unexpectedly (exit %s): starting again in %d s' % (code, delay))
        return None

    def hold(self, reason):
        try:
            write(self.instance / 'state' / 'supervisor-hold.json',
                  {'reason': reason, 'at': datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(),
                   'consecutive_short_failures': self.failures})
        except OSError:
            pass
        self.note('automatic restart suspended: ' + reason)

    def finish(self, code):
        self.result = code
        self._forget(PARENT_FILE, 'state.json', 'ready.json')

    # -- one step
    def step(self):
        self.update()
        code = self.proc.poll() if self.proc is not None else None
        if self.proc is not None and code is not None:
            self.ended(code)
        elif self.phase == 'STARTING':
            self.starting()
        elif self.phase == 'ACTIVE':
            self.active()
        elif self.phase == 'ABORT' and self.monotonic() >= self.limit:
            self.note('the new version does not end by itself: ending it (it has not started any work)')
            self.proc.terminate()
            self.limit = self.monotonic() + ABORT_SECONDS
        elif self.phase == 'PARKED':
            self.parked()
        elif self.phase == 'BACKOFF':
            self.backoff()

    def update(self):
        policy = self.policy()
        if self.updater.channel != policy.channel:
            self.updater.channel = policy.channel
            self.updater.request_check()
        self.updater.check_seconds = policy.check_seconds
        self.worker.collect()
        if self.monotonic() < self.next_update:
            return
        self.next_update = self.monotonic() + UPDATE_SECONDS
        journal = read_journal(self.root)
        if policy.auto or journal.get('phase') in ('TRIAL', 'ROLLBACK') or journal.get('notify'):
            self.worker.run(policy.auto, policy.auto)

    def starting(self):
        ready = _dict(self.directory / 'ready.json')
        if ready.get('nonce') == self.nonce:
            if not self.trial or ready.get('version') == version_name(self.engine):
                self.tell_engine('ACTIVE')
                self.phase, self.active_since = 'ACTIVE', self.clock()
                self.save()
                return
            self.give_up('it says it is version %s' % ready.get('version'))
        elif self.trial and self.monotonic() >= self.limit:
            self.give_up('it did not become ready in time')

    def give_up(self, reason):
        self.note('version %s: %s' % (version_name(self.engine), reason))
        self.tell_engine('ABORT')
        self.phase, self.limit = 'ABORT', self.monotonic() + ABORT_SECONDS
        self.save()

    def active(self):
        if self.trial and read_journal(self.root).get('phase') not in ('TRIAL', None):
            self.trial = False          # confirmed, or gone back: a later crash is an ordinary one
            self.save()
        if protected(self.instance):
            return
        waiting = self.pending()
        if self.differs(self.target()) or (waiting and self.together()):
            self.note('new version: waiting for the steps in progress to end')
            self.phase, self.trial = 'DRAIN', False
            self.save()
            self.tell_engine('DRAIN', {'tag': waiting or self.target()['tag']})

    def parked(self):
        """The engine is stopped. It starts again as soon as the version is decided, or if there is no
        reason to wait any more; a request of the person (stop, answer, pause) never waits here."""
        asked = self.requests() - self.handled
        with held(self.root / SWITCH_LOCK, wait=0) as got:
            if not got:
                return
            target = self.target()
            if not self.differs(target) and not asked:
                if self.pending():
                    if self.together():
                        return
                    self.postponed = self.clock() + POSTPONE_SECONDS
                    self.note('a project could not be checked: the installation is postponed')
            self.launch(target, locked_already=True)

    def backoff(self):
        if self.requests() or self.monotonic() >= self.limit:
            denial = self.denial(self.instance)  # for example a request that waits: the person decides
            if denial:
                self.note('automatic restart refused: ' + denial)
                return self.finish(EXIT_STOPPED)
        if self.monotonic() >= self.limit:
            self.launch(None, recover=True)

    def begin(self):
        """An explicit start: forget a suspended restart and what an earlier parent left."""
        (self.instance / 'state' / 'supervisor-hold.json').unlink(missing_ok=True)
        old = self.directory / 'state.json'
        if old.exists() and _dict(old).get('parent') != MARK:
            old.replace(self.directory / 'state-rc7.json')  # journal of an RC7 parent, not running now
        self.updater.request_check()
        self.launch(None)

    def run(self):
        """Exit code, like ``supervise``. Call it while holding the project's supervisor.lock."""
        try:
            self.begin()
            while self.result is None:
                self.step()
                if self.result is None:
                    self.sleep(START_LOOP_SECONDS if self.phase == 'STARTING' else LOOP_SECONDS)
        except KeyboardInterrupt:
            self.note('interrupted from the keyboard')
            if self.proc is not None:   # the engine got the same Ctrl+C: it saves its work and ends
                try:
                    self.proc.wait()
                except KeyboardInterrupt:
                    pass
            self.finish(EXIT_CRASH)
        self.worker.collect()
        return self.result
