"""Ask projects whether a step is in progress, before an engine update.

An update may be activated only when no active project that uses this engine
is in the middle of a step. This module defines the question ("is anything
running?") and the extension point that lets other components list the
projects; one ready-made source inspects a single project (instance) folder.

Only the standard library; no engine imports. Anything that cannot be read
or understood counts as "maybe busy": an update is never activated on a guess.
"""
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from .local import locked, pid_exists, read

HEARTBEAT_FRESH_SECONDS = 180  # same grace used by the RC7 parent for engine health


@dataclass(frozen=True)
class ProjectActivity:
    """Answer from one project.

    busy: True (a step is in progress), False (nothing running) or
    None (unknown: treated as busy).
    """
    name: str
    busy: object
    detail: str = ''


@dataclass(frozen=True)
class GateReport:
    idle: bool
    projects: tuple = field(default_factory=tuple)

    @property
    def busy(self):
        """Names of projects that are working or could not be checked."""
        return tuple(p.name for p in self.projects if p.busy is not False)


class ActivityGate:
    """Collects the state of every active project from pluggable sources.

    A source is any callable returning a ProjectActivity, an iterable of
    them, or None (no project). Sources are asked in order each time
    `report()` is called. A source that raises is reported as an unknown
    project, so the gate stays closed.
    """

    def __init__(self, sources=()):
        self.sources = list(sources)

    def add_source(self, source):
        """Extension point: register a further provider of project states."""
        if not callable(source):
            raise TypeError('project source must be callable')
        self.sources.append(source)
        return source

    def report(self):
        projects = []
        for index, source in enumerate(self.sources):
            name = getattr(source, 'name', None) or 'source-%d' % (index + 1)
            items = []
            try:
                answer = source()
                if answer is None:
                    continue
                if isinstance(answer, ProjectActivity) or not hasattr(answer, '__iter__'):
                    answer = (answer,)
                for item in answer:  # a lazy source can also fail here, after some answers (V11, X13)
                    items.append(item)
            except Exception as ex:  # never activate because a probe crashed
                items.append(ProjectActivity(str(name), None, 'could not be checked: ' + type(ex).__name__))
            for item in items:
                if not isinstance(item, ProjectActivity):
                    item = ProjectActivity(str(name), None, 'unexpected answer')
                elif item.busy not in (True, False, None):
                    item = ProjectActivity(item.name, None, 'unexpected answer')
                projects.append(item)
        return GateReport(all(p.busy is False for p in projects), tuple(projects))

    def idle(self):
        return self.report().idle


def step_doubt(instance):
    """Why the heartbeat of a running engine does not prove that no step is in progress, or None (V11, X08).

    ``jobs`` must be there and be a list, and no saved task may still have a step assigned: the engine
    records it in the task before the step starts and clears it when the result is saved.
    OSError or ValueError: the files could not be read.
    """
    hb = read(Path(instance) / 'state' / 'heartbeat.json', {})
    jobs = hb.get('jobs') if isinstance(hb, dict) else None
    if not isinstance(jobs, list):
        return 'the list of steps in progress is missing'
    tasks = Path(instance) / 'state' / 'tasks'
    try:
        names = os.listdir(tasks)
    except FileNotFoundError:
        return None
    for name in sorted(names):
        if not name.endswith('.json'):
            continue
        task = read(tasks / name, {})
        if not isinstance(task, dict):
            return 'task %s could not be read' % name[:-5]
        if task.get('job'):
            return 'a step of task %s may be in progress' % name[:-5]
    return None


class InstanceActivity:
    """Source for one project folder (instance) run by this engine.

    Busy when: worker processes are registered; the engine runs and its fresh
    heartbeat lists jobs; or the RC7 parent is in the middle of a switch.
    Unknown when the engine runs but its heartbeat is missing, stale, incomplete
    or contradicted by a saved task (see step_doubt).
    Idle when the engine is not running and nothing is registered, or when it
    runs with a fresh heartbeat and no jobs.
    """

    def __init__(self, instance, *, name=None, clock=time.time, fresh_seconds=HEARTBEAT_FRESH_SECONDS):
        self.instance = Path(instance)
        self.name = name or self.instance.name
        self.clock = clock
        self.fresh_seconds = fresh_seconds

    def running(self):
        lock = self.instance / 'instance.lock'
        if lock.exists() and locked(lock):  # never create the lock file of a project
            return True
        marker = read(self.instance / 'RUNNING.lock', {})
        return bool(isinstance(marker, dict) and pid_exists(marker.get('pid')))

    def __call__(self):
        try:
            return self.check()
        except (OSError, ValueError) as ex:
            return ProjectActivity(self.name, None, 'could not be checked: ' + type(ex).__name__)

    def check(self):
        if not self.instance.is_dir():
            return ProjectActivity(self.name, None, 'project folder not found')
        manager = read(self.instance / 'manager' / 'state.json', {})
        if isinstance(manager, dict) and manager.get('phase') in ('DRAIN', 'PROBATION', 'ABORT'):
            return ProjectActivity(self.name, True, 'engine is restarting')
        registry = self.instance / 'state' / 'processes'
        if registry.is_dir() and any(registry.glob('*.json')):
            return ProjectActivity(self.name, True, 'worker processes are running')
        if not self.running():
            return ProjectActivity(self.name, False, 'not running')
        hb = read(self.instance / 'state' / 'heartbeat.json', {})
        if not isinstance(hb, dict):
            return ProjectActivity(self.name, None, 'unreadable heartbeat')
        epoch = hb.get('epoch')
        age = self.clock() - epoch if isinstance(epoch, (int, float)) else None
        if age is None or not 0 <= age < self.fresh_seconds:
            return ProjectActivity(self.name, None, 'no recent heartbeat')
        jobs = hb.get('jobs')
        if isinstance(jobs, list) and jobs:
            return ProjectActivity(self.name, True, 'working on ' + ', '.join(str(j) for j in jobs))
        doubt = step_doubt(self.instance)
        if doubt:
            return ProjectActivity(self.name, None, doubt)
        return ProjectActivity(self.name, False, 'running, no step in progress')
