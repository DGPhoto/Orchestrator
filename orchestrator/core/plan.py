"""Piano delle attività: validazione strutturale, dipendenze, cicli, conflitti, confronto fra revisioni.

Dalla v2: perimetri come pattern fnmatch, percorsi relativi senza `..` né backslash,
manifest condivisi assegnati a un solo task fra quelli eseguibili insieme (qui generalizzato
in `shared_resources` e sovrapposizione dei perimetri).
"""
import copy
import fnmatch
import json
import re

from . import modes
from .roles import AUTHOR, EARLIER_AUTHOR, canonical_role
from .util import OrchestratorError, canonical_json, sha256_bytes


class PlanError(OrchestratorError):
    pass


TASK_STATUS = ('approved', 'proposed', 'manual', 'suspended')
_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$')
# Campi che definiscono il lavoro: non cambiano per un task completato (§15.1 del mandato).
WORK_FIELDS = ('title', 'description', 'description_file', 'objective', 'repository', 'integration_branch',
               'allowed_paths', 'acceptance_criteria', 'validation', 'depends_on', 'approval_required')
REQUIRED = ('id', 'title', 'description', 'objective', 'stream', 'priority', 'repository',
            'integration_branch', 'allowed_paths', 'acceptance_criteria')

# V06: livello di autonomia (`autonomy` in project.json). Assente = comportamento 3.x (nessuna
# approvazione aggiunta). Il livello dà le approvazioni ai task SENZA `approval_required` esplicito
# (un `approval_required` esplicito, anche vuoto, prevale); il livello in vigore quando il task parte
# resta fissato nel suo stato (`autonomy`), così un cambio successivo vale per i task non ancora avviati.
AUTONOMY_LEVELS = ('autonomous', 'balanced', 'supervised')
DEFAULT_AUTONOMY = 'balanced'
AUTONOMY_STAGES = {'autonomous': (), 'balanced': ('integrate',), 'supervised': ('start', 'integrate')}
AUTONOMY_IDS = {'start': 'START', 'integrate': 'INTEGRATE'}


def autonomy_role(data):
    """Ruolo richiesto per le approvazioni del livello: il primo ruolo operatore (predefinito `operator`)."""
    roles = ((data or {}).get('governance') or {}).get('operator_roles') if isinstance(data, dict) else None
    if isinstance(roles, list) and roles and isinstance(roles[0], str) and roles[0]:
        return roles[0]
    return 'operator'


def level_approvals(level, role='operator'):
    """Approvazioni richieste dal livello di autonomia (lista vuota per livello assente o sconosciuto)."""
    return [{'id': AUTONOMY_IDS[stage], 'role': role, 'stage': stage}
            for stage in AUTONOMY_STAGES.get(level, ()) if isinstance(level, str)]


def task_approvals(task, level=None, role='operator', state=None):
    """Approvazioni effettive di un task: quelle esplicite del piano, altrimenti quelle del livello.

    `state` è lo stato persistito del task: se il task è partito vale il livello fissato all'avvio
    (`state['autonomy']`); un task partito prima della V06 (nessun livello fissato) non ne riceve.
    """
    if 'approval_required' in task:
        return [ap for ap in task.get('approval_required') or [] if isinstance(ap, dict)]
    started = isinstance(state, dict) and bool(state.get('started'))
    if isinstance(state, dict):
        if 'autonomy' in state:
            level = state['autonomy']
        elif started:
            level = None
    approvals = level_approvals(level, role)
    if started:
        # The level's START is "before starting": once the task has started it is never asked again,
        # even if a new plan revision changes the approval keys (they include the revision).
        approvals = [ap for ap in approvals if ap['stage'] != 'start']
    return approvals


def plan_text(plan):
    return json.dumps(plan, indent=2, ensure_ascii=False) + '\n'


def same_role_names(task):
    """The task with one name for the role of the author in ``required_roles``: the earlier one, so that the
    fingerprints already saved stay valid and the new name alone is not a change of the task (V50)."""
    roles = task.get('required_roles') if isinstance(task, dict) else None
    if not isinstance(roles, list) or AUTHOR not in roles:
        return task
    return {**task, 'required_roles': [EARLIER_AUTHOR if r == AUTHOR else r for r in roles]}


def plan_hash(plan):
    if isinstance(plan, dict) and isinstance(plan.get('tasks'), list):
        plan = {**plan, 'tasks': [same_role_names(t) for t in plan['tasks']]}
    return sha256_bytes(canonical_json(plan).encode('utf-8'))


def tasks_by_id(plan):
    return {t['id']: t for t in plan.get('tasks', [])}


def priority_rank(plan, task):
    prios = plan.get('priorities') or []
    try:
        return prios.index(task.get('priority'))
    except ValueError:
        return len(prios)


def ancestors(plan):
    """Mappa id -> insieme dei predecessori transitivi (presuppone assenza di cicli)."""
    ts = tasks_by_id(plan)
    memo = {}

    def go(tid, stack=()):
        if tid in memo:
            return memo[tid]
        out = set()
        for d in ts[tid].get('depends_on', []):
            if d in ts and d not in stack:
                out.add(d)
                out |= go(d, stack + (tid,))
        memo[tid] = out
        return out
    for tid in ts:
        go(tid)
    return memo


def _literal_prefix(pattern):
    out = []
    for ch in pattern:
        if ch in '*?[':
            break
        out.append(ch)
    return ''.join(out)


def patterns_overlap(a, b):
    """Stima prudente: due pattern possono indicare lo stesso file?

    Vero se un pattern corrisponde all'altro letteralmente o se i prefissi letterali sono uno
    prefisso dell'altro. Può segnalare falsi conflitti, mai ignorarne di veri fra pattern fnmatch.
    """
    if fnmatch.fnmatchcase(a, b) or fnmatch.fnmatchcase(b, a):
        return True
    pa, pb = _literal_prefix(a), _literal_prefix(b)
    has_a, has_b = pa != a, pb != b
    if not has_a and not has_b:
        return a == b
    if has_a and has_b:
        return pa.startswith(pb) or pb.startswith(pa)
    if has_a:  # b letterale
        return b.startswith(pa) and fnmatch.fnmatchcase(b, a)
    return a.startswith(pb) and fnmatch.fnmatchcase(a, b)


def task_conflicts(t, u):
    """Motivi per cui t e u non possono essere attivi insieme sullo stesso repository."""
    reasons = []
    if t.get('repository') != u.get('repository'):
        return reasons
    shared = set(t.get('shared_resources', [])) & set(u.get('shared_resources', []))
    if shared:
        reasons.append('shared resources: ' + ', '.join(sorted(shared)))
    hits = [(a, b) for a in t.get('allowed_paths', []) for b in u.get('allowed_paths', []) if patterns_overlap(a, b)]
    if hits:
        reasons.append('the same files are allowed to both: ' + ', '.join(f'{a}~{b}' for a, b in hits[:5]))
    return reasons


def _some(items, limit=3):
    items = list(dict.fromkeys(items))
    text = ', '.join(items[:limit])
    return text + (f' and {len(items) - limit} more' if len(items) > limit else '')


def _narrower(a, b):
    """Of two overlapping patterns, the one that says more precisely where they meet."""
    pa, pb = _literal_prefix(a), _literal_prefix(b)
    if (pa == a) != (pb == b):
        return a if pa == a else b
    return a if len(pa) >= len(pb) else b


def conflict_text(t, u):
    """Why t and u cannot be active together, in plain English for the user ('' if they can)."""
    if t.get('repository') != u.get('repository'):
        return ''
    parts = []
    files = [_narrower(a, b) for a in t.get('allowed_paths', []) for b in u.get('allowed_paths', [])
             if patterns_overlap(a, b)]
    if files:
        parts.append('both change ' + _some(files))
    shared = set(t.get('shared_resources', [])) & set(u.get('shared_resources', []))
    if shared:
        parts.append('both use ' + _some(sorted(shared)))
    return ' and '.join(parts)


def concurrent_conflicts(plan):
    """Pairs of approved tasks that no dependency orders and that cannot be active together.

    {frozenset of the two IDs: (first ID, second ID, reasons)}, in plan order. The plan has no cycles."""
    anc = ancestors(plan)
    active = [t for t in plan.get('tasks', []) if t.get('status', 'approved') == 'approved']
    out = {}
    for i, t in enumerate(active):
        for u in active[:i]:
            if u['id'] in anc[t['id']] or t['id'] in anc[u['id']]:
                continue
            reasons = task_conflicts(t, u)
            if reasons:
                out[frozenset((u['id'], t['id']))] = (u['id'], t['id'], reasons)
    return out


def validate_plan(plan, config=None, workers=1, previous=None):
    """Restituisce (errori, avvisi). Nessuna eccezione: chi chiama decide.

    `previous` è la revisione installata: gli avvisi sulle coppie in conflitto compaiono solo per
    quelle che non lo erano già (senza `previous`, tutte)."""
    errors, warnings = [], []
    if not isinstance(plan, dict):
        return ['the plan must be a JSON object'], []
    if plan.get('schema_version') != 1:
        errors.append('schema_version must be 1')
    if plan.get('mode') is not None:    # V51: the mode of the plan goes before the one of project.json
        try:
            modes.selection(plan['mode']) if config is None else config.mode_for(plan)
        except OrchestratorError as ex:
            errors.append(f'mode: {ex}')
    tasks = plan.get('tasks')
    if not isinstance(tasks, list) or not tasks:
        return errors + ['tasks: a list with at least one task'], warnings
    ids = [t.get('id') for t in tasks]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        errors.append('duplicate ids: ' + ', '.join(map(str, dup)))
    if len({str(i).casefold() for i in ids}) != len(ids):
        errors.append('ids that differ only in capital letters')
    idset = set(ids)
    prios = plan.get('priorities') or []
    branches = set()
    for t in tasks:
        tid = t.get('id')
        for f in REQUIRED:
            if f not in t or t[f] in (None, ''):
                errors.append(f'{tid}: required field {f}')
        if tid is not None and not _ID.match(str(tid)):
            errors.append(f'ID not valid: {tid}')
        if t.get('status', 'approved') not in TASK_STATUS:
            errors.append(f"{tid}: status must be one of {', '.join(TASK_STATUS)}")
        if prios and t.get('priority') not in prios:
            errors.append(f"{tid}: priority {t.get('priority')} is not listed in priorities")
        for d in t.get('depends_on', []):
            if d not in idset:
                errors.append(f'{tid}: depends on {d}, which does not exist')
            if d == tid:
                errors.append(f'{tid}: depends on itself')
        indep = set(t.get('independent_of', []))
        if indep & set(t.get('depends_on', [])):
            errors.append(f'{tid}: independent_of cannot contradict depends_on')
        paths = t.get('allowed_paths')
        if not isinstance(paths, list) or (not paths and t.get('status', 'approved') == 'approved'):
            errors.append(f'{tid}: allowed_paths must be a list with at least one path')
            paths = []
        for p in paths:
            if not isinstance(p, str) or not p or p.startswith(('/', '.')) or '..' in p.split('/') or '\\' in p or ':' in p:
                errors.append(f'{tid}: path not valid {p!r}')
        if not isinstance(t.get('acceptance_criteria', []), list):
            errors.append(f'{tid}: acceptance_criteria must be a list')
        for ap in t.get('approval_required', []):
            if not isinstance(ap, dict) or not ap.get('id') or ap.get('stage', 'start') not in ('start', 'integrate') or not ap.get('role'):
                errors.append(f'{tid}: approval_required needs id, role and stage start|integrate')
        if config is not None and t.get('repository'):
            try:
                repo = config.repo(t['repository'])
                if t.get('integration_branch') not in repo.get('integration_branches', {}):
                    errors.append(f"{tid}: integration branch not allowed {t.get('integration_branch')}")
                dev = t.get('development_branch') or (repo.get('development_branch_prefix', 'orchestrator/') + str(tid).lower())
                key = (t['repository'], dev.casefold())
                if key in branches:
                    errors.append(f'{tid}: development_branch given twice {dev}')
                branches.add(key)
                report_branches = {b.get('reports_branch') for b in repo.get('integration_branches', {}).values()}
                if dev and (dev in repo.get('protected_branches', []) or dev in repo.get('integration_branches', {}) or dev in report_branches):
                    errors.append(f'{tid}: development branch {dev} not allowed')
            except OrchestratorError as ex:
                errors.append(f'{tid}: {ex}')
            if t.get('status', 'approved') == 'approved':
                names = t.get('validation')
                known = {s['name'] for s in config.data['validation']['steps']}
                if not known or (names not in (None, 'default') and (not isinstance(names, list) or not names or any(not isinstance(n, str) or n not in known for n in names) or len(set(names)) != len(names))):
                    errors.append(f'{tid}: the selection of checks is empty or not valid')
            for svc in t.get('required_roles', []):
                if canonical_role(svc) not in config.data.get('roles', {}):
                    errors.append(f'{tid}: role not configured {svc}')
    # cicli
    graph = {t.get('id'): [d for d in t.get('depends_on', []) if d in idset] for t in tasks}
    color = {}

    def dfs(n, path):
        color[n] = 1
        for m in graph.get(n, []):
            if color.get(m) == 1:
                errors.append('circular dependencies: ' + ' -> '.join(path + [n, m]))
            elif color.get(m) is None:
                dfs(m, path + [n])
        color[n] = 2
    for n in graph:
        if color.get(n) is None:
            dfs(n, [])
    if errors:
        return errors, warnings
    # conflitti fra task che possono essere attivi insieme
    # Lo scheduler non li avvia mai insieme (controllo dinamico): con un solo worker è un avviso.
    known = concurrent_conflicts(previous) if previous else {}
    for pair, (first, second, reasons) in concurrent_conflicts(plan).items():
        if pair not in known:
            warnings.append(f"{first} and {second} can be active at the same time: {'; '.join(reasons)}")
    return errors, warnings


def _comparable(plan):
    return {tid: same_role_names(t) for tid, t in tasks_by_id(plan).items()}


def compare_revisions(old, new, done_ids):
    """Errori se la nuova revisione altera il significato di task completati o li rimuove."""
    errors = []
    old_t, new_t = _comparable(old), _comparable(new)
    for tid in done_ids:
        if tid not in old_t:
            continue
        if tid not in new_t:
            errors.append(f'{tid} is completed: it cannot be removed from the plan')
            continue
        for f in sorted((set(old_t[tid]) | set(new_t[tid])) - {'priority', 'status', 'stream'}):
            if canonical_json(old_t[tid].get(f)) != canonical_json(new_t[tid].get(f)):
                errors.append(f'{tid} is completed: the field {f} cannot change (add a new task)')
    return errors


def delta(old, new):
    old_t, new_t = _comparable(old or {'tasks': []}), _comparable(new)
    added = sorted(set(new_t) - set(old_t))
    removed = sorted(set(old_t) - set(new_t))
    changed = {}
    for tid in sorted(set(old_t) & set(new_t)):
        fields = sorted(k for k in set(old_t[tid]) | set(new_t[tid])
                        if canonical_json(old_t[tid].get(k)) != canonical_json(new_t[tid].get(k)))
        if fields:
            changed[tid] = fields
    top = sorted(k for k in set(old or {}) | set(new) if k != 'tasks'
                 and canonical_json((old or {}).get(k)) != canonical_json(new.get(k)))
    return {'added': added, 'removed': removed, 'changed': changed, 'top_level': top}


def with_scope_added(plan, task_id, paths):
    new = copy.deepcopy(plan)
    t = tasks_by_id(new).get(task_id)
    if t is None:
        raise PlanError(f'The task does not exist: {task_id}')
    for p in paths:
        if p in t['allowed_paths']:
            raise PlanError(f'Path already in the list: {p}')
    t['allowed_paths'] = t['allowed_paths'] + list(paths)
    return new
