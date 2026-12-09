"""Firma delle richieste dell'operatore (HMAC-SHA256).

La chiave sta fuori dall'istanza e dai cloni (`~/.orchestrator/keys`, o ORCH_KEY_DIR), non passa
mai nell'ambiente dei processi figli e non compare nei log. Una richiesta scritta in control/inbox
senza firma valida (per esempio da un hook o da uno script eseguito dentro un clone) è rifiutata.
Limite dichiarato: codice eseguito con lo stesso utente del sistema operativo può leggere la chiave;
la firma impedisce le approvazioni accidentali o scritte da un agente nel proprio perimetro, non
sostituisce l'isolamento dell'utente.
"""
import hashlib
import hmac
import os
import secrets
from pathlib import Path

from .util import canonical_json


def key_dir():
    return Path(os.environ.get('ORCH_KEY_DIR') or (Path.home() / '.orchestrator' / 'keys'))


def key_path(instance):
    ident = hashlib.sha256(str(Path(instance).resolve()).lower().encode('utf-8')).hexdigest()[:24]
    return key_dir() / f'{ident}.key'


def control_key(instance, create=True):
    p = key_path(instance)
    try:
        return p.read_bytes()
    except FileNotFoundError:
        if not create:
            return None
    p.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    try:
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, 'wb') as f:
            f.write(key)
    except FileExistsError:
        pass
    return p.read_bytes()


def _payload(req):
    return canonical_json({k: req.get(k) for k in ('id', 'cmd', 'by', 'args', 'ts')}).encode('utf-8')


def sign(instance, req):
    req = dict(req)
    req['sig'] = hmac.new(control_key(instance), _payload(req), hashlib.sha256).hexdigest()
    return req


def verify(instance, req):
    key = control_key(instance, create=False)
    sig = req.get('sig')
    if not key or not isinstance(sig, str):
        return False
    return hmac.compare_digest(sig, hmac.new(key, _payload(req), hashlib.sha256).hexdigest())
