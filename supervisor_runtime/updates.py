"""Automatic engine updates: channels, activation between steps, trial and rollback.

Logic only; the command line, menu, installer and activity log are wired
elsewhere. Only the standard library; no engine imports.

Storage (all under the runtime root, separate from project folders)::

    <root>/engines/<version>-<sha>/   one immutable folder per release (staged by ReleaseChannel)
    <root>/current.json               which engine folder to start (absent = base installation)
    <root>/update-state.json          update journal (schema 1)
    <root>/update.lock                only one updater acts at a time

Running files are never overwritten: a new version is unpacked in its own
folder and the small pointer file `current.json` is replaced atomically.
Programs already running keep their folder until they are restarted; this
works the same way on Windows (files in use cannot be replaced or deleted),
macOS and Linux. Old folders are removed later, and only when no longer
locked.
"""
import datetime
import errno
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .local import Lock, read, write
from .manager import PROBATION_SECONDS
from .releases import CHANNELS, allowed, newer, select_latest, version_key

SCHEMA = 1
STATE_FILE = 'update-state.json'
POINTER_FILE = 'current.json'
LOCK_FILE = 'update.lock'
CHECK_SECONDS = 3600          # hourly, as decided for RC7
RETRY_SECONDS = 900           # after a failed check (no network, no permission)
TRIAL_SECONDS = PROBATION_SECONDS
PHASES = ('IDLE', 'PENDING', 'TRIAL', 'ROLLBACK')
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


def message_rolled_back(version, previous, reason=''):
    why = ' (%s)' % reason if reason else ''
    return ('The update to %s did not work%s. Went back to version %s. '
            'Your projects were not changed.' % (version_name(version), why, version_name(previous) or 'previous'))


def format_when(epoch, now=None, tz=None):
    """'16:05' when on the same day as `now`, else '2026-12-24 16:05' (local time unless tz)."""
    when = datetime.datetime.fromtimestamp(epoch, tz)
    if now is not None and datetime.datetime.fromtimestamp(now, tz).date() == when.date():
        return when.strftime('%H:%M')
    return when.strftime('%Y-%m-%d %H:%M')


def message_retry_later(reason, next_check, now=None, tz=None):
    causes = {'network': 'no internet connection or the update server did not answer',
              'permission': 'no permission to write in the Orchestrator folder',
              'disk': 'the Orchestrator folder could not be read or written',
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
          'rolled_back': 'ERROR', 'retry_later': 'WARN'}


@dataclass
class Result:
    """Outcome of one updater action.

    kind: up_to_date | not_due | available | waiting | installing | trial |
          updated | rolled_back | retry_later | locked | unsupported | idle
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


def classify_error(ex):
    if isinstance(ex, PermissionError):
        return 'permission'
    if isinstance(ex, ValueError):
        return 'invalid'
    if isinstance(ex, OSError) and ex.errno == errno.EROFS:
        return 'permission'
    if isinstance(ex, OSError) and ex.errno in (errno.ENOSPC, errno.EIO):
        return 'disk'
    return 'network'  # OSError, CalledProcessError, TimeoutExpired, anything else from the channel


def classify_local_error(ex):
    """Like classify_error, for files of the runtime folder: the network is never the cause."""
    reason = classify_error(ex)
    return 'disk' if reason == 'network' else reason


# ---------------------------------------------------------------- pointer

def pointer_record(root):
    """The engine record selected in <root>/current.json, or None (base installation)."""
    try:
        data = read(Path(root) / POINTER_FILE)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get('path'):
        return None
    try:
        version_key(data.get('tag'))
    except ValueError:
        return None
    return data


def usable_pointer(root):
    """pointer_record(root) only if its folder still holds an engine, else None."""
    record = pointer_record(root)
    if record and (Path(record['path']) / 'orchestrator' / '__init__.py').is_file():
        return record
    return None


def engine_directory(root, base):
    """Folder to start the engine from: the selected version if usable, else `base`."""
    record = usable_pointer(root)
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


# ---------------------------------------------------------------- updater

def _default_state():
    return {'schema': SCHEMA, 'phase': 'IDLE', 'current': None, 'previous': None, 'pending': None,
            'trial_started': None, 'trial_deadline': None, 'failed': [], 'next_check': 0,
            'last_check': None, 'last_error': None, 'rollback_reason': None, 'announced': None,
            'notify': False}  # True: on_switch still to be called for the selected engine


def _record(value):
    """A journal record if well formed, else None."""
    try:
        version_key(value['tag'])
        return value if value.get('path') is None or isinstance(value['path'], str) else None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


class Updater:
    """One step at a time state machine; call `step()` periodically.

    source: object with `tags()` -> [{'tag','sha'}...] and `stage(record)`
            -> record with 'path' (ReleaseChannel, or a fake in tests).
    current: record or version string of the base installation in use.
    gate: ActivityGate-like object with `report()`; None means no project.
    health: callable(record) -> True (works) / False (broken) / None (not yet known).
    on_switch: callable(record) after the selected engine changed (restart hook);
               repeated if a crash made it uncertain that it was called.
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
        self._install_retry_at = 0  # pointer could not be written: do not try again before this
        try:
            self.s = self.load()
        except OSError:
            self.s = _default_state()  # step() reads it again and reports the problem

    # -- journal
    def load(self):
        try:
            data = read(self.path)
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
            if state['phase'] not in PHASES:
                state['phase'] = 'IDLE'
            if not isinstance(state['failed'], list):
                state['failed'] = []
            for key in ('current', 'previous', 'pending'):
                state[key] = _record(state[key])
            needed = {'PENDING': 'pending', 'TRIAL': 'current'}.get(state['phase'])
            if needed and not (state[needed] or {}).get('path'):
                state['phase'] = 'IDLE'
        return state

    def save(self):
        write(self.path, self.s)

    def current(self):
        """Engine actually started: the pointer if its folder is usable, else the base
        installation (same choice as engine_directory())."""
        return usable_pointer(self.root) or self.base

    def status(self):
        return {'channel': self.channel, 'phase': self.s['phase'], 'current': version_name(self.current()),
                'pending': version_name(self.s['pending']) if self.s.get('pending') else None,
                'next_check': self.s.get('next_check'), 'last_error': self.s.get('last_error'),
                'failed': list(self.s.get('failed') or [])}

    # -- driver
    def step(self):
        """Run what is due; returns a list of Result (messages may be empty)."""
        lock = Lock(self.root / LOCK_FILE)
        try:
            got = lock.acquire()
        except OSError as ex:
            return [self._retry(classify_local_error(ex), save=False)]
        if not got:
            return [Result('locked')]
        results = []
        try:
            self._step(results)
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

    def _step(self, results):
        self.s = self.load()
        if self.s.get('unsupported'):
            results.append(Result('unsupported', 'Automatic updates are paused: the update record was written '
                                  'by a newer version.'))
            return
        results.extend(self.recover())
        if self.s['phase'] == 'TRIAL':
            results.append(self.trial())
            return
        if self.clock() >= max(self.s.get('next_check') or 0, self._retry_at):
            results.append(self.check())
        if self.s['phase'] == 'PENDING' and self.clock() >= self._install_retry_at:
            results.append(self.activate())

    def recover(self):
        """Finish a switch interrupted by a crash or a restart (idempotent)."""
        if self.s['phase'] == 'ROLLBACK':
            return [self._finish_rollback()]
        if self.s['phase'] == 'TRIAL' and pointer_record(self.root) != _pointer_data(self.s['current']):
            # An error here stops the step: an engine that is not selected must not be confirmed.
            _write_pointer(self.root, self.s['current'])
        if self.s.get('notify'):
            if self.s['phase'] == 'TRIAL':  # the restart was perhaps never requested: the trial starts now
                now = self.clock()
                self.s.update(trial_started=now, trial_deadline=now + self.trial_seconds)
            self._switched(self.current())
        return []

    # -- discovery
    def check(self):
        now = self.clock()
        if self.s['phase'] == 'TRIAL':
            return Result('not_due', next_check=self.s.get('next_check'))
        try:
            records = list(self.source.tags())
            failed = set(self.s.get('failed') or [])
            latest = select_latest([r for r in records if isinstance(r, dict) and r.get('tag') not in failed],
                                   self.channel)
            current = self.current()
            pending = self.s.get('pending')
            if not newer(latest, current) or (pending and not newer(latest, pending)):
                self.s.update(last_check=now, next_check=now + self.check_seconds, last_error=None)
                self.save()
                return Result('up_to_date', next_check=self.s['next_check'])
            staged = self.source.stage({'tag': latest['tag'], 'sha': latest['sha']})
            if staged.get('tag') != latest['tag'] or staged.get('sha') != latest['sha'] or not staged.get('path'):
                raise ValueError('staged release does not match the tag')
            self.s.update(phase='PENDING', pending=staged, last_check=now,
                          next_check=now + self.check_seconds, last_error=None, announced=staged['tag'])
            self.save()
            return Result('available', message_available(staged), version_name(staged), self.s['next_check'])
        except Exception as ex:  # no network, no permission, bad release: never block
            return self._retry(classify_error(ex))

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
        if (not newer(pending, self.current()) or pending['tag'] in (self.s.get('failed') or [])
                or not allowed(pending['tag'], self.channel)):
            self.s.update(phase='IDLE', pending=None)
            self.save()
            return Result('up_to_date')
        report = self.gate.report() if self.gate is not None else None
        if report is not None and not report.idle:
            return Result('waiting', message_waiting(pending, report.busy), version_name(pending), busy=report.busy)
        if not (Path(pending['path']) / 'orchestrator' / '__init__.py').is_file():
            self.s.update(phase='IDLE', pending=None, next_check=0)  # staged folder vanished: fetch again
            self.save()
            return Result('idle')
        previous = self.current()
        now = self.clock()
        self.s.update(phase='TRIAL', previous=previous, current=pending, pending=None,
                      trial_started=now, trial_deadline=now + self.trial_seconds, notify=True)
        self.save()  # journal first: a crash here is finished by recover()
        try:
            _write_pointer(self.root, pending)
        except OSError as ex:  # e.g. pointer held open on Windows: undo, try later
            self.s.update(phase='PENDING', pending=pending, current=previous, previous=None,
                          trial_started=None, trial_deadline=None, notify=False)
            self.save()
            result = self._retry(classify_local_error(ex), version=pending)
            self._install_retry_at = result.next_check  # paced like any other retry
            return result
        self._switched(pending)
        return Result('installing', message_installing(pending), version_name(pending))

    def _switched(self, record):
        if self.on_switch:
            try:
                self.on_switch(record)
            except Exception:
                pass  # restart failures show up in the trial health check
        self.s['notify'] = False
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
        try:
            verdict = self.health(record)
        except Exception:
            verdict = None  # unknown: the deadline decides
        if verdict is True:
            self.s.update(phase='IDLE', trial_started=None, trial_deadline=None, rollback_reason=None)
            self.save()
            return Result('updated', message_updated(record), version_name(record))
        if verdict is False:
            return self.rollback('it did not start correctly')
        if self.clock() >= (self.s.get('trial_deadline') or 0):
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
        previous = self.s.get('previous') or self.base
        _write_pointer(self.root, previous if previous.get('path') else None)
        self.s.update(phase='IDLE', current=previous, previous=None, trial_started=None, trial_deadline=None,
                      notify=True)
        self.save()
        self._switched(previous)
        return Result('rolled_back', message_rolled_back(broken, previous, self.s.get('rollback_reason') or ''),
                      version_name(previous))

    # -- cleanup
    def prune(self):
        """Remove unused version folders; folders in use (Windows) are left for later."""
        if self.s['phase'] != 'IDLE':
            return []
        engines = Path(getattr(self.source, 'engines', self.root / 'engines'))
        if not engines.is_dir():
            return []
        keep = set()
        for record in (self.current(), self.s.get('previous'), self.s.get('pending')):
            if record and record.get('path'):
                keep.add(Path(record['path']).resolve())
        removed = []
        for child in sorted(engines.iterdir()):
            if child.name.startswith('.trash-'):
                shutil.rmtree(child, ignore_errors=True)
                continue
            if not child.is_dir() or not _VERSION_DIR.fullmatch(child.name) or child.resolve() in keep:
                continue
            trash = engines / ('.trash-' + child.name)
            try:
                child.rename(trash)  # fails on Windows while a program runs from it
            except OSError:
                continue
            shutil.rmtree(trash, ignore_errors=True)
            removed.append(child.name)
        return removed
