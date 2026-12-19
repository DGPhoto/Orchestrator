"""Validazione deterministica: sequenza di comandi configurata nel progetto.

Porting di engine_v1.validate e smoke: ci si ferma al primo comando fallito; lo smoke HTTP
avvia un server locale su una porta libera, interroga un URL e confronta il JSON atteso.
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path, PureWindowsPath

from .procs import CommandNotFound, build_env, kill_tree, resolve_command, run_process, tracked_popen
from .util import ProcessLock, stamp
from .testsuite import run_suite, suite_command
from .validation_progress import observe, pnpm_script, script_profile


_ROTATE_BYTES = 16 * 1024 * 1024


def bash_warning(command):
    if sys.platform != 'win32' or not command or command[0].lower() not in ('bash', 'bash.exe'):
        return None
    try:
        executable = resolve_command(command)[0]
    except CommandNotFound:
        return None
    if executable and PureWindowsPath(executable).parent.name.lower() in ('system32', 'windowsapps'):
        return (f'AVVISO: {executable} è un lanciatore WSL. Espansione $(...) e directory di lavoro '
                'possono differire. Mettere Git Bash prima nel PATH.')


def validation_commands(step):
    if step.get('type') == 'test_suite':
        return [case.get('command') for case in step.get('tests', [])]
    return [step.get('command')]


def _append_step(log_dir, result, output=None, *, smoke=False, step=None):
    try:
        if step and any(warning := bash_warning(cmd) for cmd in validation_commands(step)):
            result['warning'] = warning
            if result['log']:
                with open(result['log'], 'a', encoding='utf-8') as stream:
                    stream.write(f'\n{warning}\n')
            if output is not None:
                output = warning + '\n' + output
        _write_step(log_dir, result, output, smoke)
    except OSError as exc:
        _warn_log('scrittura', exc)


def _warn_log(operation, exc):
    try:
        print(f'[tests-live] {operation} non riuscita: {exc}', file=sys.stderr)
    except (OSError, ValueError):
        pass  # Anche stderr può essere indisponibile.


def _write_step(log_dir, result, output, smoke):
    directory = Path(log_dir)
    # Standalone callers may supply a temporary directory outside the instance layout.
    root = directory.parent.parent if directory.parent.name == 'validation' else directory
    target = root / 'tests-live.log'
    lock = ProcessLock(root / '.tests-live.lock')
    # Gli altri processi tengono il lock solo durante rotazione e copia del blocco.
    while not lock.try_acquire():
        time.sleep(0.01)
    try:
        if target.exists() and target.stat().st_size >= _ROTATE_BYTES:
            try:
                target.replace(root / 'tests-live.log.1')
            except OSError as exc:
                # Un lettore Windows può impedire la rinomina ma consentire l'append.
                _warn_log('rotazione', exc)
        with target.open('ab') as stream:
            when = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
            header = (f"\n===== {when} task={directory.name} step={result['name']} "
                      f"command={result['command']} =====\n")
            stream.write(header.encode('utf-8', errors='replace'))
            include_tail = smoke or not result['log']
            if output is not None:
                stream.write(output.encode('utf-8', errors='replace'))
            elif result['log']:
                try:
                    with open(result['log'], 'rb') as source:
                        shutil.copyfileobj(source, stream)
                except OSError as exc:
                    _warn_log('copia del log del passo', exc)
                    include_tail = True
            if include_tail:
                stream.write(('\n' + result['tail']).encode('utf-8', errors='replace'))
            stream.write(f"\n===== exit={result['exit']} =====\n".encode())
    finally:
        lock.release()


def _command_output(r):
    return r.stdout + ('\n[stderr]\n' + r.stderr if r.stderr else '')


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
            _append_step(log_dir, results[-1], _command_output(r), step=step)
            if r.returncode or r.timed_out or r.cancelled:
                break
    return results


def run_validation(cfg, cwd, log_dir, env_cfg, names=None, cancel=None, failed_first=None):
    """Esegue i passi nell'ordine; si ferma al primo fallimento. names limita ai passi indicati."""
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    env = build_env(env_cfg)
    configured = cfg.get('steps', [])
    if names == 'default':
        names = None
    if names is not None and (not isinstance(names, list) or not names or any(not isinstance(n, str) or n not in {s['name'] for s in configured} for n in names) or len(set(names)) != len(names)):
        return [{'name': 'configuration', 'command': '-', 'exit': -1, 'log': '', 'tail': 'Selettori di validazione non validi'}], []
    steps = [s for s in configured if names is None or s['name'] in names]
    # The pending list is task/mandate/base-scoped by the pipeline. Run those
    # tests before any full validation steps. Invalid/stale selectors never
    # replace the full run. A green subset is NOT a validation success.
    focused = None
    if isinstance(failed_first, dict):
        for index, step in enumerate(steps):
            if step.get('type') != 'test_suite' or step['name'] != failed_first.get('step'):
                continue
            ids = failed_first.get('tests')
            known = {c['name'] for c in step['tests']}
            if (isinstance(ids, list) and ids and all(isinstance(n, str) and n in known for n in ids)
                    and len(ids) == len(set(ids))):
                focused = run_suite(step, cwd, log_dir, env,
                                    step.get('timeout_seconds', cfg.get('timeout_seconds', 900)), cancel, only=ids)
                _append_step(log_dir, focused, step=step)
                if focused['exit'] != 0:
                    focused['validation_prefix'] = index
                    return [focused], steps
            break
    results = []
    for step in steps:
        if cancel is not None and cancel.is_set():
            results.append({'name': step['name'], 'command': suite_command(step) if step.get('type') == 'test_suite' else ' '.join(step['command']), 'exit': -1, 'log': '', 'tail': 'annullato'})
            _append_step(log_dir, results[-1])
            break
        out = None
        if step.get('type') == 'test_suite':
            res = run_suite(step, cwd, log_dir, env, step.get('timeout_seconds', cfg.get('timeout_seconds', 900)), cancel)
        elif step.get('type', 'command') == 'http_smoke':
            res = http_smoke(step, cwd, log_dir, env, cancel)
        else:
            # Only pnpm script graphs depend on mutable workspace contents.
            # Green direct commands do not produce progress evidence at all.
            profile = script_profile(step['command'], cwd) if pnpm_script(step['command']) else None
            r = run_process(step['command'], cwd, log_dir, f"validate-{step['name']}",
                            timeout=step.get('timeout_seconds', cfg.get('timeout_seconds', 900)), env=env, cancel=cancel)
            out = _command_output(r)
            res = {'name': step['name'], 'command': ' '.join(step['command']), 'exit': -1 if r.timed_out or r.cancelled else r.returncode,
                   'log': str(r.stdout_path), 'tail': _tail(out) + ('\n[timeout]' if r.timed_out else '')}
            if res['exit'] != 0 and not r.cancelled:
                after = script_profile(step['command'], cwd)
                if profile is None or profile == after:
                    res['progress'] = observe(after, r.stdout, r.stderr, complete=not r.timed_out)
        _append_step(log_dir, res, out, step=step, smoke=step.get('type') == 'http_smoke')
        if focused is not None and not results:
            res['failed_first_log'] = focused['log']
        results.append(res)
        if res['exit'] != 0:
            break
    return results, steps


def validation_ok(results, steps):
    if not steps or len(results) != len(steps):
        return False
    for r, s in zip(results, steps):
        if r['exit'] != 0 or r.get('focused') or r.get('name') != s['name']:
            return False
        if s.get('type') == 'test_suite':
            cases = r.get('test_results', [])
            if (not cases or [c.get('name') for c in cases] != [c['name'] for c in s['tests']]
                    or not all(c.get('exit') == 0 and c.get('complete') is True for c in cases)):
                return False
    return True
