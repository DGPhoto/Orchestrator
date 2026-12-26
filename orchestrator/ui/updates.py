"""Automatic updates for the person (V11): settings, ``ork update``, ``ork settings`` and the parent process.

The logic is in ``supervisor_runtime`` (updates.py: journal; parent.py: engine of one project). Here it meets
the installation: which folder, which projects, which activity logs. The settings are for the whole installation,
because its projects share the engine. They are in ``<installation>/supervisor.json``, written by install.py (or
by the project wizard): a copy of the source code without that file never updates itself.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .. import __version__
from ..core.multiproject import PAUSED, RUNNING, STARTING, STOPPED, UNKNOWN, project_status
from ..core.util import INSTALL_MANIFEST, INSTALL_USERS, is_locked, pid_alive as _pid_alive, write_json
from . import home

REPOSITORY = 'https://github.com/DGPhoto/Orkestrator.git'   # where the versions of this program are published
OLD_REPOSITORIES = ('https://github.com/DGPhoto/Orchestrator.git',)  # the same place, under its earlier name (V40)
CHANNELS = ('stable', 'preview')
CHANNEL_TEXT = {'stable': 'finished versions only', 'preview': 'also trial versions, which may have more problems'}
CHECK_SECONDS = 3600
MIN_CHECK_SECONDS = 60
WAIT_SECONDS = 600          # ork update: how long it follows an installation
NOT_INSTALLED = ('This copy of Orkestrator does not update itself: it was not installed with the installation '
                 'program. Get a new version by downloading it and starting its installation.')


# --- settings ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Policy:
    auto: bool = True
    channel: str = 'stable'
    check_seconds: float = CHECK_SECONDS
    repository: str = REPOSITORY
    python: str = sys.executable
    git: str = 'git'
    chosen: bool = False        # the person has already answered the question of the wizard
    damaged: bool = False


def settings_file(base):
    return Path(base) / home.UPDATE_SETTINGS


def runtime(base):
    return Path(base) / home.UPDATE_FOLDER


def installed(base):
    return (Path(base) / INSTALL_MANIFEST).is_file()


def _program(value, default):
    """A program of the settings, if it is still there: Python or git may have been installed again elsewhere."""
    if isinstance(value, str) and value and (not os.path.isabs(value) or os.path.isfile(value)):
        return value
    return default


def read_policy(base):
    """Policy of the installation, or None if it has no settings of the updates. Settings that cannot be
    understood switch the updates off: nothing is ever downloaded on a guess."""
    path = settings_file(base)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('not an object')
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        return Policy(auto=False, damaged=True)
    auto, channel = data.get('auto_update', True), data.get('update_channel', 'stable')
    seconds = data.get('release_poll_seconds', CHECK_SECONDS)
    repository = data.get('repository', REPOSITORY)
    right = (type(auto) is bool and channel in CHANNELS and type(seconds) in (int, float) and 0 < seconds < 1e9
             and isinstance(repository, str) and bool(repository.strip()))
    if not right:
        return Policy(auto=False, channel=channel if channel in CHANNELS else 'stable', damaged=True)
    return Policy(auto, channel, max(MIN_CHECK_SECONDS, seconds), current_repository(repository),
                  _program(data.get('python'), sys.executable), _program(data.get('git'), 'git'),
                  data.get('asked') is True)


def current_repository(address):
    return REPOSITORY if address in OLD_REPOSITORIES else address


def new_settings(base, python=None, git=None, previous=None):
    """Content of supervisor.json with the right paths for this computer. What the person chose is kept."""
    previous = previous if isinstance(previous, dict) else {}
    data = {'schema': 1, 'auto_update': True, 'update_channel': 'stable', 'release_poll_seconds': CHECK_SECONDS,
            'repository': REPOSITORY, **previous}
    data['repository'] = current_repository(data['repository'])
    data.update(runtime=str(runtime(base)), python=str(python or sys.executable), git=str(git or 'git'))
    return data


def ensure_settings(base, python=None, git=None):
    """Create the settings of an installation that has none. True if it can now update itself."""
    if settings_file(base).is_file():
        return True
    if not installed(base):
        return False
    write_json(settings_file(base), new_settings(base, python, git))
    return True


def change_settings(base, *, auto=None, channel=None, asked=None):
    """Save what is not None. A damaged file is kept aside and made again. OSError: it could not be written."""
    path = settings_file(base)
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        broken = not isinstance(data, dict)
    except (ValueError, RecursionError):
        broken = True
    if broken or read_policy(base).damaged:
        shutil.copyfile(path, path.with_name(path.name + '.damaged'))
        data = new_settings(base)
    for key, value in (('auto_update', auto), ('update_channel', channel), ('asked', asked)):
        if value is not None:
            data[key] = value
    write_json(path, data)
    return read_policy(base)


def policy_text(policy):
    if policy.damaged:
        return ('off, because their settings could not be read. Set them again with: '
                'ork settings --auto-update on --update-channel stable')
    if not policy.auto:
        return 'off (update when you want with: ork update)'
    return f'on, {policy.channel} ({CHANNEL_TEXT[policy.channel]})'


# --- the projects that share the engine ---------------------------------------------------------

@dataclass(frozen=True)
class Shared:
    """busy: step in progress, True, False or None (not known). cooperating: run by a parent that also
    stops between two steps when a new version waits."""
    path: Path
    name: str
    busy: object
    detail: str
    running: bool
    cooperating: bool


def _json(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def project_folders(base, env=None, settings=None, pid_alive=_pid_alive, extra=()):
    """The projects that may be using this installation: those in its folder, the default one, the one of
    ORCH_INSTANCE and, wherever they are, those of the engines that registered their use (V20)."""
    env = os.environ if env is None else env
    found = [Path(p) for p in extra]
    for path in (env.get('ORCH_INSTANCE'), home.default_instance(settings or home.settings_path(env=env))):
        if path:
            found.append(Path(path))
    try:
        found += sorted((Path(base) / 'instances').iterdir())
    except OSError:
        pass
    found = [p for p in found if (p / 'project.json').is_file()]
    try:
        # Only the names are read. Trying the locks here could refuse an engine that is starting.
        users = [_json(p) for p in sorted((Path(base) / INSTALL_USERS).glob('*.json'))]
    except OSError:
        users = []
    for user in users:
        path = user.get('instance')
        if isinstance(path, str) and path and (os.path.isdir(path) or pid_alive(user.get('pid'))):
            found.append(Path(path))
    unique, seen = [], set()
    for path in found:
        try:
            path = path.resolve()
        except (OSError, RuntimeError):
            pass
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _workers_alive(instance):
    """True if a program started by a step may still run. A record of a program that has certainly ended (for
    example the computer was turned off) does not count: it would block the updates for ever."""
    from ..core.procs import _ended
    folder = instance / 'state' / 'processes'
    try:
        names = [n for n in os.listdir(folder) if n.lower().endswith('.json')]
    except FileNotFoundError:
        return False
    for name in names:
        try:
            record = json.loads((folder / name).read_text(encoding='utf-8'))
            if not isinstance(record, dict) or not _ended(record):
                return True
        except FileNotFoundError:
            continue
        except (ValueError, KeyError, TypeError, RecursionError):
            return True
    return False


def _quiet(instance, parked, pid_alive):
    """Proof that no engine runs and no step is in progress, where the usual evidence is not enough: files left
    by a computer turned off, or an engine kept stopped on purpose by its parent. OSError: no proof."""
    for name in ('instance.lock',) + (() if parked else ('supervisor.lock',)):
        path = instance / name
        if path.exists() and is_locked(path):
            return False
    if _workers_alive(instance):
        return False
    for path in ('RUNNING.lock', 'state/service.json'):
        data = _json(instance / path)
        if data.get('status') != 'STOPPED' and pid_alive(data.get('pid')):
            return False
    return True


def look(instance, clock=time.time, pid_alive=_pid_alive):
    """Shared state of one project. In doubt ``busy`` is None, which keeps the version as it is."""
    from supervisor_runtime.parent import live_parent
    from supervisor_runtime.projects import step_doubt
    instance = Path(instance)
    st = project_status(instance, clock=clock, pid_alive=pid_alive)
    busy, detail, parent = st.step_running, st.detail, None
    try:
        parent = live_parent(instance)
        if busy is False:
            doubt = step_doubt(instance) if st.engine in (RUNNING, PAUSED) else None
            if doubt:
                busy, detail = None, doubt
        else:
            # Proof against the evidence: only for an engine that its parent keeps stopped, or that is not
            # running at all. An engine that runs, or is starting, is believed.
            parked = bool(parent) and parent['phase'] in ('PARKED', 'BACKOFF')
            gone = parent is None and st.engine in (STOPPED, UNKNOWN)
            if (parked or gone) and not st.problems and _quiet(instance, parked, pid_alive):
                busy, detail = False, 'not running'
    except (OSError, ValueError) as ex:
        busy, detail = None, 'could not be checked: ' + type(ex).__name__
    later = parent.get('postponed') if parent else 0    # this parent cannot take part in an installation now
    cooperating = parent is not None and not (type(later) in (int, float) and clock() < later)
    return Shared(instance, st.name, busy, detail, st.engine in (RUNNING, PAUSED, STARTING), cooperating)


class Projects:
    """Every project of the installation; ``own`` is always one of them. Also a source for the ActivityGate."""
    name = 'projects'

    def __init__(self, base, own=None, env=None, settings=None, clock=time.time, pid_alive=_pid_alive):
        self.base, self.env, self.settings, self.clock, self.pid_alive = base, env, settings, clock, pid_alive
        self.own = Path(own).resolve() if own else None

    def folders(self):
        return project_folders(self.base, self.env, self.settings, self.pid_alive, (self.own,) if self.own else ())

    def states(self):
        return [look(p, self.clock, self.pid_alive) for p in self.folders()]

    def others(self):
        return [look(p, self.clock, self.pid_alive) for p in self.folders() if p != self.own]

    def __call__(self):
        from supervisor_runtime.projects import ProjectActivity
        names, out = {}, []
        for s in self.states():     # two projects may have the same name
            names[s.name] = names.get(s.name, 0) + 1
            name = s.name if names[s.name] == 1 else f'{s.name} ({names[s.name]})'
            out.append(ProjectActivity(name, s.busy, s.detail))
        return out


# --- activity log ------------------------------------------------------------------------------

def write_activity(instance, level, text, now=None, tz=None):
    """One line in the activity log of a project, with the same format and lock as the engine."""
    from ..core.eventlog import _locked, _write_all
    from .activity import local_time
    folder = Path(instance) / 'logs'
    line = f'{local_time(time.time() if now is None else now, tz)}  {level:<10}{" ".join(str(text).split())}\n'
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _locked(folder / '.activity.lock', lambda: _write_all(folder / 'activity.log', line.encode('utf-8')))
        return True
    except OSError:
        return False


class Announcer:
    """Writes the results of the updater in the log of every project that is running. The wait for a step, or for
    a project that tries the version, is said once for each version, not at every look, and only in the
    project's own log: the parent of every other project sees it and says it too."""
    OWN = ('waiting', 'untried', 'detached', 'not_started', 'unreadable', 'damaged')

    def __init__(self, projects, own=None, clock=time.time, tz=None):
        self.projects, self.own, self.clock, self.tz = projects, own, clock, tz
        self.waiting = None

    def fresh(self, results):
        out = []
        for r in results:
            if r.kind in ('waiting', 'untried'):
                if self.waiting == (r.kind, r.version):
                    continue
                self.waiting = (r.kind, r.version)
            elif r.kind in ('installing', 'rolled_back', 'withdrawn'):
                self.waiting = None
            if r.message:
                out.append(r)
        return out

    def __call__(self, results):
        results = self.fresh(results)
        if not results:
            return
        try:
            folders = [s.path for s in self.projects.states() if s.running or s.cooperating]
        except Exception:  # the line matters more than the list
            folders = []
        if self.own and self.own not in folders:
            folders.append(self.own)
        for r in results:
            for folder in folders if r.kind not in self.OWN else [self.own] if self.own else []:
                write_activity(folder, r.level, r.message, self.clock(), self.tz)


# --- updater and parent ------------------------------------------------------------------------

def base_version(base):
    """Version in the installation folder, read from its files: this code may be of another version."""
    try:
        text = (Path(base) / 'orchestrator' / '__init__.py').read_text(encoding='utf-8')
        return text.split('__version__', 1)[1].split('=', 1)[1].strip().splitlines()[0].strip('\'" ')
    except (OSError, ValueError, IndexError):
        return __version__


def make_updater(base, policy, projects, *, source=None, clock=time.time, tz=None, soak=None):
    from supervisor_runtime.parent import SOAK_SECONDS, trial_health
    from supervisor_runtime.projects import ActivityGate
    from supervisor_runtime.releases import ReleaseChannel
    from supervisor_runtime.updates import Updater
    root = runtime(base)
    source = source or ReleaseChannel(root, policy.repository, policy.python, policy.git, channel=policy.channel)
    updater = Updater(root, source, current=base_version(base), channel=policy.channel,
                      gate=ActivityGate([projects]), clock=clock, check_seconds=policy.check_seconds, tz=tz)
    updater.health = trial_health(projects.folders, updater.default_health, clock=clock,
                                  soak=SOAK_SECONDS if soak is None else soak)
    return updater


def supervise_managed(code, instance, approve_by=None, **options):
    """Run the engine of ``instance`` with the managed parent. None if this engine is not an installation that
    can update itself: the caller uses the supervisor of version 3."""
    base = home.installation_folder(code)
    if read_policy(base) is None:
        return None
    from supervisor_runtime.local import Lock
    from supervisor_runtime.parent import ProjectParent
    from ..core.recovery import recovery_denial
    instance = Path(instance).resolve()
    lock = Lock(instance / 'supervisor.lock')
    if not lock.acquire():
        print('Supervisor already active; no second instance', flush=True)
        return 3
    try:
        if is_locked(instance / 'instance.lock'):
            print('Coordinator already active; no duplicate', flush=True)
            return 3
        projects = Projects(base, instance)
        policy = read_policy(base) or Policy(auto=False)
        if policy.damaged:
            write_activity(instance, 'WARN', 'Automatic updates are ' + policy_text(policy))
        updater = make_updater(base, policy, projects)
        parent = ProjectParent(
            instance, runtime(base), base, base_version(base), updater=updater, others=projects.others,
            policy=lambda: read_policy(base) or Policy(auto=False), announce=Announcer(projects, instance),
            denial=recovery_denial, approve_by=approve_by, **options)
        return parent.run()
    finally:
        lock.release()


# --- commands ----------------------------------------------------------------------------------

# Like "python -m", without looking for code in the current folder (V49).
RUN_MODULE = ("import sys; sys.path[:] = [p for p in sys.path if p]; import runpy; "
              "runpy.run_module(sys.argv.pop(1), run_name='__main__', alter_sys=True)")
OWN_COMMANDS = ('update',)   # always done by the installed version: it works even if a new one does not


def run_selected_version(code, argv, popen=subprocess.Popen):
    """``ork ...``: if a newer version was installed by an update, its commands are the ones to use. Runs them
    and returns the exit code; None when this code is the one to use. ``argv`` starts with ``ork``."""
    code = Path(code)
    if home.installation_folder(code) != code or not settings_file(code).is_file():
        return None
    from .commands import parser
    try:
        known, _ = parser().parse_known_args(argv[1:])
        if known.cmd in OWN_COMMANDS:
            return None
    except SystemExit:       # the newer version explains what is wrong with the command, or knows it
        pass
    from supervisor_runtime.inuse import EngineUse
    from supervisor_runtime.releases import engine_env
    from supervisor_runtime.updates import confirmed_engine
    record = confirmed_engine(runtime(code))
    if record is None:
        return None
    use = EngineUse(runtime(code), record['path'])
    try:
        if not use.acquire():
            return None
        proc = popen([sys.executable, '-c', RUN_MODULE, 'orchestrator', *argv], env=engine_env(record['path']))
    except OSError:
        use.release()
        return None
    try:
        while True:
            try:
                return proc.wait()
            except KeyboardInterrupt:   # the command got the same Ctrl+C and decides what to do
                continue
    finally:
        use.release()


def _projects(ctx):
    return Projects(ctx.engine, env=ctx.env, settings=ctx.settings, clock=ctx.now, pid_alive=ctx.pid_alive)


def _policy(ctx):
    from .commands import Stop
    policy = read_policy(ctx.engine)
    if policy is None:
        raise Stop(NOT_INSTALLED, 1)
    return policy


def cmd_update(a, ctx, source=None):
    """``ork update``: look for a new version and install it now, if no step is in progress."""
    from .commands import EXIT_BUSY
    policy = _policy(ctx)
    projects = _projects(ctx)
    updater = make_updater(ctx.engine, policy, projects, source=source, clock=ctx.now, tz=ctx.tz)
    announcer = Announcer(projects, clock=ctx.now, tz=ctx.tz)
    if a.check:
        result = updater.look()
        if result.kind == 'available':
            ctx.write(f'Version {result.version} is available. This is version {updater.status()["current"]}.')
            ctx.write('It will be installed by itself between two pieces of work. To install it now: ork update'
                      if policy.auto else 'Install it with: ork update')
            return 0
        return _outcome(ctx, updater, result)
    ctx.write('Looking for a new version...')
    updater.request_check()
    end = ctx.now() + WAIT_SECONDS
    try:
        while True:
            results = updater.step()
            for r in announcer.fresh(results):
                ctx.write(r.message, r.level)
            announcer.waiting = None
            announcer([r for r in results if r.kind not in ('waiting', 'untried', 'retry_later')])
            last = results[-1] if results else None
            kinds = {r.kind for r in results}
            if 'updated' in kinds:
                updater.prune()
                return 0
            if 'untried' in kinds:      # nothing works now: the next start is the real trial
                return 0
            if 'rolled_back' in kinds:
                return 1
            if 'waiting' in kinds:
                ctx.write('Nothing was changed: a piece of work is in progress. '
                          + ('The new version will be installed by itself when it ends.' if policy.auto
                             else 'Try again later with: ork update'), 'WARN')
                return EXIT_BUSY
            if last is None or last.kind in ('up_to_date', 'retry_later', 'unsupported', 'idle'):
                return _outcome(ctx, updater, last, said=True)
            if ctx.now() >= end:
                ctx.write('Another update is in progress. Look at the result later with: ork update'
                          if last.kind == 'locked' else
                          'The new version is still being tried. The result will be in the activity log: ork log',
                          'WARN')
                return EXIT_BUSY
            ctx.sleep(1)
    except KeyboardInterrupt:
        ctx.write('')
        ctx.write('An installation that has begun goes on by itself while Orkestrator is running. '
                  'See its result with: ork update', 'WARN')
        return 130


def _outcome(ctx, updater, result, said=False):
    kind = result.kind if result else 'up_to_date'
    if kind == 'locked':
        ctx.write('Another update is in progress. Try again in a few minutes.', 'WARN')
        return 3
    if kind in ('up_to_date', 'idle'):
        ctx.write(f'You have the latest version ({updater.status()["current"]}).', 'OK')
        return 0
    if result.message and not said:
        ctx.write(result.message, result.level)
    return 1


def cmd_settings(a, ctx):
    """``ork settings``: automatic updates of the installation."""
    from .commands import Stop, computer_reason
    policy = _policy(ctx)
    if a.auto_update is None and a.update_channel is None:
        ctx.write('Automatic updates: ' + policy_text(policy), 'WARN' if policy.damaged else None)
        ctx.write('Change them with: ork settings --auto-update on|off --update-channel stable|preview')
        return 0
    auto = None if a.auto_update is None else a.auto_update == 'on'
    if auto is None and policy.damaged:
        auto = False            # they stay off until the person turns them on
    try:
        policy = change_settings(ctx.engine, auto=auto, channel=a.update_channel, asked=True)
    except OSError as ex:
        raise Stop(f'The settings could not be saved in {settings_file(ctx.engine)}: {computer_reason(ex)}.', 1) from ex
    ctx.write('Saved. Automatic updates: ' + policy_text(policy), 'OK')
    ctx.write('This is valid for all the projects on this computer that use this Orkestrator.')
    return 0


UPDATE_CHOICES = (
    ((True, 'stable'), 'Yes, only finished versions (recommended)'),
    ((True, 'preview'), 'Yes, also trial versions, which may have more problems'),
    ((False, None), 'No, I will do it myself with: ork update'),
)


def choice_of(policy):
    return (True, policy.channel) if policy.auto and not policy.damaged else (False, None)


def ask_updates(io, current):
    """The question of the wizard and of the menu. ``io``: menu.Menu."""
    return io.ask_choice('Should Orkestrator install its new versions by itself, between two pieces of work?',
                         UPDATE_CHOICES, current)
