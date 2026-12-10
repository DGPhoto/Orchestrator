"""Engine-side managed lifecycle tests using real Git fixtures and fake agents."""
import threading
import time

from helpers import Env, write_json, read_json
from orchestrator.core import controlauth
from orchestrator.core.service import Service, StartupRefused


class ManagedEngineTests(Env):
    def begin(self):
        old = self.service()
        plan = old.svc['plan'].copy()
        old.release()
        manager_path = self.instance / 'manager' / 'state.json'
        token = 'probation-test'
        state = {'schema': 1, 'desired': 'RUN', 'phase': 'PROBATION', 'nonce': token}
        write_json(manager_path, state)
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        errors = []

        def start():
            try:
                svc.start(managed_token=token)
            except Exception as ex:
                errors.append(ex)

        worker = threading.Thread(target=start, daemon=True)
        worker.start()

        def cleanup():
            write_json(manager_path, {**state, 'phase': 'ABORT'})
            worker.join(10)
            svc.release()

        self.addCleanup(cleanup)
        deadline = time.monotonic() + 15
        ready_path = manager_path.parent / 'ready.json'
        while not ready_path.exists() and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertTrue(ready_path.exists(), errors)
        self.assertTrue(worker.is_alive(), errors)
        ready = read_json(ready_path)
        self.assertEqual(ready['nonce'], token)
        self.assertEqual(ready['plan'], plan)
        self.assertEqual(read_json(self.instance / 'state' / 'heartbeat.json')['managed_nonce'], token)
        self.assertEqual(len(self.prompts('code')), 0)
        return svc, worker, errors, manager_path, state

    def test_probation_then_graceful_update_drain_preserves_partial(self):
        svc, worker, errors, path, state = self.begin()
        write_json(path, {**state, 'phase': 'ACTIVE'})
        worker.join(15)
        self.assertFalse(worker.is_alive())
        self.assertFalse(errors)
        svc.tick()
        self.assertEqual(len(self.prompts('code')), 1)
        write_json(path, {**state, 'phase': 'DRAIN', 'candidate': {'tag': 'engine/3.0.0-rc8'}})
        svc.tick()
        self.assertTrue(svc.stopping)
        self.assertFalse(svc.svc.get('stop_requested'))
        self.assertEqual(svc.svc['shutdown_reason'], 'UPDATE_DRAIN')
        self.assertEqual(len(self.prompts('code')), 1)
        self.assertEqual(len(self.prompts('review')), 0)
        self.assertEqual((svc.pipeline.repo_dir('T1') / 'src' / 'a.txt').read_text(encoding='utf-8'), 'A')
        svc.shutdown()
        self.assertFalse(svc.store.service()['stopped_by_operator'])

    def test_authenticated_stop_during_probation_never_dispatches(self):
        svc, worker, errors, path, state = self.begin()
        rid = 'probation-stop'
        request = controlauth.sign(self.instance, {'id': rid, 'cmd': 'stop', 'by': 'op', 'args': {'now': False}})
        write_json(self.instance / 'control' / 'inbox' / (rid + '.json'), request)
        worker.join(15)
        self.assertFalse(worker.is_alive())
        self.assertTrue(errors and isinstance(errors[0], StartupRefused), errors)
        saved = svc.store.service()
        self.assertTrue(saved['stop_requested'])
        self.assertEqual(saved['managed_stop_nonce'], state['nonce'])
        self.assertEqual(len(self.prompts('code')), 0)
