"""Disponibilità degli agenti e dei servizi: quote, limiti temporanei, problemi permanenti.

Ogni servizio ha uno stato indipendente e persistente. Una quota esaurita produce una pausa,
mai un arresto; il ripristino è automatico all'orario dichiarato o con backoff configurabile.
Nessuna chiamata di prova agli agenti: il primo lavoro utile dopo l'attesa fa da verifica.
"""
from .util import iso

AVAILABLE, WAITING_QUOTA, WAITING_RATE_LIMIT = 'AVAILABLE', 'WAITING_QUOTA', 'WAITING_RATE_LIMIT'
TEMPORARILY_UNAVAILABLE, REQUIRES_HUMAN, DISABLED = 'TEMPORARILY_UNAVAILABLE', 'REQUIRES_HUMAN', 'DISABLED'
WAITING = (WAITING_QUOTA, WAITING_RATE_LIMIT, TEMPORARILY_UNAVAILABLE)


class Services:
    def __init__(self, store, clock, log):
        self.store = store
        self.clock = clock
        self.log = log
        self.data = store.get('services.json', {})

    def save(self):
        self.store.put('services.json', self.data)

    def get(self, sid):
        return self.data.setdefault(sid, {'status': AVAILABLE, 'reason': None, 'since': None, 'until': None,
                                          'next_attempt': None, 'last_attempt': None, 'attempts': 0,
                                          'tasks': [], 'waited_seconds': 0.0, 'generation': 0})

    def status(self, sid):
        return self.get(sid)['status']

    def usable(self, sid):
        s = self.get(sid)
        if s['status'] == AVAILABLE:
            return True
        if s['status'] in WAITING:
            return s.get('next_attempt') is not None and self.clock.now() >= s['next_attempt']
        return False

    def note_attempt(self, sid):
        s = self.get(sid)
        s['last_attempt'] = self.clock.now()
        self.save()

    def success(self, sid, expected_generation=None):
        s = self.get(sid)
        if expected_generation is not None and s.get('generation', 0) != expected_generation:
            return
        if s['status'] in (DISABLED, REQUIRES_HUMAN) or (s['status'] in WAITING and not self.usable(sid)):
            return
        if s['status'] != AVAILABLE:
            waited = self.clock.now() - (s.get('since') or self.clock.now())
            s['waited_seconds'] = s.get('waited_seconds', 0.0) + max(0.0, waited)
            self.log.info(sid.upper(), f'{sid}: servizio di nuovo disponibile dopo {int(waited // 60)} minuti',
                          agent=sid, event='service_available')
            s.update(status=AVAILABLE, reason=None, since=None, until=None, next_attempt=None, attempts=0, tasks=[])
            self.save()

    def temporary(self, sid, status, reason, reset_at, backoff, task=None):
        """Pausa automatica. reset_at dal provider se noto, altrimenti backoff crescente."""
        s = self.get(sid)
        if s['status'] in (DISABLED, REQUIRES_HUMAN):
            return False
        now = self.clock.now()
        first = s['status'] not in WAITING
        if first:
            s['since'] = now
            s['attempts'] = 0
        s['attempts'] += 1
        if reset_at:
            # piccolo margine: non riprendere prima del ripristino effettivo; se è già passato, subito
            nxt = max(reset_at + 30, now)
            source = 'orario dichiarato dal servizio'
        else:
            delays = backoff or [900]
            nxt = now + delays[min(s['attempts'] - 1, len(delays) - 1)]
            source = 'backoff'
        if s['status'] in WAITING:
            nxt = max(nxt, s.get('next_attempt') or 0)
        s.update(status=status, reason=reason[:500], until=reset_at, next_attempt=nxt, generation=s.get('generation', 0) + 1)
        if task and task not in s['tasks']:
            s['tasks'].append(task)
        self.save()
        level = 'WARN'
        msg = (f'{sid}: {"quota temporaneamente esaurita" if status == WAITING_QUOTA else "servizio temporaneamente non disponibile"}'
               f'; prossimo tentativo {iso(nxt)} ({source}, tentativo {s["attempts"]})')
        self.log.emit(level, sid.upper(), msg, agent=sid, task=task, event='service_wait',
                      status=status, next_attempt=iso(nxt), reset_at=iso(reset_at) if reset_at else None)
        return first

    def requires_human(self, sid, reason, task=None):
        s = self.get(sid)
        if s['status'] == DISABLED:
            return False
        changed = s['status'] != REQUIRES_HUMAN
        s.update(status=REQUIRES_HUMAN, reason=reason[:500], since=s.get('since') or self.clock.now(),
                 next_attempt=None, until=None, generation=s.get('generation', 0) + 1)
        if task and task not in s['tasks']:
            s['tasks'].append(task)
        self.save()
        if changed:
            self.log.error(sid.upper(), f'{sid}: intervento umano necessario ({reason[:200]})', agent=sid,
                           event='service_requires_human')
        return changed

    def set_enabled(self, sid, enabled, who):
        s = self.get(sid)
        s['generation'] = s.get('generation', 0) + 1
        if enabled:
            s.update(status=AVAILABLE, reason=None, since=None, until=None, next_attempt=None, attempts=0)
        else:
            s.update(status=DISABLED, reason=f'disattivato da {who}', since=self.clock.now())
        self.save()

    def retry_now(self, sid):
        s = self.get(sid)
        if s['status'] in WAITING or s['status'] == REQUIRES_HUMAN:
            s['status'] = WAITING_QUOTA if s['status'] == REQUIRES_HUMAN else s['status']
            s['next_attempt'] = self.clock.now()
            s['generation'] = s.get('generation', 0) + 1
            self.save()

    def waiting_alarm(self, sid, hours):
        s = self.get(sid)
        if s['status'] in WAITING and s.get('since') and hours:
            return (self.clock.now() - s['since']) > hours * 3600
        return False
