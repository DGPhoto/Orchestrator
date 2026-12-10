"""Local automatic-restart policy. Never authorizes operator commands."""
from .util import read_json


def recovery_denial(instance):
    svc = read_json(instance / 'state' / 'service.json', {})
    if not svc.get('plan') or not (instance / 'state' / 'plan' / 'current.json').is_file():
        return 'no previously installed plan'
    if svc.get('stop_requested') or svc.get('stopped_by_operator'):
        return 'operator STOP'
    if svc.get('paused') or svc.get('safe_mode'):
        return 'paused or protected service'
    if (instance / 'state' / 'supervisor-hold.json').exists():
        return 'supervisor restart budget/configuration hold'
    if any((instance / 'control' / 'inbox').glob('*.json')):
        return 'pending operator request; inspect before restart'
    return None
