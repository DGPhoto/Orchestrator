"""Disponibilità degli agenti e dei servizi: quote, limiti temporanei, problemi permanenti.

Ogni servizio ha uno stato indipendente e persistente. Una quota esaurita produce una pausa,
mai un arresto; il ripristino è automatico all'orario dichiarato o con backoff configurabile.
Nessuna chiamata di prova agli agenti: il primo lavoro utile dopo l'attesa fa da verifica.
"""
from .util import iso
from ..adapters.provider_limits import ProviderReset, describe
from ..adapters.quota_reset import MAX_RESET_DELAY, RESET_PARSER_VERSION, finite_time, parse_reset, plausible_reset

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
        s = self.get(sid)
        if s['status'] in WAITING and s.get('provider_limits'):
            try:
                return s['status'] + ' · ' + describe(s['provider_limits'])
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
                # An optional snapshot cannot make legacy service state unusable.
                pass
        return s['status']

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
            s.pop('provider_limits', None)
            s.update(status=AVAILABLE, reason=None, since=None, until=None, next_attempt=None, attempts=0, tasks=[])
            self.save()

    def repair_waits(self, backoffs):
        """Under the coordinator lock, repair legacy/implausible temporary waits.

        Preserve genuine verified waits and operator-disabled/permanent states.
        Legacy reset evidence is re-parsed only from the saved reason, not the
        previously selected timestamp. Missing evidence uses bounded backoff.
        """
        now = self.clock.now()
        changed = False
        for sid, s in self.data.items():
            if s.get('status') not in WAITING:
                continue
            nxt, until = s.get('next_attempt'), s.get('until')
            plausible = (finite_time(nxt) and nxt <= now + MAX_RESET_DELAY + 60
                         and (until is None or finite_time(until) and until <= now + MAX_RESET_DELAY))
            if s.get('reset_parser') == RESET_PARSER_VERSION and plausible:
                continue
            if plausible and until is None and finite_time(nxt):
                # Old fallback waits have no untrusted provider timestamp.
                continue
            origin = s.get('reset_observed_at') or s.get('since') or s.get('last_attempt')
            parsed = parse_reset(s.get('reason') or '', origin, scheduling=True) if finite_time(origin) and origin <= now else None
            if parsed is not None:
                new = max(now, parsed + 30)
            else:
                delays = backoffs.get(sid) or [900]
                new = now + min(7200, max(1, delays[0]))
            s.pop('provider_limits', None)
            s.update(until=parsed, next_attempt=new, reset_parser=RESET_PARSER_VERSION,
                     generation=s.get('generation', 0) + 1)
            changed = True
            self.log.emit('WARN', sid.upper(), f'{sid}: repaired unverified/implausible quota wait; next attempt {iso(new)}',
                          agent=sid, event='service_wait_repaired', old_next_attempt=nxt,
                          old_until=until, next_attempt=iso(new))
        if changed:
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
        windows = reset_at.windows if isinstance(reset_at, ProviderReset) else None
        if windows:
            reset_at = float(reset_at)
        if reset_at is not None and not plausible_reset(reset_at, now):
            self.log.emit('WARN', sid.upper(), f'{sid}: ignored implausible reset time; using backoff',
                          agent=sid, task=task, event='service_reset_rejected')
            reset_at = windows = None
        if reset_at is not None:
            # piccolo margine: non riprendere prima del ripristino effettivo; se è già passato, subito
            nxt = max(reset_at + (60 if windows else 30), now)
            source = 'orario dichiarato dal servizio'
        else:
            delays = backoff or [900]
            nxt = now + min(MAX_RESET_DELAY, max(1, delays[min(s['attempts'] - 1, len(delays) - 1)]))
            source = 'backoff'
        old_next = s.get('next_attempt')
        old_until = s.get('until')
        previous = s.pop('provider_limits', None)
        if (s['status'] in WAITING and s.get('reset_parser') == RESET_PARSER_VERSION
                and finite_time(old_next) and now < old_next <= now + MAX_RESET_DELAY + 60):
            # Concurrent failures can arrive in either order. Prefer provider
            # evidence over fallback, then the later of equally reliable waits.
            if (bool(previous), old_next) > (bool(windows), nxt):
                nxt, reset_at = old_next, old_until
                windows = None
                if previous:
                    s['provider_limits'] = previous
                    reason = s.get('reason') or reason
                source = 'previous verified wait'
        if windows:
            s['provider_limits'] = windows
            reason = describe(windows) + ' · ' + reason
        s.update(status=status, reason=reason[:500], until=reset_at, next_attempt=nxt, reset_parser=RESET_PARSER_VERSION, reset_observed_at=now,
                 generation=s.get('generation', 0) + 1)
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
        s.pop('provider_limits', None)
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
