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

An engine is never killed while it works. The only one that can be ended is one that has not been told to begin:
it has not started any step.

An error on a file never ends the parent and never keeps the project from working. If the folder of the updates
cannot be used, a version already confirmed is started and the update is tried again later; if the parent
cannot write in ``manager/``, the engine is started without this protocol (``linked`` is False): it is restarted
after a crash as usual, but does not change version. A new version is never tried in these conditions.
A start that an error stops halfway is tried again later: this parent never waits for an engine that is not there.

Only the standard library; no engine imports.
"""
import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .inuse import WAIT_SECONDS, EngineUse, held
from .local import locked, pid_exists, read, write
from .manager import BACKOFF, PROBATION_SECONDS, SHORT_CRASH
from .releases import engine_env
from .updates import (LOCK_FILE, SWITCH_LOCK, UNTRIED, WAIT, Result, confirmed_engine, message_damaged,
                      message_detached, message_not_started, message_unreadable, read_journal, selected_engine,
                      usable_record, version_name)

MARK = 'ork'                  # manager/state.json written here, not by the RC7 parent
PARENT_FILE = 'parent.json'
MAX_SHORT_FAILURES = 6
LOOP_SECONDS = 2.0
START_LOOP_SECONDS = 0.2
UPDATE_SECONDS = 5.0          # between two looks at the update journal (the look online is every hour)
SOAK_SECONDS = 60             # a new version must work this long before it is confirmed
ABORT_SECONDS = 60            # a new version that was asked to give up has this long to end
ABORT_TELL_SECONDS = 20       # no message can be written to a new version to give up: then it is ended
ACTIVE_TELL_SECONDS = 40      # the same for the message to begin. Both less than cli.PARENT_WAIT_SECONDS (60),
                              # after which an engine without an answer works by itself
POSTPONE_SECONDS = 900        # an installation that cannot go on (a project cannot be checked) waits this long
DAMAGED_LOOKS = 3             # looks at a damaged service.json, 2 seconds apart, before the parent ends and says so
EXIT_STOPPED, EXIT_CRASH, EXIT_CONFIG, EXIT_BUSY = 0, 1, 2, 3
CARRIED_OUT = '.carried-out.json'  # a stop carried out that no saved state records (engine, V43)


def _print(text, stream):
    """The console may be a file on a full disk (``ork start``) or closed: never a reason to stop."""
    try:
        print(text, file=stream, flush=True)
    except (OSError, ValueError):
        pass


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
    # A file that an earlier parent left, and this one could not replace, says nothing.
    if not isinstance(data.get('engine') or {}, dict):
        return None
    return data if data.get('phase') and pid_exists(data.get('pid')) else None


def protected(instance):
    """Paused by the person or for safety: its engine is left as it is until work goes on."""
    svc = _dict(Path(instance) / 'state' / 'service.json')
    return bool(svc.get('paused') or svc.get('safe_mode'))


def trial_health(instances, default, *, clock=time.time, soak=SOAK_SECONDS):
    """``health`` for the Updater: the new version works when every project that is running has worked with it
    for ``soak`` seconds. With no project at work it is not confirmed: UNTRIED, unless ``default`` (does the
    version start at all? asked once) already says that it does not work."""
    starts = {}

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
        if used:
            return True
        if record['path'] not in starts:
            starts[record['path']] = default(record)
        return False if starts[record['path']] is False else UNTRIED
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
            _print('update step failed: ' + type(ex).__name__, sys.stderr)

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
        self.announce = announce
        self.denial = denial
        self.approve_by = approve_by
        self.python = python
        self.clock, self.monotonic, self.sleep, self.spawn = clock, monotonic, sleep, spawn
        self.worker = UpdateWorker(updater, self.update_results, threaded)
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
        self.blocked = 0                # clock: the folder of the updates could not be used, no change before this
        self.linked = True              # the engine and this parent speak through manager/
        self.unlink = False             # the next engine is started without
        self.unsaved = False            # parent.json could not be written
        self.untold = None              # monotonic: since when a message to the engine cannot be written
        self.recovering = False         # the engine was last started after a crash
        self.again = False              # how to start again if a start stops halfway: True as after a crash
        self.unstarted = 0              # starts in a row that stopped halfway
        self.unread = False             # already said that service.json cannot be read
        self.damaged = 0                # looks in a row that found service.json damaged
        self.trouble = None             # last error of step() written in the log
        self.old_stop = None            # stop already in service.json when an engine was last started
        self.handled = set()            # requests already there when an engine was last started
        self.result = None              # exit code: the parent has finished

    # -- files
    def note(self, text):
        line = datetime.fromtimestamp(self.clock(), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ ') + text
        _print(line, sys.stdout)
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except OSError:
            pass

    def save(self):
        """Tell the other parents. If it cannot be written they see an older state, or none: they wait, and
        step() tries again. True if written."""
        try:
            write(self.directory / PARENT_FILE, {
                'schema': 1, 'pid': os.getpid(), 'phase': self.phase, 'engine': self.engine, 'trial': self.trial,
                'nonce': self.nonce, 'active_since': self.active_since, 'failed': self.failed,
                'postponed': max(self.postponed, self.blocked)})
            self.unsaved = False
        except OSError as ex:
            if not self.unsaved:
                self.note('parent state not saved: ' + type(ex).__name__)
            self.unsaved = True
        return not self.unsaved

    def tell_engine(self, phase, candidate=None):
        """True if the engine can read the message. If not, the caller tries again at the next step and its own
        phase does not change meanwhile."""
        try:
            write(self.directory / 'state.json', {
                'schema': 1, 'parent': MARK, 'desired': 'RUN', 'phase': phase, 'nonce': self.nonce,
                'candidate': candidate})
        except OSError as ex:
            there = _dict(self.directory / 'state.json')
            if there.get('nonce') != self.nonce or there.get('phase') != phase:   # else: an error after the change
                if self.untold is None:
                    self.untold = self.monotonic()
                    self.note('message %s to the engine not written: %s' % (phase, type(ex).__name__))
                return False
        self.untold = None
        return True

    def untold_for(self, seconds):
        return self.untold is not None and self.monotonic() - self.untold >= seconds

    def terminate(self):
        """Only for an engine that has not been told to begin."""
        try:
            self.proc.terminate()
        except OSError:             # it has just ended
            pass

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

    def stop_seen(self):
        """What tells one stop from another. An engine that starts clears it and changes ``started``."""
        svc = self.service()
        return svc.get('started'), svc.get('stopped_at'), {n for n in self.requests() if n.endswith(CARRIED_OUT)}

    def requests(self):
        try:
            return {n for n in os.listdir(self.instance / 'control' / 'inbox') if n.endswith('.json')}
        except OSError:
            return set()

    def stop_waits(self):
        """The person asked for a stop that no engine has received."""
        inbox = self.instance / 'control' / 'inbox'
        return any(_dict(inbox / name).get('cmd') == 'stop' for name in self.requests())

    def refusal(self):
        """(known, why an automatic restart is not allowed or None). known is False if the state of the project
        cannot be read now: then nothing is decided, and it is looked at again later. A damaged file does not
        repair itself (it is always written whole): ``damaged`` counts the looks, see hopeless()."""
        try:
            denial = self.denial(self.instance)
        except (ValueError, AttributeError, RecursionError) as ex:  # AttributeError: not a JSON object
            self.damaged += 1
            self.note('state of the project damaged: ' + type(ex).__name__)
            return False, None
        except OSError as ex:
            self.damaged = 0
            if not self.unread:
                self.unread = True
                self.note('state of the project not readable: ' + type(ex).__name__)
                self.announce([Result('unreadable', message_unreadable())])
            return False, None
        self.unread, self.damaged = False, 0
        return True, denial

    def hopeless(self):
        """service.json is damaged: end, so that ``ork start`` and the log say what the person has to do. A
        stop that waits is obeyed all the same."""
        self.announce([Result('damaged', message_damaged())])
        if self.stop_waits():
            return self.finish(EXIT_STOPPED)
        self.hold('state/service.json is damaged')
        return self.finish(EXIT_CONFIG)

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

    def update_results(self, results):
        self.announce(results)
        if results and results[-1].kind == 'retry_later' and self.phase in ('DRAIN', 'PARKED'):
            # The installation did not happen, for a reason that is not a step in progress: work meanwhile.
            self.postponed = max(self.postponed, results[-1].next_check or 0)

    # -- the folder of the updates may be impossible to use: no permission, disk full, file in use
    def unavailable(self, ex):
        self.blocked = self.clock() + POSTPONE_SECONDS
        self.note('the folder of the updates cannot be used: ' + type(ex).__name__)
        self.announce([self.updater.report_local(ex)])

    @contextmanager
    def switch(self, wait):
        """switch.lock: True if held, False if another program has it, None if it cannot be used now."""
        lock = held(self.root / SWITCH_LOCK, wait=wait)
        try:
            got = lock.__enter__()
        except OSError as ex:
            self.unavailable(ex)
            yield None
            return
        try:
            yield got
        finally:
            lock.__exit__(None, None, None)

    def can_change(self):
        """Before the engine is asked to stop for another version: could that version be installed and started?"""
        with self.switch(0) as got:
            if not got:
                return False
        try:
            with held(self.root / LOCK_FILE, wait=0):
                pass
            record = self.target()
            if not record.get('base'):
                use = EngineUse(self.root, record['path'])
                use.acquire()
                use.release()
        except OSError as ex:
            self.unavailable(ex)
            return False
        return True

    def confirmed(self):
        """A version that has already worked: during a trial, the one before it."""
        return confirmed_engine(self.root) or self.base

    def on_trial(self, record):
        journal = read_journal(self.root)
        return journal.get('phase') == 'TRIAL' and (journal.get('current') or {}).get('tag') == record['tag']

    # -- engine
    def launch(self, recover=False):
        # Not while the updater is changing the version. If that cannot be known, a confirmed version is safe.
        self.again = recover
        try:
            with self.switch(WAIT_SECONDS) as got:
                self.start_engine(self.target() if got else self.confirmed(), recover)
        except OSError as ex:
            self.not_started(ex)

    def not_started(self, ex=None):
        """An error stopped a start (or the end of an engine) halfway: start again later, however many times it
        takes. Without this the parent would wait for ever for an engine that is not there."""
        cause = type(ex).__name__ if ex else 'interrupted'
        if self.proc is not None or self.result is not None:    # the error came after the decision
            return self.note('after the start of the engine: ' + cause)
        self.release()
        self.unstarted += 1
        delay = BACKOFF[min(self.unstarted, len(BACKOFF)) - 1]
        self.phase, self.trial, self.limit = 'BACKOFF', False, self.monotonic() + delay
        self.note('start not completed (%s): starting again in %d s' % (cause, delay))
        if self.stop_waits():
            self.note('a stop was requested: no restart')
            return self.finish(EXIT_STOPPED)
        self.handled = self.requests()
        self.save()
        if self.unstarted == 1:
            self.announce([Result('not_started', message_not_started())])

    def release(self):
        use, self.use = self.use, None
        if use:
            try:
                use.release()
            except OSError as ex:
                self.note('use of the version not released: ' + type(ex).__name__)

    def register(self, record):
        """(record to start, its registered use or None)."""
        if record.get('base'):
            return record, None
        use = EngineUse(self.root, record['path'])
        try:
            return (record, use) if use.acquire() else (self.base, None)    # removed or damaged meanwhile
        except OSError as ex:
            self.unavailable(ex)        # not registered, but the version selected or confirmed is not removed
            return (self.confirmed() if self.on_trial(record) else record), None

    def start_engine(self, record, recover=False):
        """Call it while holding switch.lock, or with a confirmed version. After an OSError: not_started()."""
        self.again = recover
        record, self.use = self.register(record)
        self.trial = self.on_trial(record)
        self.nonce, self.active_since, self.phase = uuid.uuid4().hex, None, 'STARTING'
        self.engine = {k: record.get(k) for k in ('tag', 'path', 'base')}
        self.handled, self.old_stop, self.untold = self.requests(), self.stop_seen(), None
        self._forget('ready.json', 'state.json')
        self.linked = self.save() and not self.unlink
        self.unlink = False
        if not self.linked:
            if self.trial:              # it could not be watched
                self.release()
                record, self.use = self.register(self.confirmed())
                self.trial = False
                self.engine = {k: record.get(k) for k in ('tag', 'path', 'base')}
            self.phase, self.active_since = 'ACTIVE', self.clock()
            self._forget(PARENT_FILE)   # for the other parents this project does not take part
            self.announce([Result('detached', message_detached())])
        self.recovering = recover
        command = [self.python, '-m', 'orchestrator', '--instance', str(self.instance), 'start']
        if self.linked:
            command += ['--parent-token', self.nonce]
        if recover:
            command.append('--recover-only')
        elif self.approve_by:
            command += ['--approve-plan', '--as', self.approve_by]
        if recover or not self.linked:
            self.approve_by = None      # else kept until the engine has started: a new version may fail before
        self.started = self.monotonic()
        self.limit = self.started + PROBATION_SECONDS if self.trial else None
        self.note('starting version %s%s' % (version_name(record), ' (new, on trial)' if self.trial else ''))
        try:
            self.proc = self.spawn(command, cwd=record['path'], env=engine_env(record['path']))
            self.unstarted = 0
        except OSError as ex:
            self.note('the engine could not be started: ' + type(ex).__name__)
            self.proc = None
            self.ended(EXIT_CRASH)

    def ended(self, code):
        """The engine is not running any more: what comes next."""
        phase, was_trial = self.phase, self.trial
        self.proc, self.again = None, True
        self.release()
        self._forget('state.json')
        if self.unlink:                 # ended by this parent, before any work: started again without messages
            return self.launch(self.recovering)
        # A new version that crashes at once leaves in the file the stop of an earlier day: not a stop of now.
        if self.stopped_by_person() and not (was_trial and self.stop_seen() == self.old_stop):
            self.note('stopped by the operator (exit %s): no restart' % code)
            return self.finish(EXIT_STOPPED)
        if code == EXIT_BUSY:
            self.note('another engine is already active: this parent ends')
            return self.finish(EXIT_BUSY)
        if was_trial and phase in ('STARTING', 'ACTIVE', 'ABORT'):
            self.failed = self.engine['tag']    # seen by trial_health: the updater goes back for everybody
            self.note('version %s did not work here (exit %s): back to the version before'
                      % (version_name(self.engine), code))
            self.next_update = 0        # the updater goes back now
            self.save()
            return self.launch()
        if phase == 'DRAIN':
            self.phase = 'PARKED'
            self.save()
            return None
        svc = self.service()
        if code == EXIT_CONFIG:
            known, denial = self.refusal()
            if known:                   # else backoff() decides, when the state can be read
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
        if self.damaged:                # not a reason to wait long: look again at the next steps
            delay = 0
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
        try:
            self.update()
        except OSError as ex:           # the updates never keep this parent from following its engine
            self.not_completed('look at the updates', ex)
        if self.unsaved and self.linked:
            self.save()
        code = self.proc.poll() if self.proc is not None else None
        if self.proc is None and self.phase not in ('PARKED', 'BACKOFF'):
            self.not_started()          # an error came in the middle of ended()
        elif self.proc is not None and code is not None:
            self.ended(code)
        elif self.phase == 'STARTING':
            self.starting()
        elif self.phase == 'ACTIVE':
            self.active()
        elif self.phase == 'ABORT' and self.monotonic() >= self.limit:
            self.note('the new version does not end by itself: ending it (it has not started any work)')
            self.terminate()
            self.limit = self.monotonic() + ABORT_SECONDS
        elif self.phase == 'PARKED':
            self.parked()
        elif self.phase == 'BACKOFF':
            self.backoff()

    def not_completed(self, what, ex):
        text = '%s not completed: %s' % (what, type(ex).__name__)
        if text != self.trouble:        # not the same line at every step
            self.trouble = text
            self.note(text)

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
        if self.unlink:
            return                      # it is ending
        ready = _dict(self.directory / 'ready.json')
        if ready.get('nonce') == self.nonce:
            self.approve_by = None      # the plan is installed
            if not self.trial or ready.get('version') == version_name(self.engine):
                if not self.tell_engine('ACTIVE'):
                    if self.untold_for(ACTIVE_TELL_SECONDS):
                        self.note('the engine cannot be told to begin: starting it again without messages')
                        self.unlink = True
                        self.terminate()
                    return
                self.phase, self.active_since = 'ACTIVE', self.clock()
                self.save()
                return
            self.give_up('it says it is version %s' % ready.get('version'))
        elif self.trial and self.monotonic() >= self.limit:
            self.give_up('it did not become ready in time')

    def give_up(self, reason):
        first = self.untold is None
        told = self.tell_engine('ABORT')
        if first:
            self.note('version %s: %s' % (version_name(self.engine), reason))
        if not told:
            if not self.untold_for(ABORT_TELL_SECONDS):
                return                  # starting() comes here again
            self.terminate()
        self.phase, self.limit = 'ABORT', self.monotonic() + ABORT_SECONDS
        self.save()

    def active(self):
        if self.trial and read_journal(self.root).get('phase') not in ('TRIAL', None):
            self.trial = False          # confirmed, or gone back: a later crash is an ordinary one
            self.save()
        if not self.linked:
            return
        if protected(self.instance):
            if self.trial and self.active_since is not None:
                self.active_since = None    # a pause is not work: the trial begins when it ends
                self.save()
            return
        if self.active_since is None:
            self.active_since = self.clock()
            self.save()
        if self.clock() < self.blocked:
            return
        waiting = self.pending()
        if (self.differs(self.target()) or (waiting and self.together())) and self.can_change():
            if not self.tell_engine('DRAIN', {'tag': waiting or self.target()['tag']}):
                return
            self.note('new version: waiting for the steps in progress to end')
            self.phase, self.trial = 'DRAIN', False
            self.save()

    def parked(self):
        """The engine is stopped. It starts again as soon as the version is decided, or if there is no
        reason to wait any more; a request of the person (stop, answer, pause) never waits here."""
        try:
            self.leave_parked()
        except OSError as ex:
            self.again = False
            self.not_started(ex)

    def leave_parked(self):
        if self.stopped_by_person():    # service.json could not be read when the engine ended
            self.note('stopped by the operator: no restart')
            return self.finish(EXIT_STOPPED)
        asked = self.requests() - self.handled
        with self.switch(0) as got:
            if got is None:
                return self.start_engine(self.confirmed())
            if not got:
                return
            target = self.target()
            if not self.differs(target) and not asked:
                if self.pending():
                    if self.together():
                        return
                    self.postponed = self.clock() + POSTPONE_SECONDS
                    self.note('a project could not be checked: the installation is postponed')
            self.start_engine(target)

    def backoff(self):
        late = self.monotonic() >= self.limit
        if not self.again:              # not after a crash: the start of the person, or of another version
            if late or self.requests() - self.handled:
                self.launch()
            return
        if self.requests() or late:
            known, denial = self.refusal()  # for example a request that waits: the person decides
            if self.damaged and (self.damaged >= DAMAGED_LOOKS or self.requests()):
                return self.hopeless()
            if denial or (not known and self.requests()):
                self.note('automatic restart refused: ' + (denial or 'a request waits'))
                return self.finish(EXIT_STOPPED)
            if not known:
                return
        if late:
            self.launch(recover=True)

    def begin(self):
        """An explicit start: forget a suspended restart and what an earlier parent left."""
        old = self.directory / 'state.json'
        try:
            (self.instance / 'state' / 'supervisor-hold.json').unlink(missing_ok=True)
            if old.exists() and _dict(old).get('parent') != MARK:
                old.replace(self.directory / 'state-rc7.json')  # journal of an RC7 parent, not running now
        except OSError as ex:
            self.note('files of an earlier start not removed: ' + type(ex).__name__)
        self.updater.request_check()
        self.launch()

    def run(self):
        """Exit code, like ``supervise``. Call it while holding the project's supervisor.lock."""
        try:
            try:
                self.begin()
            except OSError as ex:       # step() starts the engine
                self.not_completed('start of the parent', ex)
            while self.result is None:
                try:
                    self.step()
                except OSError as ex:   # whatever file it was: the engine must not remain without its parent
                    self.not_completed('step of the parent', ex)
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
