"""Token-free local watchdog. Inspect every five minutes; recover verified crashes.

Run as the configured local OS user. No signing key access, no state editing,
no process killing and no remote execution channel. The supervisor owns restarts.
"""
import argparse
import json
import time
from pathlib import Path

from .core.recovery import recovery_denial
from .core.util import iso, is_locked, pid_alive, read_json


def inspect(instance, now=None):
    now = time.time() if now is None else now
    if not instance.is_dir():
        return {'state': 'UNKNOWN', 'reason': 'instance directory absent'}
    try:
        svc = read_json(instance / 'state' / 'service.json', {})
        hb = read_json(instance / 'state' / 'heartbeat.json', {})
        epoch = hb.get('epoch')
        age = max(0, now - epoch) if type(epoch) in (float, int) else None
        active = is_locked(instance / 'instance.lock')
        supervising = is_locked(instance / 'supervisor.lock')
        result = {'heartbeat_age_seconds': age, 'coordinator_locked': active,
                  'supervisor_locked': supervising, 'pid': svc.get('pid'),
                  'jobs': hb.get('jobs') or [],
                  'service_status': svc.get('status')}
        if active:
            result.update(state='ACTIVE' if age is not None and age < 180 else 'STALE_ACTIVE',
                          reason='coordinator lock held; never kill or duplicate')
            return result
        denial = recovery_denial(instance)
        if denial:
            result.update(state='HELD', reason=denial)
        elif supervising:
            result.update(state='SUPERVISING', reason='existing supervisor owns restart')
        elif age is not None and age < 180:
            result.update(state='TRANSITION', reason='recent heartbeat; wait for stable evidence')
        elif pid_alive(svc.get('pid')):
            result.update(state='UNCERTAIN', reason='recorded PID still exists; do not duplicate')
        elif age is None:
            result.update(state='UNCERTAIN', reason='no heartbeat evidence; manual inspection')
        else:
            result.update(state='RECOVERABLE', reason='stale heartbeat, no live coordinator PID or locks')
        return result
    except (OSError, ValueError, TypeError, KeyError) as ex:
        return {'state': 'UNKNOWN', 'reason': type(ex).__name__}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--instance', required=True, type=Path)
    p.add_argument('--recover', action='store_true', help='start a local supervisor only after a verified crash')
    a = p.parse_args(argv)
    instance = a.instance.resolve()
    result = inspect(instance)
    line = json.dumps({'at': iso(), **result}, ensure_ascii=False)
    print(line, flush=True)
    if instance.is_dir():
        path = instance / 'logs' / 'watchdog.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as f:
            f.write(line + '\n')
    if a.recover and result['state'] == 'RECOVERABLE':
        from .supervisor import supervise
        return supervise(instance, automatic=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
