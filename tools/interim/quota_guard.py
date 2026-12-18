#!/usr/bin/env python3
"""Quota guard for the BRIC orchestrator instance (operator request, 13 Dec 2026).

When a service is WAITING_QUOTA, find its exact reset time and issue
`orchestrator service retry <svc>` RETRY_DELAY seconds after it, instead of
trusting the engine's own parse of rounded texts ("try again at 3:00 PM",
finding 34R2RC33-C50). Sources:
  chatgpt -> rate_limits.resets_at in the newest ~/.codex/sessions/**/*.jsonl
  claude* -> `claude -p /usage` ("resets Dec 13, 9pm (Europe/...)")
Without a readable reset time it retries every FALLBACK seconds.
Log: logs/quota-guard.log
"""
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys
import time

INSTANCE = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
ENGINE = '/home/david/Orchestrator-rc7'
LOG = os.path.join(INSTANCE, 'logs', 'quota-guard.log')
POLL, RETRY_DELAY, FALLBACK = 60, 60, 900


def log(msg):
    now = dt.datetime.now().astimezone()
    with open(LOG, 'a') as f:
        f.write(f'{now:%Y-%m-%d %H:%M:%S %Z} ({now.astimezone(dt.timezone.utc):%H:%M:%S} UTC) {msg}\n')


def orch(*args):
    return subprocess.run([sys.executable, '-m', 'orchestrator', '--instance', INSTANCE, *args],
                          cwd=ENGINE, capture_output=True, text=True, timeout=120)


def waiting_services():
    out = orch('services').stdout
    return [line.split()[0] for line in out.splitlines() if 'WAITING_QUOTA' in line]


def codex_reset():
    files = sorted(glob.glob(os.path.expanduser('~/.codex/sessions/*/*/*/*.jsonl')), key=os.path.getmtime)
    for path in reversed(files[-20:]):
        last = None
        with open(path, errors='replace') as f:
            for line in f:
                if '"rate_limits"' in line:
                    last = line
        if not last:
            continue
        m = re.search(r'"rate_limits":(\{.*?"credits")', last)
        try:
            rl = json.loads(m.group(1).rsplit(',"credits"', 1)[0] + '}') if m else None
        except ValueError:
            rl = None
        if not rl:
            continue
        windows = [rl.get('primary') or {}, rl.get('secondary') or {}]
        full = [w for w in windows if (w.get('used_percent') or 0) >= 99.5 and w.get('resets_at')]
        pick = max(full, key=lambda w: w['resets_at']) if full else (windows[0] if windows[0].get('resets_at') else None)
        if pick:
            return dt.datetime.fromtimestamp(pick['resets_at']).astimezone()
    return None


def claude_reset():
    try:
        out = subprocess.run(['claude', '-p', '/usage', '--output-format', 'json'],
                             capture_output=True, text=True, timeout=90).stdout
        text = json.loads(out).get('result', '')
    except Exception:
        return None
    best = None
    for pct, when in re.findall(r'(\d+)% used[^\n]*?resets ([A-Z][a-z]{2} \d{1,2}, \d{1,2}(?::\d{2})?[ap]m)', text):
        fmt = '%b %d, %I:%M%p' if ':' in when else '%b %d, %I%p'
        now = dt.datetime.now().astimezone()
        t = dt.datetime.strptime(when, fmt).replace(year=now.year).astimezone()
        if t < now - dt.timedelta(days=180):
            t = t.replace(year=now.year + 1)
        if int(pct) >= 99 and (best is None or t > best):
            best = t
    return best


def main():
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    log(f'start pid={os.getpid()} instance={INSTANCE}')
    plan = {}  # service -> datetime of next retry
    while True:
        try:
            waiting = waiting_services()
            now = dt.datetime.now().astimezone()
            for svc in list(plan):
                if svc not in waiting:
                    log(f'{svc}: no longer WAITING_QUOTA')
                    del plan[svc]
            for svc in waiting:
                if svc not in plan:
                    reset = codex_reset() if svc == 'chatgpt' else claude_reset() if svc.startswith('claude') else None
                    if reset and reset > now:
                        plan[svc] = reset + dt.timedelta(seconds=RETRY_DELAY)
                        log(f'{svc}: WAITING_QUOTA, exact reset {reset:%Y-%m-%d %H:%M:%S %Z} -> retry at {plan[svc]:%H:%M:%S}')
                    else:
                        plan[svc] = now + dt.timedelta(seconds=FALLBACK)
                        log(f'{svc}: WAITING_QUOTA, reset unknown or past ({reset}) -> retry at {plan[svc]:%H:%M:%S}')
                if now >= plan[svc]:
                    r = orch('service', 'retry', svc, '--as', 'david')
                    log(f'{svc}: service retry -> {(r.stdout or r.stderr).strip()[:200]}')
                    plan[svc] = now + dt.timedelta(seconds=FALLBACK)
        except Exception as e:  # keep guarding
            log(f'error: {e!r}')
        time.sleep(POLL)


if __name__ == '__main__':
    main()
