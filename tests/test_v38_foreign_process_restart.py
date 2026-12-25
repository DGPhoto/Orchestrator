"""V38: why test_32, test_36 and test_h01 failed at random with several suites on the same computer.

The suites share nothing but the list of processes. While a step was ending, one process of another suite
that could not be interpreted made the engine say "process_registry_error": the step was good, but it was
repeated. After the restart of test_32 the review was then asked twice.

Here that process is there at exactly one point, the end of the chosen step, and nobody can tell its group.
"""
import copy
import os
import sys
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from helpers import Env
from orchestrator.core import procs
from orchestrator.core.pipeline import Pipeline
from orchestrator.core.service import Service


@skipUnless(sys.platform.startswith('linux'), 'needs the /proc of Linux')
class ForeignProcessAtTheEndOfAStep(Env):
    def setUp(self):
        super().setUp()
        self.steps = []
        self.disturbed = None
        mine, read, run_step = Path('/proc') / str(os.getpid()) / 'stat', procs._proc_read, Pipeline.run_step

        def proc_read(path):
            if path == mine and self.steps and self.steps[-1] == self.disturbed:
                raise PermissionError(13, 'denied')
            return read(path)

        def step(pipeline, task, state, name, cancel):
            self.steps.append(name)
            try:
                return run_step(pipeline, task, state, name, cancel)
            finally:
                if name == self.disturbed:
                    self.disturbed = None       # once: the process of the other suite ends soon
                self.steps.append(None)
        for target, name, value in ((procs, '_proc_read', proc_read), (procs, '_kernel_pgid', lambda pid: None),
                                    (Pipeline, 'run_step', step)):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def assertNoRepetition(self, expected):
        self.assertEqual([s for s in self.steps if s], expected)
        log = (self.instance / 'logs' / 'orchestrator.log').read_text(encoding='utf-8')
        self.assertNotIn('Processo/gruppo non terminato', log)

    def test_restart_does_not_repeat_the_review(self):
        self.disturbed = 'review'
        svc = self.service()
        self.run_ticks(svc, 8)
        svc.release()
        svc2 = Service(self.instance, clock=self.clock, inline=True, echo=False)
        svc2.start()
        self.addCleanup(svc2.release)
        self.run_ticks(svc2, 5)
        self.assertEqual(self.tstate(svc2, 'T1')['status'], 'DONE')
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertEqual(len(self.prompts('review')), 1)
        self.assertEqual(svc2.svc['counters']['reviews'], 1)
        self.assertNoRepetition(['develop', 'publish', 'review', 'integrate'])

    def test_changed_mandate_is_developed_and_reviewed_once_more(self):
        self.disturbed = 'develop'
        svc = self.service()
        self.run_ticks(svc, 3)
        svc.reap()
        self.assertEqual(self.tstate(svc, 'T1')['step'], 'integrate')
        new = copy.deepcopy(svc.plan)
        new['tasks'][0]['acceptance_criteria'] = ['new requirement']
        self.assertTrue(self.control(svc, 'plan-apply', plan=new, reason='new requirement')['ok'])
        self.run_ticks(svc, 9)
        self.assertEqual(self.tstate(svc, 'T1')['status'], 'DONE')
        self.assertEqual((len(self.prompts('code')), len(self.prompts('review'))), (2, 2))
