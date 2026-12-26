"""Adapter per Claude Code CLI (`claude -p --output-format json`).

Classificazione ripresa da engine_v1: LIMIT (limiti che si azzerano da soli) e HARD_QUOTA
(credito esaurito, login assente): i secondi non sono mai trattati come pausa temporanea.
In review (ruolo invertibile) il risultato deve contenere un oggetto JSON {sha, verdict, report}.
Non verificato con il CLI reale in modalità review: dichiarato in docs/ADAPTERS.md.
"""
import json
import math
import os
import re
import shutil
from pathlib import Path

from .base import AUTH, CREDIT, ERROR, QUOTA, RATE_LIMIT, TRANSIENT, Adapter
from .protocol import strict_json

LIMIT = re.compile(r'(?i)(rate.limit exceeded|usage limit reached|you.ve hit your (?:usage )?limit|hit your (?:session |weekly )?limit|session limit|weekly limit|limit will reset|resets? (?:at )?\d|quota exceeded|HTTP 429|status code 429)')
OVERLOADED = re.compile(r'(?i)(overloaded|status code 529|HTTP 529|503 service unavailable|ECONNRESET|socket hang up|network error)')
# Solo frasi dei messaggi d'errore del CLI: parole generiche come «401» o «billing» possono comparire
# nel lavoro dell'agente (review rc1, M3) e non devono sospendere il servizio.
CREDIT_RE = re.compile(r'(?i)(credit balance is too low|out of credits|insufficient_quota|billing limit reached|your subscription (?:has )?expired)')
AUTH_RE = re.compile(r'(?i)(authentication failed|not logged in|invalid api key|please run /login|oauth token has expired|API Error: 401)')


class ClaudeCodeAdapter(Adapter):
    name = 'claude-code'
    supports = {'session_id': True, 'cost': True, 'reset_time': 'from_text', 'resume': False}

    def classify_failure(self, rc, stdout, stderr):
        blob = (stdout or '')[-4000:] + '\n' + (stderr or '')[-20000:]
        configured = super().classify_failure(rc, stdout, stderr)
        if configured != ERROR:
            return configured
        if CREDIT_RE.search(blob):
            return CREDIT
        if AUTH_RE.search(blob):
            return AUTH
        if LIMIT.search(blob):
            return QUOTA if re.search(r'(?i)(usage|session|weekly|limit will reset|hit your)', blob) else RATE_LIMIT
        if OVERLOADED.search(blob):
            return TRANSIENT
        return ERROR

    def prepare_command(self, mode, files):
        args = super().prepare_command(mode, files)
        native = Path(args[0]).stem.lower() == 'claude'
        if native and mode.startswith('recover_') and mode not in self.cfg.get('commands', {}):
            # Format-only recovery must not reopen the write-enabled worktree.
            # No built-in tools or MCP servers. The OS-user isolation limitation
            # still applies to configured commands and user-level hooks.
            empty = Path(files['prompt_file']).with_name('empty-mcp.json')
            empty.write_text('{"mcpServers":{}}', encoding='utf-8')
            args = [args[0], '-p', '--output-format', 'json', '--tools', '',
                    '--strict-mcp-config', '--mcp-config', str(empty)]
            if self.cfg.get('model'):
                args += [x.replace('{model}', self.cfg['model']) for x in self.cfg.get('model_args', ['--model', '{model}'])]
        if (native and ('-p' in args or '--print' in args)
                and '--output-format' in args and args[args.index('--output-format') + 1:][:1] == ['json']
                and self.cfg.get('structured_output', 'auto') is not False
                and not any(a == '--json-schema' or a.startswith('--json-schema=') for a in args)):
            # A JSON argument through cmd.exe/npm shims has not been validated
            # on Windows. Do not silently add an unverified quoting path.
            exe = shutil.which(args[0]) or args[0]
            if os.name != 'nt' or Path(exe).suffix.lower() not in ('.cmd', '.bat'):
                args += ['--json-schema', files['schema_json']]
        return args

    def parse_output(self, mode, stdout, files):
        try:
            obj = strict_json(stdout)
        except ValueError:
            return stdout, None, {'invalid': 'The JSON reply of Claude is not valid'}
        if isinstance(obj, list):
            results = [x for x in obj if isinstance(x, dict) and x.get('type') == 'result']
            if len(results) != 1:
                return stdout, None, {'invalid': 'The reply of Claude does not have exactly one result'}
            obj = results[0]
        if not isinstance(obj, dict) or obj.get('type') != 'result':
            return stdout, None, {'invalid': 'The reply of Claude has no result'}
        text = obj.get('result', '')
        cost = obj.get('total_cost_usd')
        if type(cost) not in (int, float) or not math.isfinite(cost) or cost < 0:
            cost = None
        meta = {'is_error': obj.get('is_error') is True, 'cost_usd': cost,
                'session_id': obj.get('session_id') if isinstance(obj.get('session_id'), str) else None,
                'usage': obj.get('usage') if isinstance(obj.get('usage'), dict) else {},
                'structured_present': 'structured_output' in obj}
        if 'is_error' in obj and type(obj['is_error']) is not bool:
            meta['invalid'] = 'The field is_error is not true or false'
        if not isinstance(text, str):
            meta['invalid'] = 'The field result is not text'
            text = stdout
        if obj.get('subtype') == 'error_max_structured_output_retries':
            meta['protocol_error'] = 'The provider used up its attempts to give a structured reply'
        return text, obj.get('structured_output'), meta
