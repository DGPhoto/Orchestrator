"""Migrazione non distruttiva dallo stato della v2 (rc3.x) a un'istanza v3.

Principi:
- la v2 non viene modificata: si leggono state-v2.json, tasks/*/state.json e i cloni;
- senza --apply è solo un'anteprima (dry run) della corrispondenza degli stati;
- con --apply servono --confirm-v2-stopped e un responsabile autorizzato ad approvare il piano;
- i cloni dei task in corso si ricreano nell'istanza v3 (clone locale del clone v2 + copia delle
  modifiche non committate, verificate con impronta SHA-256): il lavoro parziale non si perde;
- i task completati restano completati, con lo SHA integrato; il branch di integrazione parte
  dalla testa registrata dalla v2, verificata sul remoto.
Ritorno alla v2: finché la v3 non integra nuovi commit, basta non avviare la v3 e riavviare la v2.
"""
import hashlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .core.config import load_config
from .core.plan import tasks_by_id, validate_plan
from .core.gitops import Perimeter
from .core.services import WAITING_QUOTA
from .core.questions import Questions
from .core.state import (BLOCKED_HUMAN, BLOCKED_TECHNICAL, DONE, READY, STEP_DEVELOP, STEP_INTEGRATE, STEP_PUBLISH,
                         STEP_REVIEW, Store, new_task_state)
from .core.util import FakeClock, iso, read_json, stamp, write_json

PHASES = {'develop': STEP_DEVELOP, 'publish': STEP_PUBLISH, 'review': STEP_REVIEW, 'ready': STEP_INTEGRATE,
          'integrating': STEP_INTEGRATE}
HUMAN_ERRORS = ('Claude non può proseguire', 'Revisore ha chiesto arresto', 'Regate senza modifiche già tentato')


def _git(cwd, *args, check=True):
    r = subprocess.run(['git', '--no-optional-locks', '-c', 'core.hooksPath=' + str(Path(cwd).resolve() / '.nohooks-migration'), *args], cwd=str(cwd), capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def _status_paths(repo):
    # --no-optional-locks: nessuna scrittura nell'indice del clone v2 (review rc1, L1)
    out = subprocess.run(['git', '--no-optional-locks', 'status', '--porcelain=v1', '-z', '--untracked-files=all', '--no-renames'], cwd=str(repo),
                         capture_output=True, check=True).stdout.decode('utf-8', 'surrogateescape')
    paths = []
    for entry in out.split('\0'):
        if len(entry) > 3:
            paths.append(entry[3:])
    return sorted(set(paths))


def _fp(repo, paths):
    return {p: hashlib.sha256((repo / p).read_bytes()).hexdigest() if (repo / p).is_file() else None for p in paths}


def plan_report(v2_home, v2_plan, cfg, v3_plan):
    control = read_json(v2_home / 'state-v2.json')
    v3 = tasks_by_id(v3_plan)
    rows, problems = [], []
    for t in v2_plan['tasks']:
        sp = v2_home / 'tasks' / t['id'] / 'state.json'
        s = read_json(sp) if sp.exists() else None
        if t['id'] not in v3:
            problems.append(f"{t['id']} of version 2 is missing from the v3 plan")
            continue
        nt = v3[t['id']]
        if nt['integration_branch'] != v2_plan['integration_branch']:
            problems.append(f"{t['id']}: integration branch of v3 {nt['integration_branch']} differs from {v2_plan['integration_branch']}")
        if s and s.get('phase') not in ('done',) and sorted(nt['allowed_paths']) != sorted(t['paths']):
            problems.append(f"{t['id']}: allowed paths of v3 differ from v2 (check that this is intended)")
        if s is None:
            rows.append((t['id'], 'not started', 'PENDING/READY according to its dependencies'))
            continue
        ph = s.get('phase')
        if ph == 'done':
            target = f"DONE (merged {(s.get('candidate') or s.get('expected_head', ''))[:12]})"
        elif ph == 'blocked':
            kind = 'BLOCKED_HUMAN' if any(x in str(s.get('error', '')) for x in HUMAN_ERRORS) else 'BLOCKED_TECHNICAL'
            target = f"{kind} with a recorded question ({str(s.get('error', ''))[:80]})"
        elif ph == 'refreshing':
            target = 'BLOCKED_TECHNICAL (v2 refresh interrupted: check it by hand)'
        else:
            target = f'READY, step {PHASES.get(ph, "?")}' + (' (interrupted merge)' if ph == 'integrating' else '')
        rows.append((t['id'], ph, target))
    return control, rows, problems


def migrate(instance, v2_home, v2_plan_path, apply, confirmed, who, offline=False, confirm_scope_change=False):
    instance = Path(instance)
    v2_home = Path(v2_home)
    cfg = load_config(instance)
    v2_plan = read_json(v2_plan_path or v2_home / 'orchestrator' / 'plan.json')
    v3_plan = read_json(instance / 'plan.json')
    errors, warnings = validate_plan(v3_plan, cfg)
    if errors:
        print('The v3 plan is not valid:\n- ' + '\n- '.join(errors))
        return 2
    busy = []
    if (v2_home / 'RUNNING.lock').exists():
        busy.append('RUNNING.lock of version 2 is present')
    busy += [f'ACTIVE.lock in {d.name}' for d in (v2_home / 'tasks').glob('*') if (d / 'ACTIVE.lock').exists()]
    for name in ('plan-amend.json', 'plan-amend.pending', 'coordinator.session'):
        if (v2_home / name).exists():
            busy.append(f'{name} is present')
    control, rows, problems = plan_report(v2_home, v2_plan, cfg, v3_plan)
    print(f"Migration v2 -> v3 · v2 folder {v2_home} · integration {v2_plan['integration_branch']} @ {control['head']}")
    for tid, ph, target in rows:
        print(f'  {tid:<6} v2 {ph:<12} -> v3 {target}')
    for p in problems:
        print('  problem:', p)
    for b in busy:
        print('  version 2 is running or did not stop:', b)
    if not apply:
        print('Preview: nothing was written. To do it: --apply --confirm-v2-stopped --as <person>.')
        return 1 if (problems or busy) else 0
    if busy or [p for p in problems if 'is missing' in p or 'branch' in p]:
        print('Migration refused: solve the problems above.')
        return 2
    if problems and not confirm_scope_change:
        print('Migration refused: different allowed paths need --confirm-scope-change.')
        return 2
    if not confirmed or not who or not cfg.can_approve_plan(who):
        print('Migration refused: --confirm-v2-stopped is required, and --as with a person allowed to approve the plan.')
        return 2
    store = Store(instance)
    if store.get('plan/current.json', None) is not None or store.tasks():
        print('Migration refused: the v3 project already has a saved state.')
        return 2
    if (instance / 'RUNNING.lock').exists():
        print('Migration refused: the v3 instance is running.')
        return 2
    rid = v3_plan['tasks'][0]['repository']
    rcfg = cfg.repo(rid)
    ib = v2_plan['integration_branch']
    if not offline:
        remote = _git(instance, 'ls-remote', rcfg['url'], f'refs/heads/{ib}').split()
        if not remote or remote[0] != control['head']:
            print(f"Migration refused: {ib} in the online copy ({remote[0][:12] if remote else '-'}) differs from the v2 version {control['head'][:12]}.")
            return 2
    tag = stamp()
    backup = instance / 'migration' / tag
    (backup / 'v2' / 'tasks').mkdir(parents=True)
    shutil.copy2(v2_home / 'state-v2.json', backup / 'v2' / 'state-v2.json')
    shutil.copy2(v2_plan_path or v2_home / 'orchestrator' / 'plan.json', backup / 'v2' / 'plan.json')
    for d in sorted((v2_home / 'tasks').glob('*')):
        if (d / 'state.json').exists():
            (backup / 'v2' / 'tasks' / d.name).mkdir()
            shutil.copy2(d / 'state.json', backup / 'v2' / 'tasks' / d.name / 'state.json')
    labels = {v: k for k, v in cfg.data['review']['verdict_labels'].items()}
    nsteps = len(cfg.data['validation']['steps'])
    from .core.service import Service
    svc = Service(instance, echo=True)
    svc.acquire()
    manifest = {'utc': iso(), 'by': who, 'v2_home': str(v2_home), 'integration_head': control['head'], 'tasks': {}}
    try:
        store.save_integration(rid, ib, {'repo': rid, 'branch': ib, 'head': control['head'], 'since': iso(), 'migrated_from_v2': True})
        svc.install_plan(v3_plan, who, f'migration from v2 ({v2_home})')
        questions = Questions(instance, svc.clock, cfg.project_id)
        for t in v2_plan['tasks']:
            sp = v2_home / 'tasks' / t['id'] / 'state.json'
            if not sp.exists():
                continue
            s = read_json(sp)
            n = new_task_state(t['id'])
            val = s.get('validation') or []
            n.update(started=True, base=s.get('base'), expected_head=s.get('expected_head'), candidate=s.get('candidate'),
                     report=s.get('report', ''), validation=val, agent_status=s.get('task_status'),
                     verdict=labels.get(s.get('verdict'), s.get('verdict')), last_review=s.get('last_review'),
                     branch=f"feature/poc2-{t['id'].lower()}",  # nome dei branch dei task nella v2 (orchestrator.branch)
                     validation_ok=bool(val) and len(val) == nsteps and all(v.get('exit') == 0 for v in val),
                     migrated_from={'phase': s.get('phase'), 'error': s.get('error'), 'utc': iso()})
            n['branch'] = tasks_by_id(v3_plan)[t['id']].get('development_branch') or n['branch']
            n['counters']['stalls'] = s.get('claude_stalls', 0)
            n['counters']['regates'] = s.get('nochange_regates', 0)
            n['regate_sha'] = s.get('nochange_regate_sha')
            ph = s.get('phase')
            if ph == 'develop' and (s.get('quota_until') or 0) > time.time():
                sid = cfg.role_agent('author')
                until = max(s['quota_until'], svc.services.get(sid).get('until') or 0)
                svc.services.temporary(sid, WAITING_QUOTA, 'Waiting for the usage limit, taken from v2', until, [900], t['id'])
            if ph == 'done':
                n.update(status=DONE, step=None, integrated_sha=s.get('candidate') or s.get('expected_head'), done_at=iso())
            else:
                v2_repo = v2_home / 'tasks' / t['id'] / 'dev'
                dest = svc.pipeline.repo_dir(t['id'])
                if v2_repo.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    _git(dest.parent, 'clone', '-q', '--no-hardlinks', str(v2_repo), str(dest))
                    _git(dest, 'remote', 'set-url', 'origin', rcfg['url'])
                    if not offline:
                        _git(dest, 'fetch', 'origin', '--prune')
                    _git(dest, 'checkout', '-q', '-B', n['branch'], s['expected_head'])
                    if not offline and _git(dest, 'branch', '-r', '--list', f"origin/{n['branch']}"):
                        _git(dest, 'branch', '--set-upstream-to', f"origin/{n['branch']}")
                    changed = _status_paths(v2_repo)
                    mandate = tasks_by_id(v3_plan)[t['id']]
                    perim = Perimeter(rcfg, mandate['allowed_paths'])
                    committed = _git(dest, 'diff', '--name-only', n['base'], n['expected_head']).splitlines()
                    if any(not perim.allowed(p) or (v2_repo / p).is_symlink() for p in changed + committed):
                        raise RuntimeError(f"{t['id']}: the v2 work does not fit the allowed paths of v3")
                    for p in changed:
                        src, dst = v2_repo / p, dest / p
                        if src.is_file():
                            dst.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src, dst)
                        elif dst.exists():
                            dst.unlink()
                    if _git(dest, 'rev-parse', 'HEAD') != s['expected_head'] or _fp(dest, changed) != _fp(v2_repo, changed):
                        raise RuntimeError(f"{t['id']}: the copy of the partial work could not be verified")
                    n['migrated_partial'] = changed
                if ph in PHASES:
                    n.update(status=READY, step=PHASES[ph])
                    if ph in ('review', 'ready'):
                        # Revalidate under the v3 mandate; never import a promotable gate.
                        n.update(step=STEP_PUBLISH, verdict=None, last_review=None, validation_ok=False)
                    if ph == 'integrating':
                        n['integration_journal'] = {'branch': ib, 'base': s.get('base'), 'candidate': s.get('candidate'), 'started': iso()}
                else:
                    human = ph == 'blocked' and any(x in str(s.get('error', '')) for x in HUMAN_ERRORS)
                    reason = f"Taken from v2 in the state {ph}: {s.get('error', '')}"
                    q, _ = questions.ask(task=t['id'], recipient=cfg.route_question('technical'), problem=reason,
                                         recommendation='Check why v2 stopped, then answer to go on in v3.',
                                         phase=ph, branch=n['branch'], sha=n['expected_head'],
                                         kind='decision' if human else 'technical_block')
                    resume = s.get('blocked_from') if s.get('blocked_from') in ('develop', 'review') else STEP_DEVELOP
                    n.update(status=BLOCKED_HUMAN if human else BLOCKED_TECHNICAL, step=resume,
                             blocked={'kind': 'human' if human else 'technical', 'reason': reason[:2000], 'question': q['id'],
                                      'since': iso(), 'resume_step': resume})
            store.save_task(n)
            manifest['tasks'][t['id']] = {'v2_phase': ph, 'v3_status': n['status'], 'step': n['step'], 'head': n['expected_head'],
                                          'partial': n.get('migrated_partial', [])}
            svc.log.info('MIGRATION', f"{t['id']}: v2 {ph} -> v3 {n['status']} ({n['step']})", task=t['id'], event='migrated')
        write_json(backup / 'MANIFEST.json', manifest)
        svc.log.info('MIGRATION', f'Migration from v2 completed by {who}; backup and manifest in {backup}', event='migration_done')
    except Exception as ex:
        # Nessuno stato v3 a metà: quanto creato si sposta nel backup e la v2 resta la via operativa.
        failed = backup / 'failed-v3-state'
        failed.mkdir(parents=True, exist_ok=True)
        for name in ('state', 'worktrees', 'questions', 'QUESTIONS.md'):
            if (instance / name).exists():
                shutil.move(str(instance / name), str(failed / name))
        print(f'Migration FAILED ({ex}). The partial v3 state was moved to {failed}; version 2 was not changed.')
        return 2
    finally:
        svc.release()
    print(f'Migration completed. List of the saved files: {backup / "MANIFEST.json"}')
    return 0
