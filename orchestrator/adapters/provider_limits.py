"""Read-only provider quota snapshots. Never persist raw session or CLI output."""
import json
import os
import re
import subprocess
from pathlib import Path

from ..core.procs import build_env, kill_tree, resolve_command, tracked_popen
from ..core.util import OrchestratorError, iso
from .quota_reset import finite_time, parse_reset, valid_reset


class ProviderReset(float):
    """Carry the source through AgentResult and ServiceWait until persistence."""

    def __new__(cls, timestamp, windows):
        value = super().__new__(cls, timestamp)
        value.windows = windows
        return value


# The names of the windows are saved in the state of existing projects: only what is shown is in English (V40).
SHOWN = {'sessione': 'session', 'settimana': 'week'}


def describe(windows):
    return ' · '.join(f'{SHOWN.get(name, name)} {w["used_percent"]:g}% used, reset {iso(w["resets_at"])}'
                      for name, w in windows.items())


def blocking_reset(windows, minimum=None):
    if minimum is not None and (type(minimum) not in (int, float) or not 0 < minimum <= 100):
        return None
    blocked = [w['resets_at'] for w in windows.values()
               if (w['used_percent'] >= 99.5 if minimum is None else w['used_percent'] > 100 - minimum)]
    return ProviderReset(max(blocked), windows) if blocked else None


def _codex(root):
    paths = sorted(root.rglob('*.jsonl'), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    for path in paths:
        if path.is_symlink() or not path.is_file():
            continue
        latest = None
        with path.open('rb') as stream:
            for line in stream:
                if b'"rate_limits"' not in line:
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if isinstance(event, dict):
                    payload = event.get('payload', event)
                    if isinstance(payload, dict) and payload.get('rate_limits') is not None:
                        latest = payload['rate_limits']
        if latest is not None:
            return latest
    return {}


def _claude(command, env, now, timeout):
    if not isinstance(command, list) or not command or not all(isinstance(a, str) for a in command):
        return {}
    if not finite_time(timeout) or timeout <= 0:
        return {}
    flags = {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session': True}
    with tracked_popen(resolve_command(command), env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **flags) as proc:
        try:
            stdout, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            proc.wait(timeout=5)
            return {}
        finally:
            proc.stdout.close()
        if proc.returncode:
            return {}
    obj = json.loads(stdout)
    if not isinstance(obj, dict) or obj.get('is_error') or not isinstance(obj.get('result'), str):
        return {}
    windows = {}
    key = None
    for part in re.split(r'(?i)\b((?:current\s+)?(?:session|week(?:ly)?))\b', obj['result']):
        if re.fullmatch(r'(?i)(?:current\s+)?(?:session|week(?:ly)?)', part):
            key = 'primary' if 'session' in part.lower() else 'secondary'
            continue
        match = re.search(r'(?i)(?<![\w.+-])(\d+(?:\.\d+)?)\s*%\s*used\b[^%]*?\b(resets?\b[^\n]*)', part)
        if key and key not in windows and match:
            windows[key] = dict(used_percent=float(match[1]),
                                resets_at=parse_reset(match[2], now, scheduling=True, exact=True))
    return windows


def read_limits(adapter, cfg, env_cfg, agent_id, now):
    quota = cfg.get('quota') or {}
    try:
        if adapter == 'codex':
            directory = quota.get('sessions_dir', '~/.codex/sessions')
            if not directory:
                return {}
            raw = _codex(Path(directory).expanduser())
        elif adapter == 'claude-code':
            command = quota.get('usage_command', ['claude', '-p', '/usage', '--output-format', 'json'])
            raw = _claude(command, build_env(env_cfg, agent_id), now, quota.get('usage_timeout_seconds', 15))
        else:
            return {}
        windows = {}
        for key, name in [('primary', 'sessione'), ('secondary', 'settimana')]:
            w = raw.get(key)
            if not isinstance(w, dict):
                continue
            used, reset = w.get('used_percent'), w.get('resets_at')
            if finite_time(used) and 0 <= used <= 100 and valid_reset(reset, now):
                windows[name] = dict(used_percent=used, resets_at=reset)
        return windows
    except (OrchestratorError, OSError, RuntimeError, ValueError, TypeError, AttributeError, OverflowError, subprocess.SubprocessError):
        return {}
