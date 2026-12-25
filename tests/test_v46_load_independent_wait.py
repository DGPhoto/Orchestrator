"""V46: the parallel end-to-end test (test_h3) does not depend on the speed of the computer.

The real `test_h3` runs here with a simulated service and a simulated time: nothing waits for real.
"""
import queue
import threading
import types
import unittest
from unittest import mock

import test_review_fixes as fixes

NAME = 'test_h3_threaded_end_to_end_with_parallel_workers'


class SlowComputer:
    """Service and `time` module together: every tick takes `tick_seconds` of simulated time."""

    def __init__(self, tick_seconds, done_at=None, stuck=None, with_jobs=False):
        self.now = self.start_time = 1000.0
        self.tick_seconds, self.done_at, self.ticks = tick_seconds, done_at, 0
        self.stuck = stuck or {}
        self.with_jobs = with_jobs
        self.jobs, self.svc = {}, {'status': 'RUNNING'}
        self.cancel_all = threading.Event()
        self.store = types.SimpleNamespace(task=self.task)

    # the `time` module
    def time(self):
        return self.now

    monotonic = time

    def sleep(self, seconds):
        self.now += seconds

    def elapsed(self):
        return self.now - self.start_time

    # the service
    def start(self, who):
        pass

    def release(self):
        pass

    def task(self, tid):
        if self.done_at is not None and self.elapsed() >= self.done_at:
            return {'status': 'DONE', 'step': None}
        return self.stuck.get(tid, {'status': 'REVIEWING', 'step': 'review'})

    def _run_job(self, job):
        pass

    def tick(self):
        self.ticks += 1
        self.now += self.tick_seconds
        self.jobs.clear()
        if self.with_jobs:
            job = types.SimpleNamespace(step='review', cancel=threading.Event())
            job.thread = threading.Thread(target=self._run_job, args=(job,))
            self.jobs['T1'] = job
            job.thread.start()
            job.thread.join()  # already ended: its event must be there when the test starts to wait


def run_h3(computer):
    result = unittest.TestResult()
    with mock.patch.object(fixes, 'Service', lambda *a, **k: computer), mock.patch.object(fixes, 'time', computer):
        fixes.Concurrency(NAME).run(result)
    return result, '\n'.join(text for _, text in result.failures + result.errors)


class LoadIndependentWait(unittest.TestCase):
    def test_slow_computer_passes(self):
        computer = SlowComputer(tick_seconds=10, done_at=400)
        result, text = run_h3(computer)
        self.assertTrue(result.wasSuccessful(), text)
        self.assertEqual(computer.elapsed(), 400)

    def test_real_block_fails_at_the_limit_and_shows_every_task(self):
        computer = SlowComputer(tick_seconds=50, stuck={
            'T1': {'status': 'DONE', 'step': None},
            'T2': {'status': 'WAITING_SERVICE', 'step': 'develop', 'waiting_reason': 'alpha: transient'},
            'T4': {'status': 'INTEGRATING', 'step': 'integrate'}})
        result, text = run_h3(computer)
        self.assertEqual((len(result.failures), len(result.errors)), (1, 0), text)
        self.assertIn('tasks not completed in 600 seconds', text)
        self.assertIn('service: RUNNING', text)
        self.assertIn('T1: DONE', text)
        self.assertIn('T2: WAITING_SERVICE, step develop, no running job, alpha: transient', text)
        self.assertIn('T3: REVIEWING, step review, no running job', text)
        self.assertIn('T4: INTEGRATING, step integrate, no running job', text)
        self.assertEqual(computer.elapsed(), 600)

    def test_blocked_task_fails_at_once_with_the_reason(self):
        computer = SlowComputer(tick_seconds=1, stuck={
            'T3': {'status': 'BLOCKED_TECHNICAL', 'step': 'validate', 'blocked': {'reason': 'broken for the test'}}})
        result, text = run_h3(computer)
        self.assertEqual((len(result.failures), len(result.errors)), (1, 0), text)
        self.assertIn('T3: BLOCKED_TECHNICAL, step validate, no running job, broken for the test', text)
        self.assertEqual(computer.ticks, 1)

    def test_the_end_of_a_job_wakes_the_wait(self):
        empty = []

        class Recorded:
            def __init__(self):
                self.real = queue.SimpleQueue()
                self.put = self.real.put

            def get(self, timeout):
                try:
                    return self.real.get(timeout=timeout)
                except queue.Empty:
                    empty.append(timeout)
                    raise

        computer = SlowComputer(tick_seconds=1, done_at=5, with_jobs=True)
        with mock.patch.object(fixes, 'queue', types.SimpleNamespace(SimpleQueue=Recorded, Empty=queue.Empty)):
            result, text = run_h3(computer)
        self.assertTrue(result.wasSuccessful(), text)
        self.assertEqual(computer.ticks, 5)
        self.assertEqual(empty, [])  # never waited for the pulse


if __name__ == '__main__':
    unittest.main()
