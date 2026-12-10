"""Validazione deterministica: sequenza di comandi configurata nel progetto.

Porting di engine_v1.validate e smoke: ci si ferma al primo comando fallito; lo smoke HTTP
avvia un server locale su una porta libera, interroga un URL e confronta il JSON atteso.
"""
import json
import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

from .procs import build_env, kill_tree, resolve_command, run_process, tracked_popen
from .util import stamp
from .validation_progress import observe, script_profile


def _tail(text, n=4500):
    return text[-n:] if text else ''


def http_smoke(step, cwd, log_dir, env, cancel=None):
    if cancel is not None and cancel.is_set():
        return {'name': step['name'], 'command': ' '.join(step['command']), 'exit': -1, 'log': '', 'tail': 'annullato'}
    port = int(step.get('port', 0) or 0)
    if port:
        with socket.socket() as sock:
            try:
                sock.bind(('127.0.0.1', port))
            except OSError:
                return {'name': step['name'], 'command': ' '.join(step['command']), 'exit': 1, 'log': '',
                        'tail': f'Porta {port} occupata'}
    command = resolve_command(step['command'])
    flags = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    logfile = Path(log_dir) / f"{stamp()}-{step['name']}.log"
    result, rc = 'Smoke non riuscito', 1
    expect = step.get('expect_json') or {}
    timeout = float(step.get('timeout_seconds', 90))
    with open(logfile, 'wb') as out, tracked_popen(command, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env, **flags) as proc:
        try:
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if (cancel is not None and cancel.is_set()) or proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(step['url'], timeout=max(0.001, min(3, end-time.monotonic()))) as res:
                        raw = res.read(65536)
                        try:
                            body = json.loads(raw)
                        except ValueError:
                            body = None
                        result = f'HTTP {res.status} {raw[:300]!r}'
                        if res.status == 200 and (not expect or (isinstance(body, dict) and all(body.get(k) == v for k, v in expect.items()))):
                            rc = 0
                            break
                except (OSError, ValueError) as ex:
                    result = str(ex)
                delay = max(0, min(float(step.get('poll_seconds', 2)), end-time.monotonic()))
                if cancel is not None:
                    cancel.wait(delay)
                else:
                    time.sleep(delay)
        finally:
            kill_tree(proc)
            proc.wait()
    if cancel is not None and cancel.is_set():
        rc, result = -1, 'annullato'
    return {'name': step['name'], 'command': ' '.join(step['command']) + ' + ' + step['url'], 'exit': rc,
            'log': str(logfile), 'tail': result}


def run_pre_steps(cfg, cwd, changed_paths, log_dir, env_cfg, cancel=None):
    """Passi preliminari condizionati (es. rigenerazione del lockfile se cambia il manifest)."""
    results = []
    for step in cfg.get('pre_steps', []):
        if set(step.get('when_changed', [])) & set(changed_paths):
            r = run_process(step['command'], cwd, log_dir, step.get('name', 'pre'), timeout=step.get('timeout_seconds', cfg.get('timeout_seconds', 900)),
                            env=build_env(env_cfg), cancel=cancel)
            results.append({'name': step.get('name', 'pre'), 'command': ' '.join(step['command']), 'exit': -1 if r.timed_out or r.cancelled else r.returncode,
                            'log': str(r.stdout_path), 'tail': _tail(r.stdout + r.stderr)})
            if r.returncode or r.timed_out or r.cancelled:
                break
    return results


def run_validation(cfg, cwd, log_dir, env_cfg, names=None, cancel=None):
    """Esegue i passi nell'ordine; si ferma al primo fallimento. names limita ai passi indicati."""
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    env = build_env(env_cfg)
    configured = cfg.get('steps', [])
    if names == 'default':
        names = None
    if names is not None and (not isinstance(names, list) or not names or any(not isinstance(n, str) or n not in {s['name'] for s in configured} for n in names) or len(set(names)) != len(names)):
        return [{'name': 'configuration', 'command': '-', 'exit': -1, 'log': '', 'tail': 'Selettori di validazione non validi'}], []
    steps = [s for s in configured if names is None or s['name'] in names]
    results = []
    for step in steps:
        if cancel is not None and cancel.is_set():
            results.append({'name': step['name'], 'command': ' '.join(step['command']), 'exit': -1, 'log': '', 'tail': 'annullato'})
            break
        if step.get('type', 'command') == 'http_smoke':
            res = http_smoke(step, cwd, log_dir, env, cancel)
        else:
            profile = script_profile(step['command'], cwd)
            r = run_process(step['command'], cwd, log_dir, f"validate-{step['name']}",
                            timeout=step.get('timeout_seconds', cfg.get('timeout_seconds', 900)), env=env, cancel=cancel)
            out = r.stdout + ('\n[stderr]\n' + r.stderr if r.stderr else '')
            res = {'name': step['name'], 'command': ' '.join(step['command']), 'exit': -1 if r.timed_out or r.cancelled else r.returncode,
                   'log': str(r.stdout_path), 'tail': _tail(out) + ('\n[timeout]' if r.timed_out else '')}
            if res['exit'] != 0 and not r.cancelled and profile == script_profile(step['command'], cwd):
                res['progress'] = observe(profile, r.stdout, r.stderr, complete=not r.timed_out)
        results.append(res)
        if res['exit'] != 0:
            break
    return results, steps


def validation_ok(results, steps):
    return bool(steps) and len(results) == len(steps) and all(r['exit'] == 0 for r in results)
