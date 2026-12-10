"""Interfaccia comune degli adapter e adapter generico a riga di comando.

Un adapter normalizza: avvio, esito, exit code, output strutturato, errori, quota e orario di
ripristino, consumo. Le capacità che un CLI non offre si dichiarano (`supports`), non si inventano.
"""
import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..core.procs import build_env, run_process
from ..core.util import write_json
from .protocol import (ProtocolError, normalize_code, normalize_review, schema_for, REVIEW_SCHEMA)

# Esiti normalizzati
OK, TIMEOUT, CANCELLED, QUOTA, RATE_LIMIT, TRANSIENT, AUTH, CREDIT, INVALID_OUTPUT, ERROR = (
    'ok', 'timeout', 'cancelled', 'quota', 'rate_limit', 'transient', 'auth', 'credit', 'invalid_output', 'error')
TEMPORARY = (QUOTA, RATE_LIMIT, TRANSIENT)
PERMANENT = (AUTH, CREDIT)


@dataclass
class AgentResult:
    kind: str
    text: str = ''
    structured: dict = None
    raw_structured: object = None
    exit_code: int = 0
    reset_at: float = None
    cost_usd: float = None
    session_id: str = None
    duration: float = 0.0
    log_path: str = ''
    stderr_path: str = ''
    detail: str = ''
    pid: int = 0
    usage: dict = field(default_factory=dict)

    @property
    def ok(self):
        return self.kind == OK


def parse_reset(text, now):
    """Orario di ripristino dichiarato dal provider, se riconoscibile; altrimenti None.

    Riconosce: «try again in N minutes/hours/seconds», «resets at 5:20am», «reset at 17:20»,
    timestamp ISO 8601, epoch Unix in un campo `reset`/`resets_at`. Non inventa orari.
    """
    if not text:
        return None
    m = re.search(r'(?i)(?:try again|retry|available again|resets?)\s+in\s+(\d+)\s*(?:hours?|hrs?|h)\s*(?:and\s*)?(\d+)\s*(?:minutes?|mins?|m)\b', text)
    if m:
        return now + int(m.group(1)) * 3600 + int(m.group(2)) * 60
    m = re.search(r'(?i)(?:try again|retry|available again|resets?)\s+in\s+(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)\b', text)
    if m:
        n = float(m.group(1))
        unit = m.group(2).lower()
        mult = 1 if unit.startswith('s') else 60 if unit.startswith('m') else 3600
        return now + n * mult
    m = re.search(r'(?i)"?(?:reset|resets_at|resetsAt|reset_at)"?\s*[:=]\s*(\d{10})(?:\.\d+)?', text)
    if m:
        v = float(m.group(1))
        return v if v > now - 86400 else None
    m = re.search(r'(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)', text)
    if m and re.search(r'(?i)(reset|again|until|available)', text):
        try:
            s = m.group(1).replace('Z', '+00:00')
            d = dt.datetime.fromisoformat(s)
            if d.tzinfo is None:
                d = d.astimezone()
            v = d.timestamp()
            if v > now:
                return v
        except ValueError:
            pass
    m = re.search(r'(?i)(?:resets?|reset at|try again at|available at|again at)\s*(?:at\s*)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b', text)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2) or 0)
        ampm = (m.group(3) or '').lower()
        if ampm == 'pm' and hour < 12:
            hour += 12
        if ampm == 'am' and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            return None
        local_now = dt.datetime.fromtimestamp(now).astimezone()
        cand = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cand.timestamp() <= now:
            cand += dt.timedelta(days=1)
        return cand.timestamp()
    return None



class Adapter:
    """Adapter generico: comando configurato, prompt su stdin/file/argomento, testo su stdout.

    In modalità review si aspetta un oggetto JSON {sha, verdict, report} nell'output
    (stdout o file `{output_file}` se il comando lo usa).
    """
    name = 'command'
    supports = {'session_id': False, 'cost': False, 'reset_time': 'from_text', 'resume': False}

    def __init__(self, agent_id, cfg, env_cfg, clock=None):
        self.id = agent_id
        self.cfg = cfg
        self.env_cfg = env_cfg
        self.clock = clock
        pats = cfg.get('error_patterns') or {}
        self.patterns = {k: [re.compile(p) for p in v] for k, v in pats.items()}

    # --- costruzione del comando
    def command(self, mode, files):
        args = []
        model = self.cfg.get('model')
        cmd = (self.cfg.get('commands', {}).get(mode)
               or self.cfg.get('commands', {}).get(mode.removeprefix('recover_'))
               or self.cfg['command'])
        for a in cmd:
            if a == '{model_args}':
                if model:
                    args += [x.replace('{model}', model) for x in self.cfg.get('model_args', [])]
                continue
            for k, v in files.items():
                a = a.replace('{' + k + '}', str(v))
            args.append(a)
        return args

    def matches(self, kind, text):
        return any(p.search(text or '') for p in self.patterns.get(kind, []))

    def classify_failure(self, rc, stdout, stderr):
        """Classificazione con i pattern configurati. Ordine: problemi permanenti prima.
        Si guarda soprattutto stderr: lo stdout può contenere il lavoro dell'agente (review rc1, M3)."""
        blob = (stdout or '')[-2000:] + '\n' + (stderr or '')[-20000:]
        for kind in (CREDIT, AUTH, QUOTA, RATE_LIMIT, TRANSIENT):
            if self.matches(kind, blob):
                return kind
        return ERROR

    def prepare_command(self, mode, files):
        return self.command(mode, files)

    def parse_output(self, mode, stdout, files):
        """Testo dell'agente, oggetto strutturato (review), metadati."""
        text = stdout
        out = files.get('output_file')
        if out and Path(out).exists():
            text = Path(out).read_text(encoding='utf-8', errors='replace')
        elif files.get('output_required'):
            return text, None, {'invalid': 'File della risposta finale assente'}
        return text, None, {}

    def run(self, mode, prompt, workdir, job_dir, timeout=None, cancel=None, on_start=None):
        job_dir = Path(job_dir)
        job_dir.mkdir(parents=True, exist_ok=True)
        now = self.clock.now() if self.clock else __import__('time').time()
        schema = schema_for(mode)
        files = {'prompt_file': job_dir / 'prompt.md', 'output_file': job_dir / 'output.txt',
                 'schema_file': job_dir / 'response-schema.json', 'schema_json': json.dumps(schema, separators=(',', ':')),
                 'workdir': Path(workdir)}
        files['prompt_file'].write_text(prompt, encoding='utf-8')
        write_json(files['schema_file'], schema)
        if files['output_file'].exists():
            files['output_file'].rename(job_dir / f'output.stale-{int(now)}.txt')
        args = self.prepare_command(mode, files)
        files['schema_requested'] = any(a in ('--json-schema', '--output-schema') or a.startswith(('--json-schema=', '--output-schema=')) for a in args)
        files['output_required'] = any(a == '--output-last-message' or a.startswith('--output-last-message=') for a in args)
        stdin = prompt if self.cfg.get('input', 'stdin') == 'stdin' else None
        if self.cfg.get('input') == 'arg':
            import os
            import shutil
            exe = shutil.which(args[0]) or ''
            if os.name == 'nt' and exe.lower().endswith(('.cmd', '.bat')):
                raise ValueError('input "arg" non ammesso con uno shim .cmd/.bat: il prompt sarebbe interpretato da cmd.exe; usare stdin o file')
            args.append(prompt)
        env = build_env(self.env_cfg, self.id)
        r = run_process(args, workdir, job_dir, f'{self.id}-{mode}', stdin_text=stdin,
                        timeout=timeout or self.cfg.get('timeout_seconds', 2700), env=env, cancel=cancel,
                        on_start=on_start)
        res = AgentResult(kind=OK, exit_code=r.returncode, duration=r.duration, log_path=str(r.stdout_path),
                          stderr_path=str(r.stderr_path), pid=r.pid)
        if r.cancelled:
            res.kind = CANCELLED
            return res
        if r.timed_out:
            res.kind = TIMEOUT
            return res
        # Gli orari «fra N minuti» si contano dalla fine della sessione, non dall'inizio (review rc1, M4).
        return self.finish(mode.removeprefix('recover_'), r, files, res, now + r.duration)

    def finish(self, mode, r, files, res, now):
        # Parse provider metadata even on nonzero exits: structured-output
        # exhaustion is a protocol failure, not another coding assignment.
        try:
            text, structured, meta = self.parse_output(mode, r.stdout, files)
        except (ValueError, TypeError) as ex:
            text, structured, meta = r.stdout, None, {'invalid': str(ex)}
        res.text = text if isinstance(text, str) else r.stdout
        res.raw_structured = structured
        res.cost_usd = meta.get('cost_usd')
        res.session_id = meta.get('session_id')
        res.usage = meta.get('usage') or {}
        if r.returncode != 0 or meta.get('is_error'):
            res.kind = self.classify_failure(r.returncode or 1, r.stdout, r.stderr)
            res.detail = (r.stderr or res.text or r.stdout)[-2000:]
            if res.kind in TEMPORARY:
                res.reset_at = parse_reset(r.stderr + '\n' + r.stdout, now)
            # Only an explicit provider schema-exhaustion result is a protocol
            # error on failure. Do not reinterpret a crash/quota as DONE.
            if res.kind == ERROR and meta.get('protocol_error'):
                res.kind, res.detail = INVALID_OUTPUT, meta['protocol_error']
            return res
        try:
            if meta.get('invalid') or meta.get('protocol_error'):
                raise ProtocolError(meta.get('protocol_error') or str(meta['invalid']))
            explicit = bool(meta.get('structured_present'))
            if not explicit and structured is None:
                from .protocol import protocol_object
                structured = protocol_object(res.text, required=bool(files.get('schema_requested') or mode == 'review'),
                                             field='status' if mode == 'code' else 'verdict')
                res.raw_structured = structured
                explicit = structured is not None
            normalize = normalize_code if mode == 'code' else normalize_review
            res.structured = normalize(res.text, structured, explicit=explicit)
        except ProtocolError as ex:
            res.kind, res.detail = INVALID_OUTPUT, str(ex)
        return res
