"""Supervisore minimo: riavvia il servizio dopo un crash, mai dopo uno STOP esplicito.

Non installa servizi di sistema: si lancia a mano o da un meccanismo del sistema operativo
già esistente (Utilità di pianificazione di Windows, systemd), vedi docs/OPERATIONS.md.
"""
import subprocess
import sys
import time

from .core.util import iso, read_json

BACKOFF = (10, 30, 60, 120, 300, 600)


def supervise(instance, approve_by=None):
    failures = 0
    first = True
    log = instance / 'logs' / 'supervisor.log'
    log.parent.mkdir(parents=True, exist_ok=True)

    def note(msg):
        line = f'{iso()} {msg}'
        print(line, flush=True)
        with open(log, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    while True:
        cmd = [sys.executable, '-m', 'orchestrator', '--instance', str(instance), 'start']
        if first and approve_by:
            cmd += ['--approve-plan', '--as', approve_by]
        first = False
        started = time.time()
        note(f'avvio servizio: {" ".join(cmd[1:])}')
        try:
            rc = subprocess.call(cmd)
        except KeyboardInterrupt:
            note('supervisore interrotto da tastiera')
            return 0
        svc = read_json(instance / 'state' / 'service.json', {})
        if rc == 0 or svc.get('stopped_by_operator') or svc.get('stop_requested'):
            note(f'servizio arrestato dall\'operatore (exit {rc}): nessun riavvio')
            return 0
        if rc == 2:
            note('servizio non avviabile (exit 2: configurazione o piano da correggere): nessun riavvio automatico')
            return rc
        if rc == 3:
            # Istanza già attiva: può essere il processo precedente che sta terminando. Si riprova con calma.
            note('istanza già attiva (exit 3): nuovo tentativo tra 60 s')
            time.sleep(60)
            continue
        failures = failures + 1 if time.time() - started < 600 else 1
        delay = BACKOFF[min(failures - 1, len(BACKOFF) - 1)]
        note(f'servizio terminato in modo anomalo (exit {rc}); riavvio tra {delay} s')
        time.sleep(delay)
