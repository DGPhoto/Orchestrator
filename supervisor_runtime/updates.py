"""Automatic engine updates: channels, activation between steps, trial and rollback.

Logic only; the parent process (parent.py), the commands, the menu, the installer and the
activity log use it. Only the standard library; no engine imports.

Storage (all under the runtime root, separate from project folders)::

    <root>/engines/<version>-<sha>/   one immutable folder per release (staged by ReleaseChannel)
    <root>/current.json               which engine folder to start (absent = base installation)
    <root>/update-state.json          update journal (schema 1)
    <root>/update.lock                only one updater acts at a time
    <root>/switch.lock                held for a moment by whoever selects or starts a version
    <root>/uses/, <root>/uses.lock    versions in use (inuse.py)

Running files are never overwritten: a new version is unpacked in its own
folder and the small pointer file `current.json` is replaced atomically.
Programs already running keep their folder until they are restarted; this
works the same way on Windows (files in use cannot be replaced or deleted),
macOS and Linux. Old folders are removed later, and only when no program
uses them any more.
"""
import datetime
import errno
import math
import re
import shutil
import subprocess
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .inuse import GATE as USES_LOCK, held, in_use
from .local import Lock, read, write
from .manager import PROBATION_SECONDS
from .releases import CHANNELS, GitMissing, NotReady, allowed, newer, select_latest, version_key

SCHEMA = 1
STATE_FILE = 'update-state.json'
POINTER_FILE = 'current.json'
LOCK_FILE = 'update.lock'
SWITCH_LOCK = 'switch.lock'
CHECK_SECONDS = 3600          # hourly, as decided for RC7
RETRY_SECONDS = 900           # after a failed check (no network, no permission)
TRIAL_SECONDS = PROBATION_SECONDS
PHASES = ('IDLE', 'PENDING', 'TRIAL', 'ROLLBACK')
WAIT = 'wait'                 # answer of a health check: the trial has not begun yet, the deadline moves
UNTRIED = 'untried'           # the same, and nothing is trying it now: it waits for a project that works
_VERSION_DIR = re.compile(r'^\d+\.\d+\.\d+(?:-rc\d+)?-[0-9a-f]{40,64}$')


# ---------------------------------------------------------------- messages
# Plain English lines for activity.log; the caller adds time and level.

def version_name(record_or_tag):
    tag = record_or_tag.get('tag') if isinstance(record_or_tag, dict) else record_or_tag
    tag = str(tag or '')
    return tag.split('/', 1)[1] if tag.startswith('engine/') else tag


def message_available(version):
    return 'A new version %s is available, it will be installed after the current task.' % version_name(version)


def message_waiting(version, projects=()):
    names = ', '.join(projects)
    tail = ' (busy: %s)' % names if names else ''
    return 'Version %s is waiting for the current task to finish%s.' % (version_name(version), tail)


def message_installing(version):
    return 'Installing version %s. Checking that it works.' % version_name(version)


def message_updated(version):
    return 'Updated to %s.' % version_name(version)


def message_untried(version, previous):
    return ('Version %s is installed and will be tried as soon as a project works with it. If it does not work, '
            'Orchestrator goes back to version %s by itself.'
            % (version_name(version), version_name(previous) or 'previous'))


def message_detached():
    return ('This project works without automatic updates for now, because the folder "manager" of the project could '
            'not be written. Will try again at the next start.')


def message_not_started():
    return ('Orchestrator could not start working on this project, because a file could not be read or written. '
            'It will try again by itself.')


def message_unreadable():
    return ('The engine ended and the saved state of this project (state/service.json) cannot be read now. '
            'Work will start again by itself as soon as it can be read.')


def message_damaged():
    return ('The saved state of this project (state/service.json) is damaged, so Orchestrator cannot work on it. '
            'Put back a good copy of that file, for example from a backup, then run: ork start. '
            'Do not delete the state folder; if you have no copy, ask for help with the technical log.')


def message_rolled_back(version, previous, reason=''):
    why = ' (%s)' % reason if reason else ''
    return ('The update to %s did not work%s. Went back to version %s. '
            'Your projects were not changed.' % (version_name(version), why, version_name(previous) or 'previous'))


def message_rejected(version):
    """The release is wrong, not the computer (V11, M7). Said once."""
    return ('Version %s was not published correctly, so it will not be installed. This is not a problem of your '
            'computer: there is nothing to do.' % version_name(version))


def message_withdrawn(version):
    return 'Version %s was withdrawn by its publisher, so it will not be installed.' % version_name(version)


def format_when(epoch, now=None, tz=None):
    """'16:05' when on the same day as `now`, else '2026-12-24 16:05' (local time unless tz)."""
    when = datetime.datetime.fromtimestamp(epoch, tz)
    if now is not None and datetime.datetime.fromtimestamp(now, tz).date() == when.date():
        return when.strftime('%H:%M')
    return when.strftime('%Y-%m-%d %H:%M')


def message_retry_later(reason, next_check, now=None, tz=None):
    causes = {'network': 'no internet connection or the update server did not answer',
              'refused': 'the update server refused the connection',
              'git': 'the program git was not found; check with: ork doctor',
              'permission': 'no permission to write in the Orchestrator folder',
              'disk': 'the disk is full, or the Orchestrator folder could not be read or written',
              'invalid': 'the new version could not be prepared'}
    return 'Could not check for updates (%s). Will try again at %s.' % (
        causes.get(reason, causes['network']), format_when(next_check, now, tz))


def message_install_later(version, reason, next_check, now=None, tz=None):
    """The new version was found but could not be selected yet (e.g. a file in use)."""
    causes = {'permission': 'no permission to change the Orchestrator folder, or a file is in use',
              'disk': 'the Orchestrator folder could not be written'}
    return 'Version %s could not be installed yet (%s). Will try again at %s.' % (
        version_name(version), causes.get(reason, causes['disk']), format_when(next_check, now, tz))


LEVELS = {'available': 'INFO', 'waiting': 'INFO', 'installing': 'INFO', 'updated': 'OK',
          'rolled_back': 'ERROR', 'retry_later': 'WARN', 'rejected': 'WARN', 'withdrawn': 'INFO',
          'untried': 'INFO', 'detached': 'WARN', 'not_started': 'WARN', 'unreadable': 'WARN',
          'damaged': 'ERROR'}


@dataclass
class Result:
    """Outcome of one updater action.

    kind: up_to_date | not_due | available | waiting | installing | trial | untried |
          updated | rolled_back | retry_later | rejected | withdrawn | locked | unsupported | idle
          and, from parent.py, detached | not_started | unreadable | damaged
    message: text for activity.log ('' = nothing worth logging)
    """
    kind: str
    message: str = ''
    version: str = None
    next_check: float = None
    busy: tuple = field(default_factory=tuple)

    @property
    def level(self):
        return LEVELS.get(self.kind, 'INFO')


# What git writes (with LC_ALL=C) when the problem is not the network (V11, M6).
_GIT_REASONS = (
    ('disk', ('no space left on device', 'disk quota exceeded', 'not enough space', 'input/output error')),
    ('refused', ('authentication failed', 'could not read username', 'could not read password', 'publickey',
                 'repository not found', 'access denied', 'error: 401', 'error: 403', 'error: 404',
                 'terminal prompts disabled')),
    ('permission', ('permission denied', 'read-only file system', 'insufficient permission')),
)


def classify_error(ex):
    if isinstance(ex, PermissionError):
        return 'permission'
    if isinstance(ex, (ValueError, NotReady, zipfile.BadZipFile)):
        return 'invalid'
    if isinstance(ex, GitMissing):
        return 'git'
    if isinstance(ex, OSError) and ex.errno == errno.EROFS:
        return 'permission'
    if isinstance(ex, OSError) and ex.errno in (errno.ENOSPC, errno.EIO, getattr(errno, 'EDQUOT', errno.ENOSPC)):
        return 'disk'
    if isinstance(ex, subprocess.CalledProcessError):
        text = ex.stderr.decode('utf-8', 'replace') if isinstance(ex.stderr, bytes) else str(ex.stderr or '')
        for reason, words in _GIT_REASONS:
            if any(word in text.lower() for word in words):
                return reason
    return 'network'  # OSError, CalledProcessError, TimeoutExpired, anything else from the channel


def classify_local_error(ex):
    """Like classify_error, for files of the runtime folder: the network is never the cause."""
    reason = classify_error(ex)
    return 'disk' if reason == 'network' else reason


# ---------------------------------------------------------------- pointer

class PointerDamaged(ValueError):
    """current.json is there but does not name a version."""


def _load(path):
    try:
        return read(path)
    except RecursionError as ex:
        raise ValueError('not a readable file') from ex


def _epoch(value, default=None):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else default


def _record(value):
    """A record of the journal or of the pointer if well formed, else None."""
    if not isinstance(value, dict):
        return None
    try:
        version_key(value.get('tag'))
    except ValueError:
        return None
    for key in ('path', 'sha'):
        text = value.get(key)
        if text is not None and not (isinstance(text, str) and text and '\0' not in text):
            return None
    return value


def read_pointer(root):
    """The engine record selected in <root>/current.json, or None if there is no such file (base
    installation). OSError: it cannot be read now. PointerDamaged: its content is wrong. Whoever installs,
    goes back or removes versions must never take these two for "no file" (V11, X09)."""
    try:
        data = _load(Path(root) / POINTER_FILE)
    except ValueError as ex:
        raise PointerDamaged(str(ex)) from ex
    if data is None:
        return None
    if _record(data) is None or not data.get('path'):
        raise PointerDamaged('unexpected content')
    return data


def pointer_record(root):
    """Like read_pointer, but None also when the file is unreadable or damaged: only to show something."""
    try:
        return read_pointer(root)
    except (OSError, ValueError):
        return None


def _usable(record):
    """The record if its folder still holds an engine, else None."""
    if record and record.get('path') and (Path(record['path']) / 'orchestrator' / '__init__.py').is_file():
        return record
    return None


def usable_record(value):
    """The same for a value read from a file that may hold anything. None also if the folder cannot be read
    now: nothing could be started from it."""
    try:
        return _usable(_record(value))
    except OSError:
        return None


def usable_pointer(root):
    """pointer_record(root) only if its folder still holds an engine, else None."""
    return _usable(pointer_record(root))


def read_journal(root):
    """The journal, only to look at; {} if it is missing, unreadable or of another schema. The versions in it
    are records or None, whatever the file holds (V11, X12)."""
    try:
        data = _load(Path(root) / STATE_FILE)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get('schema', SCHEMA) != SCHEMA:
        return {}
    return {**data, **{key: _record(data.get(key)) for key in ('current', 'previous', 'pending')}}


def confirmed_engine(root):
    """Version for the commands of the person, or None for the base installation: during a trial the version
    before it, because the commands must work also when the new version does not."""
    journal = read_journal(root)
    if journal.get('phase') in ('TRIAL', 'ROLLBACK'):
        return usable_record(journal.get('previous'))
    return selected_engine(root)


def selected_engine(root):
    """Record of the version to start, or None for the base installation. If current.json cannot be read,
    the journal says which version was in use: a passing problem never starts an older one."""
    try:
        return _usable(read_pointer(root))
    except (OSError, ValueError):
        journal = read_journal(root)
        key = 'previous' if journal.get('phase') in ('TRIAL', 'ROLLBACK') else 'current'
        return usable_record(journal.get(key))


def engine_directory(root, base):
    """Folder to start the engine from: the selected version if usable, else `base`."""
    record = selected_engine(root)
    return Path(record['path']) if record else Path(base)


def _pointer_data(record):
    return {'schema': SCHEMA, 'tag': record['tag'], 'sha': record.get('sha'),
            'version': version_name(record), 'path': str(record['path'])}


def _write_pointer(root, record):
    path = Path(root) / POINTER_FILE
    if record and record.get('path'):
        write(path, _pointer_data(record))
    else:
        path.unlink(missing_ok=True)  # back to the base installation


def forget_selection(root, locked=False):
    """install.py has just put a version in the base folder: from now on that one starts. The versions that
    did not work stay marked. False, and nothing changes, if another program is updating right now.
    ``locked``: the caller already holds update.lock."""
    root = Path(root)
    lock = Lock(root / LOCK_FILE)
    if not locked and not lock.acquire():
        return False
    try:
        old = read_journal(root)
        state = _default_state()
        for key, kind in (('failed', list), ('rejected', dict)):
            if isinstance(old.get(key), kind):
                state[key] = old[key]
        write(root / STATE_FILE, state)
        (root / POINTER_FILE).unlink(missing_ok=True)
    finally:
        lock.release()
    return True


# ---------------------------------------------------------------- updater

def _default_state():
    return {'schema': SCHEMA, 'phase': 'IDLE', 'current': None, 'previous': None, 'pending': None,
            'trial_started': None, 'trial_deadline': None, 'failed': [], 'next_check': 0,
            'last_check': None, 'last_error': None, 'rollback_reason': None, 'announced': None,
            'rejected': {},         # tag -> commit of a release published with a mistake: not tried again
            'install_retry_at': 0,  # the pointer could not be written: do not try again before this
            'switch_failed': False,  # on_switch raised: asked again, and the trial cannot succeed meanwhile
            'notify': False}  # True: on_switch still to be called for the selected engine


class Updater:
    """One step at a time state machine; call `step()` periodically.

    source: object with `tags()` -> [{'tag','sha'}...] and `stage(record)`
            -> record with 'path' (ReleaseChannel, or a fake in tests).
            `stage` raises ValueError when the release itself is wrong.
    current: record or version string of the base installation in use.
    gate: ActivityGate-like object with `report()`; None means no project.
    health: callable(record) -> True (works) / False (broken) / None (not yet known) /
            WAIT (the trial has not begun, for example a step has to finish first) /
            UNTRIED (no project is working: the trial stays open, however long, until one does).
    on_switch: callable(record) after the selected engine changed (restart hook);
               repeated if a crash made it uncertain that it was called, or if it raised.
    """

    def __init__(self, root, source, *, current, channel='stable', gate=None, health=None,
                 on_switch=None, clock=time.time, check_seconds=CHECK_SECONDS,
                 retry_seconds=RETRY_SECONDS, trial_seconds=TRIAL_SECONDS, tz=None):
        if channel not in CHANNELS:
            raise ValueError('unknown update channel: ' + str(channel))
        self.root = Path(root)
        self.source = source
        self.channel = channel
        self.gate = gate
        self.health = health or self.default_health
        self.on_switch = on_switch
        self.clock = clock
        self.check_seconds = check_seconds
        self.retry_seconds = retry_seconds
        self.trial_seconds = trial_seconds
        self.tz = tz
        if isinstance(current, str):
            current = {'tag': current if current.startswith('engine/') else 'engine/' + current,
                       'sha': None, 'path': None}
        version_key(current['tag'])
        self.base = dict(current)
        self.path = self.root / STATE_FILE
        self._retry_at = 0        # also kept in memory: the journal may not be writable
        self._retry_reason = None
        self._install_retry_at = 0  # like install_retry_at, when the journal cannot be written
        self._asked = False       # request_check()
        self._deadline_fixed = False
        self._extra = []          # further results of the present check
        try:
            self.s = self.load()
        except OSError:
            self.s = _default_state()  # step() reads it again and reports the problem

    # -- journal
    def load(self):
        try:
            data = _load(self.path)
        except ValueError:  # damaged journal: keep it aside, start clean, pointer stays authoritative
            aside = self.path.with_name(STATE_FILE + '.damaged-%d' % int(self.clock()))
            try:
                self.path.replace(aside)
            except OSError:
                pass
            data = None
        state = _default_state()
        if isinstance(data, dict):
            if data.get('schema', SCHEMA) != SCHEMA:
                state['unsupported'] = True  # written by a newer version: never overwrite it
                return state
            state.update({k: v for k, v in data.items() if k in state})
            self._clean(state)
        return state

    def _clean(self, state):
        """Wrong types and impossible times never reach the rest of the code (V11, X12)."""
        now = self.clock()
        if state['phase'] not in PHASES:
            state['phase'] = 'IDLE'
        failed = state['failed'] if isinstance(state['failed'], list) else []
        state['failed'] = [t for t in failed if _record({'tag': t})]
        rejected = state['rejected'] if isinstance(state['rejected'], dict) else {}
        state['rejected'] = {t: c for t, c in rejected.items() if isinstance(c, str)}
        for key in ('current', 'previous', 'pending'):
            state[key] = _record(state[key])
        for key in ('last_error', 'rollback_reason', 'announced'):
            state[key] = state[key] if isinstance(state[key], str) else None
        for key in ('notify', 'switch_failed'):
            state[key] = state[key] is True
        state['last_check'] = _epoch(state['last_check'])
        state['trial_started'] = _epoch(state['trial_started'])
        # A time further away than the longest wait: the clock of the computer was moved back.
        for key, wait in (('next_check', max(self.check_seconds, self.retry_seconds)),
                          ('install_retry_at', self.retry_seconds)):
            value = _epoch(state[key], 0)
            state[key] = value if value <= now + wait else 0
        needed = {'PENDING': 'pending', 'TRIAL': 'current'}.get(state['phase'])
        if needed and not (state[needed] or {}).get('path'):
            state['phase'] = 'IDLE'
        deadline = _epoch(state['trial_deadline'])
        if state['phase'] == 'TRIAL' and (deadline is None or deadline > now + self.trial_seconds):
            deadline, self._deadline_fixed = now + self.trial_seconds, True
        state['trial_deadline'] = deadline

    def save(self):
        write(self.path, self.s)

    def current(self):
        """Engine actually started: the pointer if its folder is usable, else the base
        installation (same choice as engine_directory()). To show; decisions use _current()."""
        return usable_pointer(self.root) or self.base

    def _current(self):
        """OSError if the selected version is not known now: nothing must be decided (V11, X09)."""
        return _usable(read_pointer(self.root)) or self.base

    def status(self):
        return {'channel': self.channel, 'phase': self.s['phase'], 'current': version_name(self.current()),
                'pending': version_name(self.s['pending']) if self.s.get('pending') else None,
                'next_check': self.s.get('next_check'), 'last_error': self.s.get('last_error'),
                'failed': list(self.s.get('failed') or [])}

    # -- driver
    def request_check(self):
        """At the next step look for a new version, and install it, whatever the time of the last attempt."""
        self._asked = True

    def look(self):
        """Is there a new version? Result available, up_to_date, retry_later or locked. Nothing is prepared
        and the journal does not change."""
        lock = Lock(self.root / LOCK_FILE)
        try:
            if not lock.acquire():
                return Result('locked')
        except OSError as ex:
            return self._retry(classify_local_error(ex), save=False)
        try:
            self.s = self.load()
            records = [r for r in self.source.tags() if isinstance(r, dict) and _record(r) and r.get('sha')]
            latest = select_latest([r for r in records if r['tag'] not in self.s['failed']
                                    and self.s['rejected'].get(r['tag']) != r['sha']], self.channel)
            if newer(latest, self._current()):
                return Result('available', message_available(latest), version_name(latest))
            return Result('up_to_date')
        except Exception as ex:
            return self._retry(classify_error(ex), save=False)
        finally:
            lock.release()

    def step(self, check=True, activate=True):
        """Run what is due; returns a list of Result (messages may be empty).

        check=False: do not look for new versions. activate=False: do not begin an installation.
        One already begun is always brought to its end."""
        lock = Lock(self.root / LOCK_FILE)
        try:
            got = lock.acquire()
        except OSError as ex:
            return [self._retry(classify_local_error(ex), save=False)]
        if not got:
            return [Result('locked')]
        results = []
        try:
            self._step(results, check, activate)
        except OSError as ex:  # runtime folder not readable or writable: never block, never guess
            reason = classify_local_error(ex)
            try:
                self.s = self.load()  # drop changes that were not saved
                results.append(self._retry(reason, save=not self.s.get('unsupported')))
            except OSError:
                results.append(self._retry(reason, save=False))
        finally:
            lock.release()
        return results

    def _step(self, results, check=True, activate=True):
        self._deadline_fixed = False
        self.s = self.load()
        if self.s.get('unsupported'):
            results.append(Result('unsupported', 'Automatic updates are paused: the update record was written '
                                  'by a newer version.'))
            return
        if self._deadline_fixed:
            self.save()
        self._repair_pointer()
        results.extend(self.recover())
        if self.s['phase'] == 'TRIAL':
            if not self.s['notify'] or self.s['switch_failed']:
                results.append(self.trial())
            return
        asked, self._asked = self._asked and check, self._asked and not check
        if check and (asked or self.clock() >= max(self.s['next_check'], self._retry_at)):
            self._extra = []
            result = self.check()
            results.extend(self._extra)
            results.append(result)
        if (activate and self.s['phase'] == 'PENDING'
                and (asked or self.clock() >= max(self._install_retry_at, self.s['install_retry_at']))):
            results.append(self.activate())

    def _repair_pointer(self):
        """A damaged pointer (not one that cannot be read now) is written again from the journal. Without a
        version there it is set aside, and the base installation is used. An open switch does its own part."""
        if self.s['phase'] in ('TRIAL', 'ROLLBACK'):
            return
        try:
            read_pointer(self.root)
        except PointerDamaged:
            path = self.root / POINTER_FILE
            if _usable(self.s['current']):
                _write_pointer(self.root, self.s['current'])
            else:
                path.replace(path.with_name(POINTER_FILE + '.damaged-%d' % int(self.clock())))

    def _published(self, record):
        try:
            return read_pointer(self.root) == _pointer_data(record)
        except PointerDamaged:
            return False

    def _busy(self):
        """Names of the projects with a step in progress (or not known); None if there is none."""
        report = self.gate.report() if self.gate is not None else None
        return None if report is None or report.idle else tuple(report.busy)

    def recover(self):
        """Finish a switch interrupted by a crash or a restart (idempotent)."""
        if self.s['phase'] == 'ROLLBACK':
            return [self._finish_rollback()]
        if self.s['phase'] == 'TRIAL':
            record = self.s['current']
            again = self.s['switch_failed']
            interrupted = self.s['notify'] and not again
            with held(self.root / SWITCH_LOCK) as got:
                # Time has passed since the projects were found idle: they may be working now (V11, X07).
                published = self._published(record)
                busy = self._busy() if interrupted and (self.on_switch or not published) else None
                if busy is not None or not got:
                    return [Result('waiting', message_waiting(record, busy or ()), version_name(record),
                                   busy=busy or ())]
                if not published:
                    # An error here stops the step: an engine that is not selected must not be confirmed.
                    _write_pointer(self.root, record)
            if self.s['notify']:
                self._switched(record)
                if interrupted or not self.s['switch_failed']:  # the restart is asked now: the trial starts now
                    now = self.clock()
                    self.s.update(trial_started=now, trial_deadline=now + self.trial_seconds)
                    self.save()
        elif self.s['notify'] and self._busy() is None:
            self._switched(self._current())
        return []

    # -- discovery
    def check(self):
        now = self.clock()
        if self.s['phase'] == 'TRIAL':
            return Result('not_due', next_check=self.s.get('next_check'))
        try:
            records = [r for r in self.source.tags() if isinstance(r, dict) and _record(r) and r.get('sha')]
            published = {(r['tag'], r['sha']) for r in records}
            # A release published with a mistake is tried again only after its tag changes (V11, M7).
            rejected = {t: c for t, c in self.s['rejected'].items() if (t, c) in published}
            failed = set(self.s['failed'])
            pending = self.s['pending']
            if pending and (pending['tag'], pending.get('sha')) not in published:  # withdrawn or moved (X11)
                if not any(tag == pending['tag'] for tag, _ in published):
                    self._extra.append(Result('withdrawn', message_withdrawn(pending), version_name(pending)))
                pending = None
            changes = {'phase': 'PENDING' if pending else 'IDLE', 'pending': pending, 'rejected': rejected,
                       'last_check': now, 'next_check': now + self.check_seconds, 'last_error': None}
            current = self._current()
            while True:
                latest = select_latest([r for r in records if r['tag'] not in failed
                                        and rejected.get(r['tag']) != r['sha']], self.channel)
                if not newer(latest, current) or (pending and not newer(latest, pending)):
                    self.s.update(changes)
                    self.save()
                    return Result('up_to_date', next_check=self.s['next_check'])
                try:
                    staged = self.source.stage({'tag': latest['tag'], 'sha': latest['sha']})
                    if (staged.get('tag') != latest['tag'] or staged.get('sha') != latest['sha']
                            or not staged.get('path')):
                        raise ValueError('staged release does not match the tag')
                    break
                except ValueError:  # wrong in itself: say it once, then look at the release before it
                    rejected[latest['tag']] = latest['sha']
                    self._extra.append(Result('rejected', message_rejected(latest), version_name(latest)))
            changes.update(phase='PENDING', pending=staged, announced=staged['tag'])
            self.s.update(changes)
            self.save()
            return Result('available', message_available(staged), version_name(staged), self.s['next_check'])
        except Exception as ex:  # no network, no permission, no space: never block
            self._extra = []     # not saved: it is said again when it is
            return self._retry(classify_error(ex))

    def report_local(self, ex):
        """Result for an error on the runtime folder met by the parent: said once, together with those of step()."""
        return self._retry(classify_local_error(ex), save=False)

    def _retry(self, reason, save=True, version=None):
        now = self.clock()
        key = (reason, version_name(version) if version else None)
        if key == self._retry_reason and now < self._retry_at:
            return Result('retry_later', next_check=self._retry_at)  # already announced
        nxt = now + self.retry_seconds
        self._retry_reason, self._retry_at = key, nxt
        if save:
            self.s.update(last_check=now, next_check=nxt, last_error=reason)
            try:
                self.save()
            except OSError:
                pass  # cannot even write the journal: still report, retry later
        if version:
            text = message_install_later(version, reason, nxt, now, self.tz)
        else:
            text = message_retry_later(reason, nxt, now, self.tz)
        return Result('retry_later', text, version_name(version) if version else None, nxt)

    # -- activation
    def activate(self):
        pending = self.s.get('pending')
        if self.s['phase'] != 'PENDING' or not pending:
            return Result('idle')
        if (not newer(pending, self._current()) or pending['tag'] in (self.s.get('failed') or [])
                or not allowed(pending['tag'], self.channel)):
            self.s.update(phase='IDLE', pending=None)
            self.save()
            return Result('up_to_date')
        # Nobody can start an engine between the look at the projects and the change of version.
        with held(self.root / SWITCH_LOCK) as got:
            busy = self._busy()
            if busy is not None or not got:
                return Result('waiting', message_waiting(pending, busy or ()), version_name(pending), busy=busy or ())
            if not _usable(pending):
                self.s.update(phase='IDLE', pending=None, next_check=0)  # staged folder vanished: fetch again
                self.save()
                return Result('idle')
            previous = self._current()
            now = self.clock()
            self.s.update(phase='TRIAL', previous=previous, current=pending, pending=None, trial_started=now,
                          trial_deadline=now + self.trial_seconds, switch_failed=False, notify=True)
            self.save()  # journal first: a crash here is finished by recover()
            try:
                _write_pointer(self.root, pending)
            except OSError as ex:  # e.g. pointer held open on Windows: undo, try later
                self.s.update(phase='PENDING', pending=pending, current=previous, previous=None,
                              trial_started=None, trial_deadline=None, notify=False,
                              install_retry_at=now + self.retry_seconds)  # valid after a restart too (V11, X15)
                self.save()
                result = self._retry(classify_local_error(ex), version=pending)
                self._install_retry_at = result.next_check  # paced like any other retry
                return result
        self._switched(pending)
        return Result('installing', message_installing(pending), version_name(pending))

    def _switched(self, record):
        failed = False
        if self.on_switch:
            try:
                self.on_switch(record)
            except Exception:
                failed = True  # asked again at the next step; until then the trial cannot succeed (V11, X17)
        self.s.update(notify=failed, switch_failed=failed)
        try:
            self.save()
        except OSError:
            pass  # asked again at the next step

    # -- trial period
    def default_health(self, record):
        path = record.get('path')
        if not path:
            return True
        checker = getattr(self.source, 'check_version', None)
        try:
            if checker is not None:
                checker(Path(path), record['tag'])
                return True
            return (Path(path) / 'orchestrator' / '__init__.py').is_file()
        except (OSError, ValueError, subprocess.SubprocessError):
            return False

    def trial(self):
        record = self.s['current']
        now = self.clock()
        try:
            verdict = self.health(record)
        except Exception:
            verdict = None  # unknown: the deadline decides
        if verdict in (WAIT, UNTRIED):
            if (self.s['trial_deadline'] or 0) < now + self.trial_seconds / 2:
                self.s['trial_deadline'] = now + self.trial_seconds
                self.save()
            if verdict == UNTRIED:
                previous = usable_record(self.s['previous']) or self.base
                return Result('untried', message_untried(record, previous), version_name(record))
            return Result('trial', version=version_name(record))
        if verdict is True and not self.s['switch_failed']:
            self.s.update(phase='IDLE', trial_started=None, trial_deadline=None, rollback_reason=None)
            self.save()
            return Result('updated', message_updated(record), version_name(record))
        if verdict is False:
            return self.rollback('it did not start correctly')
        if now >= (self.s.get('trial_deadline') or 0):
            return self.rollback('it did not become ready in time')
        return Result('trial', version=version_name(record))

    def rollback(self, reason):
        failed = list(self.s.get('failed') or [])
        tag = (self.s.get('current') or {}).get('tag')
        if tag and tag not in failed:
            failed.append(tag)  # never offered again automatically; a newer tag is needed
        self.s.update(phase='ROLLBACK', failed=failed, rollback_reason=reason)
        self.save()
        return self._finish_rollback()  # on error step() reports it and the next step tries again

    def _finish_rollback(self):
        broken = self.s.get('current') or {}
        # Only a version that is really there; the message names the one that will start (V11, X14).
        previous = _usable(self.s.get('previous')) or self.base
        _write_pointer(self.root, previous if previous.get('path') else None)
        self.s.update(phase='IDLE', current=previous, previous=None, trial_started=None, trial_deadline=None,
                      switch_failed=False, notify=True)
        self.save()
        self._switched(previous)
        return Result('rolled_back', message_rolled_back(broken, previous, self.s.get('rollback_reason') or ''),
                      version_name(previous))

    # -- cleanup
    def prune(self):
        """Remove the versions that nobody needs. Kept: the selected one, the one before it, the one waiting
        and every version from which a program is running, on any system (V11, X10). In doubt nothing goes."""
        lock = Lock(self.root / LOCK_FILE)
        try:
            if not lock.acquire():
                return []
        except OSError:
            return []
        try:
            self.s = self.load()  # another updater may have prepared a version meanwhile
            if self.s.get('unsupported') or self.s['phase'] != 'IDLE':
                return []
            return self._prune(self._current())
        except (OSError, ValueError):  # which version is selected is not known now
            return []
        finally:
            lock.release()

    def _prune(self, current):
        engines = Path(getattr(self.source, 'engines', self.root / 'engines'))
        if not engines.is_dir():
            return []
        keep = {Path(r['path']).resolve() for r in (current, self.s['current'], self.s['previous'])
                if r and r.get('path')}
        removed = []
        for child in sorted(engines.iterdir()):
            if child.name.startswith(('.trash-', '.stage-')):  # .stage-: a preparation stopped halfway
                shutil.rmtree(child, ignore_errors=True)
                continue
            if not child.is_dir() or not _VERSION_DIR.fullmatch(child.name) or child.resolve() in keep:
                continue
            trash = engines / ('.trash-' + child.name)
            with held(self.root / USES_LOCK) as got:
                if not got or in_use(self.root, child):
                    continue
                try:
                    child.rename(trash)  # fails on Windows while a program runs from it
                except OSError:
                    continue
            shutil.rmtree(trash, ignore_errors=True)
            removed.append(child.name)
        return removed
