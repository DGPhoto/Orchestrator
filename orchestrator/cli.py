"""Interfaccia operativa.

  python -m orchestrator --instance DIR start [--approve-plan] [--as ID]
  python -m orchestrator --instance DIR supervise [--approve-plan] [--as ID]
  python -m orchestrator --instance DIR status | progress | questions [--all] | services
  python -m orchestrator --instance DIR logs [--follow] [--task T] [--agent A] [--level warning] [--lines N]
  python -m orchestrator --instance DIR pause|resume|stop [--now] [--as ID]
  python -m orchestrator --instance DIR answer Q-001 [--as ID] (--text TESTO | --file F)
  python -m orchestrator --instance DIR approve APPROVAL_ID [--as ID] [--note TESTO]
  python -m orchestrator --instance DIR plan validate [FILE] | plan apply FILE [--as ID] --reason TESTO | plan status
  python -m orchestrator --instance DIR scope add TASK PATH... [--as ID] --reason TESTO
  python -m orchestrator --instance DIR task suspend|reactivate|redevelop TASK [--as ID] --reason TESTO
  python -m orchestrator --instance DIR task priority TASK P2 [--as ID] --reason TESTO
  python -m orchestrator --instance DIR task complete-manual TASK [--as ID] [--note TESTO]
  python -m orchestrator --instance DIR budget set KEY VALUE [--as ID]
  python -m orchestrator --instance DIR service enable|disable|retry SERVICE [--as ID]
  python -m orchestrator --instance DIR integration accept REPO BRANCH [--as ID]
  python -m orchestrator --instance DIR migrate-v2 --v2-home DIR [--apply --confirm-v2-stopped] [--as ID]
  python -m orchestrator ork [--instance DIR] start|stop|pause|resume|status|log|questions|answer|doctor|...
      (comandi semplici dei lanciatori ork / ork.cmd: vedi orchestrator/ui/commands.py)
  python -m orchestrator ork [--instance DIR] [menu]
      (senza comando, in un terminale, apre il menu numerato: vedi orchestrator/ui/menu.py)

I comandi di modifica non scrivono lo stato: depositano una richiesta in control/inbox che il servizio
valida, applica al primo punto sicuro e registra. Se il servizio è fermo, la richiesta resta in coda.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import __version__
from .core.config import STRUCTURE_ERRORS, ConfigError, IdentityError, load_config
from .core.eventlog import format_event, match, read_events
from .core.plan import plan_hash, validate_plan
from .core import controlauth
from .core.util import acquire_stable, iso, is_locked, pid_alive, read_json, stamp, write_json
from .ui.commands import Stop
from .ui.home import installation_folder

ENGINE_ROOT = Path(__file__).resolve().parent.parent   # the installation this code runs from


# --- order of the operator requests (V44) -------------------------------------------------------
#
# The engine applies the files of control/inbox in the order of their names. The name starts with a
# sequence number, never with the time: the system clock can go back (WSL after a sleep, NTP). The
# time that follows the number is only information. The letter sorts after every digit, so the requests
# queued by previous versions (named by time, "2026...") are applied first, in the order they already had.
SEQUENCE_FILE = 'sequence'               # no .json suffix: it is not a request
SEQUENCE_LOCK = 'sequence.lock'
SEQUENCE_DIGITS = 10
SEQUENCE_NAME = re.compile(r'r([0-9]{%d})-.*\.json' % SEQUENCE_DIGITS)
SEQUENCE_WAIT_SECONDS = 30.0             # the lock is held for one small write


class RequestNotSent(Stop, ConfigError):
    """The request was not saved. Both command lines show the text without a traceback."""


def _highest_in(folder):
    """Highest sequence number among the request files of a folder (0 if none)."""
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return 0
    numbers = [int(m.group(1)) for m in map(SEQUENCE_NAME.fullmatch, names) if m]
    # A file put there by hand with an absurd number must not use up the sequence.
    return max((n for n in numbers if n < 10 ** (SEQUENCE_DIGITS - 1)), default=0)


def _next_sequence(control):
    """Next number; call it while holding the lock. The counter can be missing, damaged or older than
    the queue (files restored from a copy): the requests on disk are then the reference."""
    try:
        last = read_json(control / SEQUENCE_FILE)['last']
        valid = type(last) is int and 0 <= last < 10 ** SEQUENCE_DIGITS - 1
    except (FileNotFoundError, ValueError, TypeError, KeyError, RecursionError):
        valid = False
    if not valid:
        last = _highest_in(control / 'processed')
    number = max(last, _highest_in(control / 'inbox')) + 1
    write_json(control / SEQUENCE_FILE, {'last': number})
    return number


@contextmanager
def _sequence_lock(control):
    """One sender at a time, across processes. The system frees the lock if its holder dies."""
    end = time.monotonic() + SEQUENCE_WAIT_SECONDS
    while (lock := acquire_stable(control / SEQUENCE_LOCK)) is None:
        if time.monotonic() >= end:
            raise RequestNotSent('Your request was not sent: another Orchestrator command is not responding. '
                                 'Close the other Orchestrator windows, except the log, and try again.')
        time.sleep(0.01)
    try:
        yield
    finally:
        lock.release()


def post(instance, cmd, who, args):
    """Deposit a signed operator request in control/inbox and return its id.

    The number is taken and the request published under the same lock, so requests appear in the order
    of their numbers. The time in the name and in ``ts`` is only information for the reader."""
    control = instance / 'control'
    inbox = control / 'inbox'
    inbox.mkdir(parents=True, exist_ok=True)
    with _sequence_lock(control):
        rid = f'r{_next_sequence(control):0{SEQUENCE_DIGITS}d}-{stamp()}-{uuid.uuid4().hex[:8]}'
        write_json(inbox / f'{rid}.json', controlauth.sign(instance, {'id': rid, 'cmd': cmd, 'by': who, 'args': args, 'ts': iso()}))
    return rid


def processed_result(instance, rid):
    out = instance / 'control' / 'processed' / f'{rid}.json'
    return read_json(out)['result'] if out.exists() else None


def send(instance, cmd, who, args, wait=10.0):
    rid = post(instance, cmd, who, args)
    running = service_running(instance)
    if not running:
        print(f'Richiesta {rid} in coda: il servizio non è in esecuzione, sarà applicata al prossimo avvio.')
        return 0
    out = instance / 'control' / 'processed' / f'{rid}.json'
    end = time.time() + wait
    while time.time() < end:
        if out.exists():
            res = read_json(out)['result']
            print(('OK' if res.get('ok') else 'RIFIUTATO') + (f": {res.get('error') or res.get('message')}" if res.get('error') or res.get('message') else ''))
            for w in res.get('warnings', []) or []:
                print('avviso:', w)
            return 0 if res.get('ok') else 1
        time.sleep(0.5)
    print(f'Richiesta {rid} accodata: sarà applicata al prossimo punto sicuro (passi in corso).')
    return 0


def service_running(instance):
    # Nessun tentativo di prendere il lock dell'istanza: si guarda l'heartbeat (review rc2).
    hb = read_json(instance / 'state' / 'heartbeat.json', {})
    return (instance / 'RUNNING.lock').exists() and time.time() - hb.get('epoch', 0) < 180


def engine_active(instance):
    """The service or its supervisor holds the instance lock."""
    return is_locked(instance / 'instance.lock') or is_locked(instance / 'supervisor.lock')


def cmd_status(instance):
    svc = read_json(instance / 'state' / 'service.json', {})
    hb = read_json(instance / 'state' / 'heartbeat.json', {})
    age = time.time() - hb.get('epoch', 0) if hb else None
    running = service_running(instance)
    print(f"Progetto: {svc.get('project_name', '-')} · piano rev. {(svc.get('plan') or {}).get('rev', '-')}")
    print(f"Stato: {svc.get('status', '-')}" + (f" – {svc.get('status_reason')}" if svc.get('status_reason') else ''))
    print(f"Processo: {'attivo' if running else 'non attivo'} (pid {svc.get('pid', '-')}), heartbeat " + (f'{int(age)} s fa' if age is not None else 'assente'))
    if svc.get('config_reload_pending'):
        print(svc['config_reload_pending']['message'])
    if svc.get('paused'):
        print(f"In pausa da {svc.get('paused_by')}")
    if svc.get('safe_mode'):
        print(f"MODALITÀ PROTETTA: {svc['safe_mode'].get('reason')}")
    for k, v in (svc.get('quarantined') or {}).items():
        print(f'Quarantena {k}: {v.get("reason")}')
    print('In esecuzione: ' + (', '.join(hb.get('jobs') or []) or 'nessun passo'))
    from .adapters.provider_limits import describe, read_limits
    try:
        cfg = load_config(instance)
    except (ConfigError, OSError, ValueError, TypeError, KeyError, AttributeError):
        # Offline status must remain available even with a broken project.json.
        pass
    else:
        from .core.validation import bash_warning, validation_commands
        validation = cfg.data['validation']
        for step in validation['pre_steps'] + validation['steps']:
            for command in validation_commands(step):
                warning = bash_warning(command)
                if warning:
                    print(warning)
        for aid, agent in cfg.agents.items():
            windows = read_limits(agent.get('adapter'), agent, cfg.data['env'], aid, time.time())
            if windows:
                print(f'Limiti {aid}: {describe(windows)}')
    from .core.state import Store
    tasks = Store(instance).tasks()
    plan = read_json(instance / 'state' / 'plan' / 'current.json', {'tasks': []})
    for t in plan.get('tasks', []):
        s = tasks.get(t['id'], {})
        st = s.get('status') or ('PENDING' if t.get('status', 'approved') == 'approved' else t.get('status', '').upper())
        extra = ''
        if s.get('blocked'):
            extra = f" · {s['blocked'].get('question')}: {s['blocked'].get('reason', '')[:100]}"
        elif s.get('waiting_reason'):
            extra = f" · {s['waiting_reason']}"
        print(f"  {t['id']:<8} {t.get('priority', ''):<3} {st:<20} {s.get('step') or '':<9} {(s.get('expected_head') or '')[:12]:<12} {t['title'][:50]}{extra}")
    return 0


def cmd_logs(instance, a):
    def show():
        rows = [r for r in read_events(instance / 'logs') if match(r, a.task, a.agent, a.level)]
        return rows
    rows = show()
    for r in rows[-a.lines:]:
        print(format_event(r))
    if not a.follow:
        return 0
    seen = len(rows)
    try:
        while True:
            time.sleep(1)
            rows = show()
            if len(rows) < seen:  # rotazione
                seen = 0
            for r in rows[seen:]:
                print(format_event(r), flush=True)
            seen = len(rows)
    except KeyboardInterrupt:
        return 0


def cmd_questions(instance, show_all):
    data = read_json(instance / 'questions' / 'questions.json', {'items': []})
    items = data['items'] if show_all else [q for q in data['items'] if q['status'] == 'open']
    if not items:
        print('Nessuna domanda' + ('' if show_all else ' aperta'))
    for q in items:
        print(f"{q['id']} [{q['status']}] {q.get('task') or '-'} → {q['recipient']} ({q['created']})")
        print('   ' + q['problem'][:800].replace('\n', '\n   '))
        if q.get('recommendation'):
            print('   Raccomandazione: ' + q['recommendation'][:400])
        if q.get('answer'):
            print(f"   Risposta di {q.get('answered_by')}: {q['answer'][:400]}")
    return 0


def cmd_services(instance):
    data = read_json(instance / 'state' / 'services.json', {})
    if not data:
        print('Tutti i servizi disponibili (nessun evento registrato)')
    for sid, s in sorted(data.items()):
        nxt = f" · prossimo tentativo {iso(s['next_attempt'])}" if s.get('next_attempt') else ''
        until = f" · ripristino dichiarato {iso(s['until'])}" if s.get('until') else ''
        print(f"{sid:<24} {s['status']:<24}{nxt}{until}" + (f" · {s['reason'][:120]}" if s.get('reason') else ''))
    return 0


def cmd_plan(instance, a):
    if a.plan_cmd == 'validate':
        path = Path(a.file) if a.file else instance / 'plan.json'
        cfg = load_config(instance)
        plan = read_json(path)
        errors, warnings = validate_plan(plan, cfg, cfg.data['workers']['development'])
        for w in warnings:
            print('avviso:', w)
        for e in errors:
            print('errore:', e)
        print(f"{'NON VALIDO' if errors else 'VALIDO'} · {len(plan.get('tasks', []))} task · hash {plan_hash(plan)[:12]}")
        return 1 if errors else 0
    if a.plan_cmd == 'status':
        svc = read_json(instance / 'state' / 'service.json', {})
        p = svc.get('plan') or {}
        print(f"Revisione installata: {p.get('rev', '-')} · {p.get('sha', '-')} · da {p.get('by', '-')} il {p.get('installed', '-')}")
        disk = instance / 'plan.json'
        if disk.exists():
            h = plan_hash(read_json(disk))
            print('plan.json su disco: ' + ('uguale alla revisione installata' if h == p.get('sha') else f'DIVERSO ({h[:12]}): usare "plan apply" per installarlo'))
        return 0
    if a.plan_cmd == 'apply':
        plan = read_json(Path(a.file))
        return send(instance, 'plan-apply', a.who, {'plan': plan, 'reason': a.reason, 'expected_sha': a.expected_sha})
    return 2


def _engine_with_use(a, instance, p):
    """Every engine start holds a shared use of the installation it runs from, so that install.py does
    not replace or remove the engine files while it runs (V20, X09). ``supervise`` passes its use to the
    ``start`` processes it launches."""
    from .core.util import INSTALL_USE_ENV, InstallationBusy, InstallationUse
    use = InstallationUse(installation_folder(ENGINE_ROOT), instance, a.cmd)
    try:
        use.acquire()
    except InstallationBusy as ex:
        print(ex, file=sys.stderr)
        return 3
    before = os.environ.get(INSTALL_USE_ENV)
    try:
        if a.cmd == 'supervise' and use.path is not None:
            os.environ[INSTALL_USE_ENV] = str(use.path)
        return _engine(a, instance, p)
    finally:
        if a.cmd == 'supervise' and use.path is not None:
            if before is None:
                os.environ.pop(INSTALL_USE_ENV, None)
            else:
                os.environ[INSTALL_USE_ENV] = before
        use.release()


PARENT_WAIT_SECONDS = 60.0


def join_parent(svc, token, sleep=time.sleep, monotonic=time.monotonic):
    """The engine has started, for ``ork start`` (V11): tell the parent process and begin no work until it agrees.
    From then on the parent can ask for a stop between two steps (core/managed.py, check_drain). False: the
    parent gave this version up. A parent that ended meanwhile never keeps the work from starting."""
    from .core import managed
    end, told = monotonic() + PARENT_WAIT_SECONDS, False
    while monotonic() < end:
        if not told:
            try:
                write_json(svc.instance / 'manager' / 'ready.json',
                           {'nonce': token, 'pid': os.getpid(), 'version': __version__, 'epoch': time.time()})
            except OSError:     # disk full or file in use, perhaps only for a moment
                sleep(0.5)
                continue
            told, end = True, monotonic() + PARENT_WAIT_SECONDS
        try:
            state = managed.state(svc.instance)
        except (OSError, ValueError):
            state = {}
        if isinstance(state, dict) and state.get('nonce') == token:
            if state.get('phase') != 'ACTIVE':
                return False
            svc.manager_token = token
            return True
        sleep(0.1)
    return told     # never work if the parent cannot know it: it could take this engine for one that hangs


def forget_ended_parent(instance):
    """A parent that ended suddenly (computer turned off) left the file by which it spoke to its engine: a direct
    start would be refused because of it."""
    path = instance / 'manager' / 'state.json'
    try:
        if read_json(path, {}).get('parent') == 'ork' and not pid_alive(
                read_json(instance / 'manager' / 'parent.json', {}).get('pid')):
            path.unlink(missing_ok=True)
    except (OSError, ValueError, AttributeError):
        pass


def _engine(a, instance, p):
    if a.cmd == 'supervise':
        from .ui.updates import supervise_managed
        code = supervise_managed(ENGINE_ROOT, instance, a.approve_plan and a.who)
        if code is not None:
            return code
        from .supervisor import supervise  # not an installation that updates itself
        return supervise(instance, a.approve_plan and a.who)
    from .core.service import EXIT_BUSY, EXIT_CONFIG, EXIT_CRASH, InstanceBusy, Service, StartupRefused
    try:
        svc = Service(instance)
    except (ConfigError, *STRUCTURE_ERRORS) as ex:
        print(f'Configurazione o stato non leggibile: {ex}', file=sys.stderr)
        return EXIT_CONFIG
    except OSError as ex:  # a file in use for a moment: the supervisor tries again (V38)
        print(f'Configurazione o stato non leggibile: {ex}', file=sys.stderr)
        return EXIT_CRASH
    try:
        if a.recover_only and a.approve_plan:
            p.error('--recover-only cannot install a plan')
        if not a.parent_token:
            forget_ended_parent(instance)
        svc.start(a.who if a.approve_plan else None, recover_only=a.recover_only,
                  managed_token=a.managed_token)
    except InstanceBusy as ex:
        print(ex, file=sys.stderr)
        return EXIT_BUSY
    except StartupRefused as ex:
        svc.log.error('ORCHESTRATOR', f'Avvio rifiutato: {ex}', event='start_refused')
        return EXIT_CONFIG
    except Exception as ex:  # errori transitori (file bloccati, rete): il supervisore riprova
        svc.log.error('ORCHESTRATOR', f'Avvio non riuscito: {type(ex).__name__}: {ex}', event='start_failed')
        return EXIT_CRASH
    if a.parent_token and not join_parent(svc, a.parent_token):
        svc.shutdown()  # nothing was started: the parent goes back to the version before
        return EXIT_CRASH
    return svc.run_forever()


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv[:1] == ['ork']:
        # Simple commands of the ork launchers (start, stop, status, log, doctor...).
        from .ui.updates import run_selected_version
        code = run_selected_version(ENGINE_ROOT, argv)
        if code is not None:
            return code
        from .ui.commands import main as orch_main
        return orch_main(argv[1:])
    p = argparse.ArgumentParser(prog='orchestrator', description='Orchestratore generico per lo sviluppo assistito da agenti')
    p.add_argument('--instance', default=os.environ.get('ORCH_INSTANCE', '.'), help='directory dell\'istanza (project.json, plan.json, stato)')
    p.add_argument('--version', action='version', version=__version__)
    sub = p.add_subparsers(dest='cmd', required=True)

    def who(sp):
        sp.add_argument('--as', dest='who', metavar='ID', help='Use this identity instead of governance.default_human or human.')

    sp = sub.add_parser('start')
    sp.add_argument('--recover-only', action='store_true')
    sp.add_argument('--managed-token', help=argparse.SUPPRESS)
    sp.add_argument('--parent-token', help=argparse.SUPPRESS)
    sp.add_argument('--approve-plan', action='store_true')
    who(sp)
    sp = sub.add_parser('supervise')
    sp.add_argument('--approve-plan', action='store_true')
    who(sp)
    sub.add_parser('status')
    sub.add_parser('progress')
    sp = sub.add_parser('questions')
    sp.add_argument('--all', action='store_true')
    sub.add_parser('services')
    sp = sub.add_parser('logs')
    sp.add_argument('--follow', '-f', action='store_true')
    sp.add_argument('--task')
    sp.add_argument('--agent')
    sp.add_argument('--level')
    sp.add_argument('--lines', type=int, default=50)
    for name in ('pause', 'resume'):
        who(sub.add_parser(name))
    sp = sub.add_parser('stop')
    sp.add_argument('--now', action='store_true')
    who(sp)
    sp = sub.add_parser('answer')
    sp.add_argument('question')
    sp.add_argument('--text')
    sp.add_argument('--file')
    sp.add_argument('--lift-quarantine', action='store_true')
    who(sp)
    sp = sub.add_parser('approve')
    sp.add_argument('approval')
    sp.add_argument('--task')
    sp.add_argument('--stage', choices=['start', 'integrate'])
    sp.add_argument('--note', default='')
    who(sp)
    sp = sub.add_parser('plan')
    sp.add_argument('plan_cmd', choices=['validate', 'apply', 'status'])
    sp.add_argument('file', nargs='?')
    sp.add_argument('--reason', default='')
    sp.add_argument('--expected-sha')
    who(sp)
    sp = sub.add_parser('scope')
    sp.add_argument('action', choices=['add'])
    sp.add_argument('task')
    sp.add_argument('paths', nargs='+')
    sp.add_argument('--reason', required=True)
    who(sp)
    sp = sub.add_parser('task')
    sp.add_argument('action', choices=['suspend', 'reactivate', 'redevelop', 'priority', 'complete-manual'])
    sp.add_argument('task')
    sp.add_argument('value', nargs='?')
    sp.add_argument('--reason', default='')
    sp.add_argument('--note', default='')
    who(sp)
    sp = sub.add_parser('budget')
    sp.add_argument('action', choices=['set'])
    sp.add_argument('key')
    sp.add_argument('value')
    who(sp)
    sp = sub.add_parser('service')
    sp.add_argument('action', choices=['enable', 'disable', 'retry'])
    sp.add_argument('service')
    who(sp)
    sp = sub.add_parser('integration')
    sp.add_argument('action', choices=['accept'])
    sp.add_argument('repo')
    sp.add_argument('branch')
    who(sp)
    who(sub.add_parser('safe-mode-clear'))
    sp = sub.add_parser('processes')
    sp.add_argument('action', choices=['list', 'reconcile'])
    sp.add_argument('--confirm-ended', dest='marker')
    sp.add_argument('--reason', default='')
    who(sp)
    sp = sub.add_parser('answer-journal')
    sp.add_argument('action', choices=['retry', 'archive'])
    sp.add_argument('--reason', required=True)
    who(sp)
    sp = sub.add_parser('migrate-v2')
    sp.add_argument('--v2-home', required=True)
    sp.add_argument('--v2-plan')
    sp.add_argument('--apply', action='store_true')
    sp.add_argument('--confirm-v2-stopped', action='store_true')
    sp.add_argument('--confirm-scope-change', action='store_true', help='accetta differenze di perimetro compatibili con il lavoro v2')
    sp.add_argument('--offline', action='store_true', help='non verificare il remoto (solo prove)')
    who(sp)
    a = p.parse_args(argv)
    instance = Path(a.instance).resolve()

    try:
        if a.cmd in ('start', 'supervise'):
            if a.approve_plan:
                try:
                    a.who = load_config(instance).resolve_human(a.who, 'plan_approvers')
                except OSError as ex:
                    print(f'project.json non leggibile: {ex}', file=sys.stderr)
                    return 1
            return _engine_with_use(a, instance, p)
        if a.cmd == 'status':
            return cmd_status(instance)
        if a.cmd == 'progress':
            path = instance / 'PROGRESS.md'
            print(path.read_text(encoding='utf-8') if path.exists() else 'PROGRESS.md non ancora generato')
            return 0
        if a.cmd == 'questions':
            return cmd_questions(instance, a.all)
        if a.cmd == 'services':
            return cmd_services(instance)
        if a.cmd == 'logs':
            return cmd_logs(instance, a)
        if a.cmd == 'migrate-v2':
            if a.apply:
                a.who = load_config(instance).resolve_human(a.who, 'plan_approvers')
            from .migrate_v2 import migrate
            return migrate(instance, Path(a.v2_home), Path(a.v2_plan) if a.v2_plan else None, a.apply, a.confirm_v2_stopped, a.who, a.offline, a.confirm_scope_change)
        if a.cmd == 'plan' and a.plan_cmd != 'apply':
            return cmd_plan(instance, a)
        if a.cmd == 'processes' and a.action == 'list':
            for rec in read_json(instance / 'state' / 'service.json', {}).get('process_holds', []):
                print(f"{rec['marker']} · {rec.get('owner') or '?'} · {rec['reason']}")
            return 0
        group = 'operator_roles'
        if a.cmd in ('plan', 'scope') or (a.cmd == 'task' and a.action in ('suspend', 'reactivate', 'priority')):
            group = 'plan_approvers'
        elif a.cmd in ('answer', 'approve'):
            group = None  # The service checks the current question or approval.
        try:
            a.who = load_config(instance).resolve_human(a.who, group)
        except (ConfigError, OSError, UnicodeError, *STRUCTURE_ERRORS) as ex:
            # Also valid JSON of the wrong shape (V26, V4RC11-X02): never a traceback, never a lost stop.
            # As in 3.x: a running service keeps its last valid settings, so pause/resume/stop
            # never depend on a project.json being edited. The service checks the roles again.
            if (isinstance(ex, IdentityError) or a.cmd not in ('pause', 'resume', 'stop')
                    or not engine_active(instance)):
                if isinstance(ex, ConfigError):
                    raise
                raise ConfigError(f'project.json non leggibile: {ex}') from ex
            if a.who is None:
                from .ui.commands import active_identity
                a.who = active_identity(instance)
        if a.cmd in ('pause', 'resume'):
            return send(instance, a.cmd, a.who, {})
        if a.cmd == 'stop':
            return send(instance, 'stop', a.who, {'now': a.now})
        if a.cmd == 'answer':
            text = a.text if a.text is not None else (Path(a.file).read_text(encoding='utf-8') if a.file else None)
            if not text:
                p.error('serve --text o --file')
            return send(instance, 'answer', a.who, {'question': a.question, 'text': text, 'lift_quarantine': a.lift_quarantine})
        if a.cmd == 'approve':
            return send(instance, 'approve', a.who, {'id': a.approval, 'note': a.note, 'task': a.task, 'stage': a.stage})
        if a.cmd == 'plan':
            if a.plan_cmd == 'apply' and (not a.reason or not a.file):
                p.error('plan apply requires FILE and --reason')
            return cmd_plan(instance, a)
        if a.cmd == 'scope':
            return send(instance, 'scope-add', a.who, {'task': a.task, 'paths': a.paths, 'reason': a.reason})
        if a.cmd == 'task':
            if a.action == 'complete-manual':
                return send(instance, 'task-complete-manual', a.who, {'task': a.task, 'note': a.note})
            if not a.reason:
                p.error('serve --reason')
            if a.action == 'priority':
                return send(instance, 'priority-set', a.who, {'task': a.task, 'priority': a.value, 'reason': a.reason})
            return send(instance, f'task-{a.action}', a.who, {'task': a.task, 'reason': a.reason})
        if a.cmd == 'budget':
            v = a.value
            value = None if v.lower() in ('none', 'null', 'off') else float(v)
            return send(instance, 'budget-set', a.who, {'key': a.key, 'value': value})
        if a.cmd == 'service':
            return send(instance, f'service-{a.action}', a.who, {'service': a.service})
        if a.cmd == 'integration':
            return send(instance, 'integration-accept', a.who, {'repo': a.repo, 'branch': a.branch})
        if a.cmd == 'safe-mode-clear':
            return send(instance, 'safe-mode-clear', a.who, {})
        if a.cmd == 'processes':
            if a.marker and not a.reason.strip():
                p.error('--confirm-ended requires --reason')
            return send(instance, 'processes-reconcile', a.who, {'marker': a.marker, 'reason': a.reason})
        if a.cmd == 'answer-journal':
            return send(instance, 'answer-journal-reconcile', a.who, {'action': a.action, 'reason': a.reason})
    except ConfigError as ex:
        print(ex, file=sys.stderr)
        return 2
    return 0
