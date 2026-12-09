"""Adapter per Claude Code CLI (`claude -p --output-format json`).

Classificazione ripresa da engine_v1: LIMIT (limiti che si azzerano da soli) e HARD_QUOTA
(credito esaurito, login assente): i secondi non sono mai trattati come pausa temporanea.
In review (ruolo invertibile) il risultato deve contenere un oggetto JSON {sha, verdict, report}.
Non verificato con il CLI reale in modalità review: dichiarato in docs/ADAPTERS.md.
"""
import json
import re

from .base import AUTH, CREDIT, ERROR, QUOTA, RATE_LIMIT, TRANSIENT, Adapter, extract_json_object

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

    def parse_output(self, mode, stdout, files):
        try:
            obj = json.loads(stdout)
        except ValueError:
            return stdout, None, {'is_error': False, 'invalid': True}
        if isinstance(obj, list):  # stream completo: l'ultimo elemento è il risultato
            obj = next((x for x in reversed(obj) if isinstance(x, dict) and x.get('type') == 'result'), {})
        text = obj.get('result', '') if isinstance(obj, dict) else ''
        meta = {'is_error': bool(obj.get('is_error')) if isinstance(obj, dict) else False,
                'cost_usd': obj.get('total_cost_usd') if isinstance(obj, dict) else None,
                'session_id': obj.get('session_id') if isinstance(obj, dict) else None,
                'usage': obj.get('usage') if isinstance(obj, dict) else None}
        structured = extract_json_object(text) if mode == 'review' else None
        return text, structured, meta

    def finish(self, mode, r, files, res, now):
        res = super().finish(mode, r, files, res, now)
        if res.kind == 'ok' and mode == 'code':
            try:
                json.loads(r.stdout)
            except ValueError:
                res.kind = 'invalid_output'
                res.detail = 'Output Claude non è JSON'
        return res
