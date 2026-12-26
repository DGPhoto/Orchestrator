"""Long-lived parent; owns engine selection, process lifecycle and update journal.

Only the stdlib and Git are required. No AI, engine imports, in-place updates
or arbitrary remote commands. The local user trusts the configured tag channel.
"""
import argparse
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from .local import Lock, locked, pid_exists, read, write
from .releases import ReleaseChannel, newer

BACKOFF = (10, 30, 60, 120, 300, 600)
SHORT_CRASH = 600
PROBATION_SECONDS = 180


def same(a, b):
    return bool(a and b and (a['tag'], a['sha']) == (b['tag'], b['sha']))


class Manager:
    def __init__(self, instance, channel, python, *, poll_seconds=3600,
                 health_seconds=30, drain_seconds=7200, clock=time.time,
                 spawn=subprocess.Popen, sleeper=time.sleep, async_poll=True):
        self.instance = Path(instance).resolve()
        self.channel = channel
        self.python = python
        self.poll_seconds = poll_seconds
        self.health_seconds = health_seconds
        self.drain_seconds = drain_seconds
        self.clock, self.spawn, self.sleep = clock, spawn, sleeper
        self.async_poll = async_poll
        self.poll_worker = None
        self.poll_results = queue.Queue()
        self.directory = self.instance / 'manager'
        self.path = self.directory / 'state.json'
        self.s = read(self.path, {'schema': 1, 'desired': 'STOPPED', 'phase': 'IDLE',
                                  'active': None, 'available': None, 'crashes': 0})
        if self.s.get('schema') != 1 or self.s.get('desired') not in ('RUN', 'STOPPED', 'MAINTENANCE') or self.s.get('phase') not in ('IDLE', 'ACTIVE', 'DRAIN', 'PROBATION', 'ABORT'):
            raise ValueError('unknown manager journal; do not overwrite')
        self.proc = None
        self.closing = False
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self):
        write(self.path, self.s)

    def event(self, event, **data):
        entry = {'epoch': self.clock(), 'event': event, **data}
        line = json.dumps(entry, ensure_ascii=False)
        with (self.directory / 'events.jsonl').open('a', encoding='utf-8') as f:
            f.write(line + '\n')
        print(line, flush=True)

    def service(self):
        return read(self.instance / 'state' / 'service.json', {})

    def heartbeat(self):
        return read(self.instance / 'state' / 'heartbeat.json', {})

    def engine_locked(self):
        return locked(self.instance / 'instance.lock')

    def busy(self):
        if self.proc is not None:
            if self.proc.poll() is None:
                return True
            self.proc = None
        if self.engine_locked():
            return True
        marker = read(self.instance / 'RUNNING.lock', {})
        return bool(marker and pid_exists(marker.get('pid')))

    def residual(self):
        return any((self.instance / 'state' / 'processes').glob('*.json'))

    def start_session(self, explicit_run=False):
        if explicit_run:
            svc = self.service()
            if self.busy() and (svc.get('stop_requested') or svc.get('stopped_by_operator')):
                raise ValueError('Wait for operator STOP to finish before explicit RUN')
            self.s.update(desired='RUN', resume_stop=bool(svc.get('stop_requested') or svc.get('stopped_by_operator')),
                          resume_stop_nonce=svc.get('managed_stop_nonce'),
                          manual_close=False, crashes=0, retry_at=0, hold_reason=None)
            if self.s['phase'] == 'ACTIVE' and not self.busy():
                self.s['phase'] = 'IDLE'
            # If a previous process is still draining, let that transaction finish.
        elif self.s.get('manual_close') and self.s['desired'] == 'MAINTENANCE':
            self.s.update(desired='RUN', manual_close=False)
        self.s['next_poll'] = 0  # startup check, even after a parent crash
        self.save()

    def observe_stop(self):
        svc = self.service()
        stop = svc.get('stop_requested') or svc.get('stopped_by_operator')
        nonce = self.s.get('nonce')
        fresh_stop = bool(nonce and svc.get('managed_stop_nonce') == nonce
                          and nonce != self.s.get('resume_stop_nonce'))
        if stop and (not self.s.get('resume_stop') or fresh_stop):
            if self.s['desired'] != 'STOPPED':
                self.s.update(desired='STOPPED', manual_close=False, resume_stop=False)
                if self.s['phase'] == 'PROBATION':
                    self.s['phase'] = 'ABORT'
                self.save()
                self.event('operator_stopped')
        elif not stop and nonce and self.s.get('resume_stop') and self.heartbeat().get('managed_nonce') == nonce:
            self.s['resume_stop'] = False
            self.s['resume_stop_nonce'] = None
            self.save()

    def poll_work(self, active, available):
        # Runs outside the lifecycle loop: it may download/stage, never
        # mutate the active engine, instance, journal or child.
        try:
            latest = self.channel.poll()
            candidate = None
            if newer(latest, active) and not same(latest, available):
                candidate = self.channel.stage(latest)
            self.poll_results.put((candidate, None))
        except Exception as ex:
            self.poll_results.put((None, type(ex).__name__))

    def collect_poll(self):
        try:
            candidate, error = self.poll_results.get_nowait()
        except queue.Empty:
            return
        if error:
            if not self.s.get('network_error'):
                self.event('release_poll_failed', error=error)
            self.s['network_error'] = True
        else:
            if candidate and newer(candidate, self.s.get('active')):
                self.s['available'] = candidate
                self.event('release_available', tag=candidate['tag'], sha=candidate['sha'])
            if self.s.pop('network_error', False):
                self.event('release_channel_restored')
        self.save()

    def poll_if_due(self):
        self.collect_poll()
        if self.poll_worker and self.poll_worker.is_alive():
            return
        now = self.clock()
        if now < self.s.get('next_poll', 0):
            return
        self.s.update(last_poll=now, next_poll=now + self.poll_seconds)
        self.save()
        args = (self.s.get('active'), self.s.get('available'))
        if self.async_poll:
            self.poll_worker = threading.Thread(target=self.poll_work, args=args, name='release-poll')
            self.poll_worker.start()
        else:
            self.poll_work(*args)
            self.collect_poll()

    def proposed(self):
        candidate = self.s.get('available')
        if newer(candidate, self.s.get('active')) and candidate['tag'] != self.s.get('failed_tag'):
            return candidate
        return None

    def hold(self, reason):
        self.s.update(desired='MAINTENANCE', phase='IDLE', hold_reason=reason,
                      manual_close=False)
        self.save()
        self.event('maintenance_hold', reason=reason)

    def launch(self, record, *, previous=None):
        if self.busy():
            return
        directory = Path(record['path']).resolve()
        if not directory.is_relative_to(self.channel.engines.resolve()) or not (directory / 'orchestrator' / '__init__.py').is_file():
            self.hold('engine directory missing or outside version store')
            return
        token = uuid.uuid4().hex
        now = self.clock()
        self.s.update(phase='PROBATION', launch=record, previous=previous, nonce=token,
                      launch_at=now, probation_deadline=now + PROBATION_SECONDS,
                      child_pid=None)
        self.save()  # journal before spawning
        self.event('probation_started', tag=record['tag'], nonce=token)
        flags = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
        try:
            self.proc = self.spawn([self.python, '-B', '-m', 'orchestrator',
                                    '--instance', str(self.instance), 'start',
                                    '--managed-token', token], cwd=str(directory), **flags)
            self.s['child_pid'] = self.proc.pid
            self.save()
        except OSError:
            self.fail_probation('spawn failed')

    def fail_probation(self, reason):
        self.s['phase'] = 'ABORT'
        record = self.s.get('launch')
        if record and not same(record, self.s.get('active')):
            self.s['failed_tag'] = record['tag']  # don't repeat same failed tag every hour
        self.save()
        self.event('probation_failed', reason=reason, tag=(record or {}).get('tag'))

    def readiness(self):
        ready = read(self.directory / 'ready.json', {})
        expected = self.s.get('launch') or {}
        if not ready or not expected or not self.engine_locked():
            return False
        hb = self.heartbeat()
        age = self.clock() - ready.get('epoch', 0)
        hb_age = self.clock() - hb.get('epoch', 0)
        pid = ready.get('pid')
        return (ready.get('ready') is True and ready.get('state_schema') == 1
                and hb.get('managed_nonce') == self.s.get('nonce') and hb.get('pid') == pid
                and 0 <= hb_age < 15 and ready.get('nonce') == self.s.get('nonce')
                and ready.get('version') == expected['tag'].split('/')[1]
                and 0 <= age < 15 and ready.get('plan') == self.service().get('plan')
                and (self.proc.pid == pid if self.proc is not None else pid_exists(pid)))

    def commit_activation(self):
        old = self.s.get('active')
        new = self.s['launch']
        self.s.update(phase='ACTIVE', active=new, candidate=None, previous=None,
                      active_since=self.clock(), probation_deadline=None)
        if old and not same(old, new):
            self.s['last_engine'] = old
        # The child may dispatch ONLY after this durable transition.
        self.save()
        self.event('activated', tag=new['tag'], sha=new['sha'])

    def drain(self, candidate=None):
        self.s.update(phase='DRAIN', candidate=candidate,
                      drain_deadline=self.clock() + self.drain_seconds,
                      drain_alarm=False)
        self.save()
        self.event('drain_requested', target=(candidate or {}).get('tag'))

    def crash(self, reason):
        now = self.clock()
        started = self.s.get('launch_at', now) if self.s['phase'] == 'ABORT' else self.s.get('active_since', now)
        count = self.s.get('crashes', 0) + 1 if now - started < SHORT_CRASH else 1
        self.s.update(crashes=count, phase='IDLE')
        if count >= 6:
            self.hold('six consecutive short engine failures')
            return
        self.s['retry_at'] = now + BACKOFF[min(count - 1, len(BACKOFF) - 1)]
        self.save()
        self.event('engine_restart_scheduled', reason=reason, failures=count, retry_at=self.s['retry_at'])

    def health(self, busy):
        hb = self.heartbeat()
        phase = self.s['phase']
        if busy and phase == 'ACTIVE':
            status = 'HEALTHY' if hb.get('managed_nonce') == self.s.get('nonce') and 0 <= self.clock()-hb.get('epoch', 0) < 180 else 'UNCERTAIN'
        elif busy:
            status = phase
        else:
            status = 'NO_ENGINE'
        if status != self.s.get('engine_health'):
            self.s['engine_health'] = status
            self.save()
            self.event('engine_health', status=status)

    def step(self, *, poll=True):
        self.observe_stop()
        if poll:
            self.poll_if_due()
        now = self.clock()
        busy = self.busy()
        phase, desired = self.s['phase'], self.s['desired']
        self.health(busy)
        svc = self.service()
        if phase == 'PROBATION':
            if desired != 'RUN':
                self.s['phase'] = 'ABORT'
                self.save()
            elif self.readiness():
                self.commit_activation()
            elif now >= self.s['probation_deadline'] or (not busy and self.s.get('child_pid')):
                self.fail_probation('engine exited or readiness deadline expired')
            return
        if phase == 'ABORT':
            if busy:
                return  # do not kill an uncertain child
            if self.residual():
                self.hold('process registry not empty after probation')
                return
            previous = self.s.get('previous')
            if desired == 'RUN' and previous:
                self.event('rollback', tag=previous['tag'])
                self.launch(previous)  # one rollback attempt; old active unchanged
            elif desired == 'RUN':
                if self.s.get('active'):
                    self.crash('probation failed')
                else:
                    self.hold('initial engine probation failed')
            else:
                self.s.update(phase='IDLE', previous=None, candidate=None)
                self.save()
            return
        if phase == 'DRAIN':
            if busy:
                if now >= self.s.get('drain_deadline', now) and not self.s.get('drain_alarm'):
                    self.s['drain_alarm'] = True
                    self.save()
                    self.event('drain_delayed')  # continue waiting; no forced kill
                return
            if self.residual():
                self.hold('process registry not empty after drain')
                return
            if desired == 'RUN' and self.s.get('candidate') and not (svc.get('safe_mode') or svc.get('paused')):
                self.launch(self.s['candidate'], previous=self.s.get('active'))
            else:
                self.s.update(phase='IDLE', candidate=None)
                self.save()
            return
        if phase == 'ACTIVE':
            if busy:
                if desired != 'RUN':
                    self.drain()
                elif self.s.get('engine_health') == 'HEALTHY' and not (svc.get('safe_mode') or svc.get('paused')) and self.proposed():
                    self.drain(self.proposed())
                return
            if desired != 'RUN':
                self.s.update(phase='IDLE')
                self.save()
            elif svc.get('safe_mode') or svc.get('paused'):
                self.hold('engine stopped in protected or paused state')
            elif svc.get('shutdown_reason') == 'MANUAL_DRAIN':
                self.s.update(phase='IDLE')
                self.save()
            else:
                self.crash('unexpected child exit')
            return
        if phase == 'IDLE':
            if desired != 'RUN' or busy or now < self.s.get('retry_at', 0):
                return
            if svc.get('safe_mode') or svc.get('paused'):
                self.hold('protected or paused instance')
                return
            candidate = None if self.residual() else self.proposed()
            record = candidate or self.s.get('active')
            if record:
                self.launch(record, previous=self.s.get('active') if candidate else None)

    def close(self):
        # Console stop is a temporary operator maintenance, not a persistent STOP.
        self.closing = True
        self.observe_stop()
        if self.s['desired'] == 'RUN':
            self.s.update(desired='MAINTENANCE', manual_close=True)
            self.save()
        if self.s['phase'] == 'PROBATION':
            self.s['phase'] = 'ABORT'
            self.save()
        elif self.s['phase'] == 'ACTIVE':
            self.drain()
        while self.s['phase'] != 'IDLE':
            self.step(poll=False)
            if self.s['phase'] != 'IDLE':
                self.sleep(1)
        if self.poll_worker:
            self.poll_worker.join()  # Git commands have bounded timeouts; no orphan updater
        self.event('parent_closed', desired=self.s['desired'])

    def run(self):
        problem = None
        try:
            while not self.closing:
                try:
                    if problem:
                        # Re-read the durable journal before acting after an I/O failure.
                        current = read(self.path)
                        if not isinstance(current, dict) or current.get('schema') != 1:
                            raise ValueError('manager journal unavailable')
                        self.s = current
                    self.step()
                    if problem:
                        self.event('manager_step_recovered')
                    problem = None
                except (OSError, ValueError, TypeError, KeyError) as ex:
                    if problem != type(ex).__name__:
                        problem = type(ex).__name__
                        try:
                            self.event('manager_step_failed', error=problem)
                        except OSError:
                            print('manager journal/log I/O error; retrying', file=sys.stderr, flush=True)
                self.sleep(self.health_seconds)
        except KeyboardInterrupt:
            pass
        self.close()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config', required=True, type=Path)
    p.add_argument('--run', action='store_true', help='explicitly authorize RUN after STOP/hold')
    p.add_argument('--status', action='store_true')
    a = p.parse_args(argv)
    cfg = read(a.config)
    if not isinstance(cfg, dict) or not isinstance(cfg.get('instance'), str):
        p.error('this file does not name a project ("instance"). The supervisor.json of an installation is '
                'used by "ork start": there is nothing else to run')
    instance = Path(cfg['instance']).resolve()
    root = Path(cfg['runtime']).resolve()
    if not instance.is_dir() or not (instance / 'state' / 'plan' / 'current.json').is_file():
        p.error('an existing installed instance is required')
    if root.is_relative_to(instance) or instance.is_relative_to(root):
        p.error('runtime and persistent instance must be separate directories')
    if a.status:
        print(json.dumps(read(instance / 'manager' / 'state.json', {}), indent=2, ensure_ascii=False))
        return 0
    lock = Lock(instance / 'supervisor.lock')
    if not lock.acquire():
        p.error('supervisor already active')
    try:
        if locked(instance / 'instance.lock') and not (instance / 'manager' / 'state.json').exists():
            p.error('stop previous unmanaged engine before adopting')
        python = str(Path(cfg.get('python', sys.executable)).resolve())
        channel = ReleaseChannel(root, cfg['repository'], python, cfg.get('git', 'git'))
        manager = Manager(instance, channel, python,
                          poll_seconds=max(60, int(cfg.get('release_poll_seconds', 3600))),
                          health_seconds=max(1, int(cfg.get('health_seconds', 30))),
                          drain_seconds=max(60, int(cfg.get('drain_seconds', 7200))))
        manager.start_session(a.run)
        # Ctrl+C is handled by run(); other catchable signals request same drain.
        def closing(*_):
            manager.closing = True
        for signame in ('SIGTERM', 'SIGBREAK'):
            if hasattr(signal, signame):
                signal.signal(getattr(signal, signame), closing)
        manager.run()
        return 0
    finally:
        lock.release()
