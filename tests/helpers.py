"""Ambiente di prova: repository Git locali reali, agenti simulati, orologio simulato."""
import json
import os
import site
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_PYTHON_ROOTS = tuple(Path(p) for p in (sys.base_prefix, sys.prefix, site.getusersitepackages()) if p)
REAL_HOME = Path.home()
_TEST_HOME = tempfile.TemporaryDirectory()
os.environ.update(HOME=_TEST_HOME.name, USERPROFILE=_TEST_HOME.name)
_PROVIDER_DIRS = tuple(home / name for home in (REAL_HOME, Path.home())
                       for name in ('.codex', '.claude'))


def provider_guard(event, args):
    if event == 'subprocess.Popen':
        executable, argv = args[:2]
        if isinstance(argv, str):
            # Windows passes a command line to the audit hook.
            first = argv.split('"', 2)[1] if argv.startswith('"') else argv.split(' ', 1)[0]
        else:
            first = argv[0] if argv else None
        for value in (executable, first):
            if value and PureWindowsPath(os.fsdecode(value)).stem.lower() in ('claude', 'codex'):
                raise AssertionError(f'CLI provider reale: {value}')
    elif event in ('open', 'os.scandir', 'os.listdir') and args and isinstance(args[0], (str, bytes)):
        path = Path(os.path.abspath(os.fsdecode(args[0])))
        personal = path.is_relative_to(REAL_HOME) and not any(
            path.is_relative_to(root) for root in (ROOT, Path(tempfile.gettempdir()), *_PYTHON_ROOTS))
        if personal or any(path.is_relative_to(root) for root in _PROVIDER_DIRS):
            raise AssertionError(f'Home provider: {path}')


sys.addaudithook(provider_guard)


from orchestrator.core.procs import CommandNotFound, resolve_command  # noqa: E402


def probe_bash():
    try:
        command = resolve_command(['bash', '-c', 'n=$(echo 3); read -r v < probe.txt; echo "[$n][$v]"'])
    except CommandNotFound:
        probe_bash.reason = 'Bash assente nel PATH'
        return False
    command[0] = os.path.abspath(command[0])
    probe_bash.reason = f'Sonda fallita con {command[0]} (espansione $(...) e file relativo alla cwd)'
    with tempfile.TemporaryDirectory() as cwd:
        Path(cwd, 'probe.txt').write_text('ok')
        try:
            result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=5)
            return result.returncode == 0 and result.stdout.strip() == b'[3][ok]'
        except (OSError, subprocess.TimeoutExpired):
            return False


from orchestrator.adapters import base  # noqa: E402
from orchestrator.core.service import Service  # noqa: E402
from orchestrator.core.util import FakeClock, read_json, write_json  # noqa: E402

# Legacy parser tests construct adapters directly with only a command.
# Keep the real reader for quota fixtures and mocked default-command tests.
def _fixture_limits(adapter, cfg, env_cfg, agent_id, now):
    if cfg.get('command') and not cfg.get('quota'):
        return {}
    return _read_limits(adapter, cfg, env_cfg, agent_id, now)


_read_limits = base.read_limits
base.read_limits = _fixture_limits

FAKE = str(Path(__file__).resolve().parent / 'fake_agent.py')


def git(cwd, *args):
    return subprocess.check_output(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', *args],
                                   cwd=cwd, stderr=subprocess.STDOUT).decode().strip()


def agent(mode_cmds=True, caps=('code', 'review'), name='Agent'):
    py = sys.executable
    return {'adapter': 'command', 'command': [py, FAKE, 'code'],
            'commands': {'code': [py, FAKE, 'code'], 'review': [py, FAKE, 'review'],
                         'recover_code': [py, FAKE, 'recover_code'], 'recover_review': [py, FAKE, 'recover_review']},
            'timeout_seconds': 60, 'capabilities': list(caps), 'max_sessions': 1,
            'git_identity': {'name': name, 'email': f'{name.lower()}@example.invalid'},
            'error_patterns': {'quota': ['usage limit'], 'credit': ['credit balance'], 'auth': ['not logged in'],
                               'rate_limit': ['HTTP 429']},
            'quota': {'sessions_dir': '', 'usage_command': [py, '-c', 'print("{}")'],
                      'backoff_seconds': [600, 1200], 'alarm_after_hours': 6}}


class Env(unittest.TestCase):
    """Base dei test: remoto bare, istanza con project.json e plan.json generici."""
    branches = ('dev',)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.remote = self.root / 'remote.git'
        git(self.root, 'init', '--bare', '-q', '-b', 'main', str(self.remote))
        seed = self.root / 'seed'
        seed.mkdir()
        git(seed, 'init', '-q', '-b', 'main')
        (seed / 'base.txt').write_text('base\n')
        (seed / 'src').mkdir()
        (seed / 'src' / 'keep.txt').write_text('keep\n')
        git(seed, 'add', '.')
        git(seed, 'commit', '-qm', 'base')
        git(seed, 'remote', 'add', 'origin', str(self.remote))
        git(seed, 'push', '-q', 'origin', 'main')
        self.base = git(seed, 'rev-parse', 'HEAD')
        self.seed = seed
        self.instance = self.root / 'instance'
        self.instance.mkdir()
        self.scenario = self.root / 'scenario.json'
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A'}, 'status': 'DONE'}], 'review': [{'verdict': 'APPROVED'}]})
        os.environ['FAKE_SCENARIO'] = str(self.scenario)
        self.addCleanup(lambda: os.environ.pop('FAKE_SCENARIO', None))
        self.clock = FakeClock()
        os.environ['ORCH_KEY_DIR'] = str(self.root / 'keys')
        write_json(self.instance / 'project.json', self.project())
        write_json(self.instance / 'plan.json', self.plan())

    def set_scenario(self, data):
        self.scenario.write_text(json.dumps(data), encoding='utf-8')
        Path(str(self.scenario) + '.state').unlink(missing_ok=True)

    def prompts(self, mode):
        p = Path(str(self.scenario) + f'.{mode}.prompts')
        return [x for x in p.read_text(encoding='utf-8').split('\n=====\n') if x.strip()] if p.exists() else []

    def project(self, **over):
        d = {'schema_version': 1, 'project': {'id': 'demo', 'name': 'Demo generica'},
             'repositories': {'app': {'url': str(self.remote), 'base_branch': 'main', 'push': True,
                                      'protected_branches': ['main', 'production'],
                                      'integration_branches': {b: {'start': self.base, 'reports_branch': f'review/{b}'} for b in self.branches},
                                      'forbidden': {'parts': ['.git', '.github'], 'part_prefixes': ['.env'], 'suffixes': ['.key'], 'prefixes': ['docs/reviews/']}}},
             'agents': {'alpha': agent(name='Alpha'), 'beta': agent(name='Beta')},
             'roles': {'coder': 'alpha', 'reviewer': 'beta'},
             'workers': {'development': 1, 'validation': 1, 'max_unreviewed_candidates': 2},
             'validation': {'steps': [{'name': 'check', 'command': [sys.executable, '-c', 'import pathlib,sys; sys.exit(0 if pathlib.Path("base.txt").exists() else 1)']}]},
             'governance': {'humans': {'op': {'roles': ['operator', 'technical_lead']}, 'po': {'roles': ['product_owner']},
                                       'guest': {'roles': []}},
                            'question_routing': {'technical': 'technical_lead', 'functional': 'product_owner', 'default': 'technical_lead'},
                            'plan_approvers': ['technical_lead'], 'operator_roles': ['operator']},
             'network': {'retry_delays_seconds': [], 'outage_backoff_seconds': [60]},
             'monitoring': {'loop_seconds': 0, 'report_every_seconds': 0},
             'notifications': {'events': ['question', 'service_requires_human', 'safe_mode', 'plan_complete', 'budget']}}
        d.update(over)
        return d

    def task(self, tid, paths, deps=(), prio='P1', branch='dev', stream='a', **kw):
        t = {'id': tid, 'title': f'Task {tid}', 'description': f'Mandato {tid}', 'objective': 'ok', 'stream': stream,
             'priority': prio, 'depends_on': list(deps), 'repository': 'app', 'integration_branch': branch,
             'development_branch': f'work/{tid.lower()}', 'allowed_paths': list(paths), 'acceptance_criteria': ['test verdi']}
        t.update(kw)
        return t

    def plan(self):
        return {'schema_version': 1, 'priorities': ['P0', 'P1', 'P2', 'P3'],
                'tasks': [self.task('T1', ['src/*'])]}

    def service(self, approve=True, **kw):
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc.start('op' if approve else None)
        self.addCleanup(svc.release)
        return svc

    def run_ticks(self, svc, n=12, advance=0):
        for _ in range(n):
            svc.tick()
            if advance:
                self.clock.advance(advance)

    def tstate(self, svc, tid):
        return svc.store.task(tid)

    def remote_sha(self, branch):
        return git(self.root, '--git-dir', str(self.remote), 'rev-parse', branch)

    def control(self, svc, cmd, who='op', **args):
        inbox = self.instance / 'control' / 'inbox'
        inbox.mkdir(parents=True, exist_ok=True)
        rid = f'{len(list(inbox.parent.rglob("*.json"))):06d}-{cmd}'
        from orchestrator.core import controlauth
        write_json(inbox / f'{rid}.json', controlauth.sign(self.instance, {'id': rid, 'cmd': cmd, 'by': who, 'args': args}))
        svc.process_control()
        out = self.instance / 'control' / 'processed' / f'{rid}.json'
        return read_json(out)['result'] if out.exists() else {'deferred': True}
