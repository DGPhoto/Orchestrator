"""Esecuzione di processi esterni con timeout, gruppo di processi separato e log su file.

Ripreso da engine_v1.run: shim .cmd di Windows via cmd.exe, CREATE_NEW_PROCESS_GROUP o
start_new_session, terminazione dell'albero (taskkill /T /F o killpg), stdout e stderr su file.
Nuovo: annullamento cooperativo (STOP immediato), filtro dell'ambiente configurabile,
registrazione del PID per il recupero dopo un crash.
"""
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .util import OrchestratorError, stamp


class CommandNotFound(OrchestratorError):
    pass


@dataclass
class ProcResult:
    returncode: int
    stdout_path: Path
    stderr_path: Path
    duration: float
    timed_out: bool = False
    cancelled: bool = False
    pid: int = 0
    stdout: str = field(default='', repr=False)
    stderr: str = field(default='', repr=False)


def build_env(env_cfg, agent_id=None, extra=None):
    """Ambiente dei processi figli: rimuove prefissi e nomi configurati, variabili private agli agenti."""
    env = os.environ.copy()
    env['GIT_TERMINAL_PROMPT'] = '0'
    env['CI'] = '1'
    env['NO_COLOR'] = '1'
    for key in list(env):
        if key.upper().startswith('ORCH_'):
            env.pop(key, None)  # variabili dell'orchestratore (es. ORCH_KEY_DIR) mai ai processi figli
    prefixes = tuple(p.upper() for p in env_cfg.get('remove_prefixes', []))
    removed = {n.upper() for n in env_cfg.get('remove', [])}
    private = {k.upper(): set(v) for k, v in (env_cfg.get('agent_private') or {}).items()}
    for key in list(env):
        ku = key.upper()
        if (prefixes and ku.startswith(prefixes)) or ku in removed:
            env.pop(key, None)
        elif ku in private and agent_id not in private[ku]:
            env.pop(key, None)
    for k, ref in (env_cfg.get('set') or {}).items():
        # Solo riferimenti: "$NOME" copia il valore di un'altra variabile, mai valori in chiaro.
        if isinstance(ref, str) and ref.startswith('$') and ref[1:] in os.environ:
            env[k] = os.environ[ref[1:]]
    for k, v in (extra or {}).items():
        env[k] = v
    return env


def resolve_command(args):
    exe = shutil.which(args[0])
    if not exe:
        raise CommandNotFound(f'Comando non trovato: {args[0]}')
    command = [exe, *args[1:]]
    if os.name == 'nt' and Path(exe).suffix.lower() in ('.cmd', '.bat'):
        command = ['cmd.exe', '/d', '/c', subprocess.list2cmdline(command)]
    return command


def kill_tree(proc):
    if proc.poll() is not None:
        return
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            try:
                proc.kill()
            except ProcessLookupError:
                pass


def run_process(args, cwd, log_dir, label, *, stdin_text=None, timeout=900, env=None,
                cancel=None, on_start=None, keep_output=True):
    """Esegue un comando. Non solleva per exit code: il chiamante classifica il risultato."""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    command = resolve_command(args)
    flags = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    out_path = log_dir / f'{stamp()}-{label}.log'
    err_path = out_path.with_name(out_path.stem + '.stderr.log')
    start = time.monotonic()
    timed_out = cancelled = False
    with open(out_path, 'wb') as out, open(err_path, 'wb') as err:
        proc = subprocess.Popen(command, cwd=str(cwd), stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                stdout=out, stderr=err, env=env, **flags)
        if on_start:
            try:
                on_start(proc.pid)
            except Exception:
                pass
        data = stdin_text.encode('utf-8') if stdin_text is not None else None
        deadline = start + timeout if timeout else None
        first = True
        while True:
            try:
                proc.communicate(data if first else None, timeout=1.0)
                break
            except subprocess.TimeoutExpired:
                first = False
                if cancel is not None and cancel.is_set():
                    cancelled = True
                elif deadline is not None and time.monotonic() >= deadline:
                    timed_out = True
                if cancelled or timed_out:
                    kill_tree(proc)
                    proc.wait()
                    break
            except KeyboardInterrupt:
                kill_tree(proc)
                proc.wait()
                raise
            except (BrokenPipeError, ValueError):
                # stdin chiuso dal figlio: si continua ad attendere senza reinviare dati
                first = False
                data = None
    result = ProcResult(proc.returncode if proc.returncode is not None else -1, out_path, err_path,
                        time.monotonic() - start, timed_out, cancelled, proc.pid)
    if keep_output:
        result.stdout = out_path.read_text(encoding='utf-8', errors='replace')
        result.stderr = err_path.read_text(encoding='utf-8', errors='replace')
    return result
