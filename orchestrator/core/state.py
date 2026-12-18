"""Persistenza dello stato dell'istanza: file JSON atomici, uno per task, separati dal piano.

Struttura (relativa alla directory dell'istanza):
  state/service.json        stato generale, contatori, budget, revisione del piano installata
  state/heartbeat.json      ultimo battito del servizio
  state/services.json       disponibilità degli agenti e dei servizi
  state/tasks/<ID>.json     stato dinamico del task
  state/integration/*.json  testa registrata dei branch di integrazione
  state/approvals.json      approvazioni umane registrate
  state/plan/current.json   revisione del piano in vigore; revisions/<n>.json; journal.json
"""
import threading
from pathlib import Path

from .util import read_json, safe_name, write_json

# Stati dei task (§10 del mandato)
PENDING, READY, DEVELOPING, VALIDATING, REVIEWING, FIXING, INTEGRATING = (
    'PENDING', 'READY', 'DEVELOPING', 'VALIDATING', 'REVIEWING', 'FIXING', 'INTEGRATING')
BLOCKED_HUMAN, BLOCKED_DEPENDENCY, BLOCKED_TECHNICAL = 'BLOCKED_HUMAN', 'BLOCKED_DEPENDENCY', 'BLOCKED_TECHNICAL'
WAITING_SERVICE, WAITING_BUDGET, SUSPENDED, DONE = 'WAITING_SERVICE', 'WAITING_BUDGET', 'SUSPENDED', 'DONE'
TASK_STATES = (PENDING, READY, DEVELOPING, VALIDATING, REVIEWING, FIXING, INTEGRATING, BLOCKED_HUMAN,
               BLOCKED_DEPENDENCY, BLOCKED_TECHNICAL, WAITING_SERVICE, WAITING_BUDGET, SUSPENDED, DONE)
BLOCKED = (BLOCKED_HUMAN, BLOCKED_TECHNICAL, SUSPENDED)

# Passi della pipeline (stato interno, separato dallo stato del task)
STEP_DEVELOP, STEP_PUBLISH, STEP_REVIEW, STEP_INTEGRATE = 'develop', 'publish', 'review', 'integrate'
RUNNING_STATUS = {STEP_DEVELOP: DEVELOPING, STEP_PUBLISH: VALIDATING, STEP_REVIEW: REVIEWING, STEP_INTEGRATE: INTEGRATING}

# Stati generali dell'orchestratore (§13.1)
SVC_RUNNING, SVC_IDLE, SVC_WAITING_QUOTA, SVC_WAITING_HUMAN, SVC_WAITING_TASKS = (
    'RUNNING', 'IDLE', 'WAITING_QUOTA', 'WAITING_HUMAN', 'WAITING_TASKS')
SVC_WAITING_BUDGET, SVC_DEGRADED, SVC_SAFE_MODE, SVC_PAUSED, SVC_STOPPED = (
    'WAITING_BUDGET', 'DEGRADED', 'SAFE_MODE', 'PAUSED', 'STOPPED')


def new_task_state(tid):
    return {'id': tid, 'status': READY, 'step': STEP_DEVELOP, 'started': False, 'base': None,
            'expected_head': None, 'candidate': None, 'agent_status': None, 'verdict': None,
            'last_review': None, 'report': '', 'validation': [], 'validation_ok': False,
            'counters': {'stalls': 0, 'no_change': 0, 'validation_failures': 0, 'fix_rounds': 0,
                         'regates': 0, 'interrupted': 0, 'protocol_errors': 0},
            'blocked': None, 'discarded': [], 'decisions': [], 'integrated_sha': None, 'job': None,
            'history': []}


class Store:
    def __init__(self, instance_dir):
        self.root = Path(instance_dir)
        self.state_dir = self.root / 'state'
        self.tasks_dir = self.state_dir / 'tasks'
        self.lock = threading.RLock()
        self.corrupt = set()
        for d in (self.state_dir, self.tasks_dir, self.state_dir / 'integration', self.state_dir / 'plan' / 'revisions'):
            d.mkdir(parents=True, exist_ok=True)

    # --- task
    def task_path(self, tid):
        return self.tasks_dir / f'{safe_name(tid)}.json'

    def task(self, tid):
        try:
            return read_json(self.task_path(tid))
        except FileNotFoundError:
            return None
        except (ValueError, OSError):
            self.corrupt.add(self.task_path(tid).name)
            raise

    def tasks(self):
        """Un file illeggibile non vale come «task non avviato»: lo si segnala (modalità protetta)."""
        out = {}
        for p in sorted(self.tasks_dir.glob('*.json')):
            try:
                d = read_json(p)
                out[d['id']] = d
                self.corrupt.discard(p.name)
            except (ValueError, KeyError, OSError):
                self.corrupt.add(p.name)
        return out

    def save_task(self, t):
        with self.lock:
            write_json(self.task_path(t['id']), t)

    # --- generici
    def get(self, name, default):
        try:
            return read_json(self.state_dir / name)
        except FileNotFoundError:
            return default

    def put(self, name, data):
        with self.lock:
            write_json(self.state_dir / name, data)

    def service(self):
        return self.get('service.json', {'status': SVC_IDLE, 'counters': {}, 'budget_overrides': {},
                                          'paused': False, 'safe_mode': None, 'plan': None,
                                          'quarantined_repos': {}})

    def save_service(self, s):
        with self.lock:
            write_json(self.state_dir / 'service.json', s, skip_unchanged=True)

    def integration_key(self, rid, branch):
        return f'integration/{safe_name(rid)}__{safe_name(branch)}.json'

    def integration(self, rid, branch):
        return self.get(self.integration_key(rid, branch), None)

    def save_integration(self, rid, branch, data):
        self.put(self.integration_key(rid, branch), data)
