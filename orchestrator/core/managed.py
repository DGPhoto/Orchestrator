"""Engine side of the local parent/child lifecycle. Same-user trusted channel.

The parent owns manager/state.json. The engine never writes it. The existing
authenticated operator STOP remains authoritative, including during probation.
"""
import os
import time

from .. import __version__
from . import controlauth
from .util import read_json, write_json

READY_TIMEOUT = 180


def state(instance):
    # Windows readers can race with the parent's atomic replacement. Retry
    # only sharing/permission failures; never accept stale state or bypass STOP.
    for attempt in range(10):
        try:
            return read_json(instance / 'manager' / 'state.json', {})
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(.05)


def preflight(service, token):
    """Check under the engine lock before touching the instance.

    Managed upgrades support only the same persistent state schema and no
    pending journals. Existing CLI HMAC identity is required, never recreated.
    """
    service.manager_token = token
    m = state(service.instance)
    if m.get('nonce') != token or m.get('desired') != 'RUN' or m.get('phase') != 'PROBATION':
        return False
    if not controlauth.control_key(service.instance, create=False):
        raise ValueError('Existing instance control key missing')
    service.process_control(only_stop=True)
    if service.stopping:
        return False
    if (service.svc.get('stop_requested') or service.svc.get('stopped_by_operator')) and not m.get('resume_stop'):
        return False
    if service.svc.get('safe_mode') or service.svc.get('paused') or service.svc.get('answer_journal_error'):
        raise ValueError('Protected or paused instance')
    if service.store.get('plan/journal.json', None) or service.store.get('answer-journal.json', None):
        raise ValueError('Pending state journal; reconcile before update')
    service.verify_installed_plan()
    service.store.tasks()
    if service.store.corrupt:
        raise ValueError('Unreadable task state during probation')
    return True


def probation(service, token):
    """Real initialization has completed. No dispatch until parent commits.

    Initialization may repair backward-compatible local runtime records, but
    preflight excludes pending plan/answer journals and all dispatch. The
    managed release contract prohibits incompatible state migrations.
    """
    service.verify_installed_plan()
    service.store.tasks()
    if (service.store.corrupt or service.svc.get('safe_mode') or service._process_holds
            or service._unknown_processes or not service.log.audit_ok):
        raise ValueError('Instance not healthy after initialization')
    deadline = time.monotonic() + READY_TIMEOUT
    while time.monotonic() < deadline:
        m = state(service.instance)
        if m.get('nonce') != token or m.get('desired') != 'RUN' or m.get('phase') not in ('PROBATION', 'ACTIVE'):
            return False
        service.process_control(only_stop=True)
        if service.stopping:
            return False
        if m['phase'] == 'ACTIVE':
            return True
        service.heartbeat()
        write_json(service.instance / 'manager' / 'ready.json',
                   {'nonce': token, 'pid': os.getpid(), 'version': __version__,
                    'epoch': time.time(), 'plan': service.svc.get('plan'),
                    'state_schema': 1, 'ready': True})
        time.sleep(.5)
    return False


def check_drain(service):
    if not service.manager_token or service.stopping:
        return
    try:
        m = state(service.instance)
    except (OSError, ValueError):
        m = {}
    if (m.get('nonce') != service.manager_token or m.get('phase') != 'ACTIVE'
            or m.get('desired') != 'RUN'):
        service.stopping = True
        reason = 'UPDATE_DRAIN' if m.get('phase') == 'DRAIN' and m.get('candidate') and m.get('desired') == 'RUN' else 'MANUAL_DRAIN'
        service.svc['shutdown_reason'] = reason
        service.save_svc()
        service.log.info('ORCHESTRATOR', reason + ': no new dispatch; waiting for active steps',
                         event='managed_drain', reason=reason)
