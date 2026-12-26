"""Local deterministic supervisor: restart crashes, not operator STOP."""
import subprocess
import sys
import time

from .core.recovery import recovery_denial
from .core.util import iso, read_json, write_json, ProcessLock, is_locked

BACKOFF = (10, 30, 60, 120, 300, 600)
MAX_SHORT_FAILURES = 6


def supervise(instance, approve_by=None, automatic=False):
    lock = ProcessLock(instance / 'supervisor.lock')
    if not lock.try_acquire():
        print('Supervisor already active; no second instance', flush=True)
        return 3
    try:
        if is_locked(instance / 'instance.lock'):
            print('Coordinator already active; no duplicate', flush=True)
            return 3
        return _supervise(instance, approve_by, automatic)
    finally:
        lock.release()


def _supervise(instance, approve_by, automatic):
    failures = 0
    first = True
    log = instance / 'logs' / 'supervisor.log'
    hold = instance / 'state' / 'supervisor-hold.json'
    log.parent.mkdir(parents=True, exist_ok=True)

    def note(msg):
        line = f'{iso()} {msg}'
        print(line, flush=True)
        with open(log, 'a', encoding='utf-8') as f:
            f.write(line + '\n')

    def park(reason):
        write_json(hold, {'reason': reason, 'at': iso(), 'consecutive_short_failures': failures})
        note('Automatic restart suspended: ' + reason)

    if not automatic:
        # Explicit local supervisor launch re-arms a parked supervisor.
        hold.unlink(missing_ok=True)
    while True:
        recovering = automatic or not first
        if recovering:
            denial = recovery_denial(instance)
            if denial:
                note('Automatic restart refused: ' + denial)
                return 0
        cmd = [sys.executable, '-m', 'orchestrator', '--instance', str(instance), 'start']
        if recovering:
            cmd += ['--recover-only']
        elif approve_by:
            cmd += ['--approve-plan', '--as', approve_by]
        first = False
        started = time.monotonic()
        note(f'service start: {" ".join(cmd[1:])}')
        try:
            rc = subprocess.call(cmd)
        except KeyboardInterrupt:
            note('supervisor interrupted from the keyboard')
            return 1
        svc = read_json(instance / 'state' / 'service.json', {})
        if svc.get('stopped_by_operator') or svc.get('stop_requested'):
            note(f"service stopped by the operator (exit {rc}): it is not started again")
            return 0
        if rc == 2:
            denial = recovery_denial(instance)
            if denial and denial != 'no previously installed plan':
                note('Automatic restart refused: ' + denial)
            else:
                park('configuration or startup refused (exit 2)')
            return rc
        if rc == 3:
            note('Coordinator already active; supervisor exits without retry')
            return rc
        if svc.get('safe_mode') or svc.get('paused'):
            note('Protected/paused service; no automatic restart')
            return 0
        failures = failures + 1 if time.monotonic() - started < 600 else 1
        if failures >= MAX_SHORT_FAILURES:
            park(f'{failures} consecutive short crashes')
            return 1
        delay = BACKOFF[min(failures - 1, len(BACKOFF) - 1)]
        note(f'service ended suddenly (exit {rc}); started again in {delay} s')
        time.sleep(delay)
