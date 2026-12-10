"""Engine side of the local parent/child lifecycle. Same-user trusted channel.

The parent owns manager/state.json. The engine never writes it. The existing
authenticated operator STOP remains authoritative, including during probation.
"""
import os
import time

from .. import __version__
from .util import read_json, write_json

READY_TIMEOUT = 180


def state(instance):
    return read_json(instance / 'manager' / 'state.json', {})


def probation(service, token):
    """Check the installed instance under its OS lock before dispatch.

    No agent, Git operation, plan replay, or task recovery is performed here.
    Only an authenticated STOP may be processed before activation.
    """
    service.manager_token = token
    service.verify_installed_plan()
    service.store.tasks()
    if service.store.corrupt:
        raise ValueError('Unreadable task state during probation')
    if service.svc.get('safe_mode') or service.svc.get('paused') or service.svc.get('answer_journal_error'):
        raise ValueError('Protected or paused instance')
    if service.store.get('plan/journal.json', None) or service.store.get('answer-journal.json', None):
        raise ValueError('Pending state journal; reconcile before update')
    deadline = time.monotonic() + READY_TIMEOUT
    while time.monotonic() < deadline:
        m = state(service.instance)
        if m.get('nonce') != token or m.get('desired') != 'RUN' or m.get('phase') not in ('PROBATION', 'ACTIVE'):
            return False
        service.process_control(only_stop=True)
        if service.stopping:
            return False
        if (service.svc.get('stop_requested') or service.svc.get('stopped_by_operator')) and not m.get('resume_stop'):
            return False
        if m['phase'] == 'ACTIVE':
            return True
        write_json(service.instance / 'manager' / 'ready.json',
                   {'nonce': token, 'pid': os.getpid(), 'version': __version__,
                    'epoch': time.time(), 'plan': service.svc.get('plan'), 'ready': True})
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
