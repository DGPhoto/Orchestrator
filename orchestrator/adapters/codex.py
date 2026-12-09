"""Adapter per Codex CLI (`codex exec`), ripreso dalla review della v2.

Review: `--output-schema {schema_file} --output-last-message {output_file}`, sandbox read-only;
il file di output contiene il JSON {sha, verdict, report}. In sviluppo (ruolo invertibile) il
messaggio finale contiene la riga STATUS. Codex non restituisce costo né orario di ripristino
strutturati: l'orario si ricava solo dal testo dell'errore, se presente.
"""
import re

from .base import AUTH, CREDIT, ERROR, QUOTA, RATE_LIMIT, TRANSIENT, Adapter

QUOTA_RE = re.compile(r"(?i)(usage limit|you.ve hit your usage limit|quota exceeded|limit reached|try again at|weekly limit)")
RATE_RE = re.compile(r'(?i)(rate.limit|too many requests|HTTP 429|status 429|429 Too Many)')
CREDIT_RE = re.compile(r'(?i)(insufficient_quota|billing hard limit|credit balance is too low|out of credits|payment required|plan (?:has )?expired)')
AUTH_RE = re.compile(r'(?i)(not logged in|please log ?in|login required|authentication (?:failed|required)|401 Unauthorized|invalid api key)')
TRANSIENT_RE = re.compile(r'(?i)(stream disconnected|connection reset|timed out|503|502|overloaded|temporarily unavailable|network error)')


class CodexAdapter(Adapter):
    name = 'codex'
    supports = {'session_id': False, 'cost': False, 'reset_time': 'from_text', 'resume': False}

    def classify_failure(self, rc, stdout, stderr):
        configured = super().classify_failure(rc, stdout, stderr)
        if configured != ERROR:
            return configured
        blob = (stdout or '')[-2000:] + '\n' + (stderr or '')[-20000:]  # errori soprattutto su stderr; poco stdout
        if CREDIT_RE.search(blob):
            return CREDIT
        if QUOTA_RE.search(blob):
            return QUOTA
        if RATE_RE.search(blob):
            return RATE_LIMIT
        if AUTH_RE.search(blob):
            return AUTH
        if TRANSIENT_RE.search(blob):
            return TRANSIENT
        return ERROR
