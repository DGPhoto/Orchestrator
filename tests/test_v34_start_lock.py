"""V34: `start` uses only settings and state read while it holds the instance lock."""
import os
import shutil

from helpers import Env, read_json, unittest, write_json
from orchestrator.core.service import InstanceBusy, Service, StartupRefused
from orchestrator.core.util import is_locked


class StartWindow(Env):
    def waiting_start(self):
        """A `start` that has read the project and has not taken the lock yet."""
        svc = Service(self.instance, clock=self.clock, inline=True, echo=False)
        self.addCleanup(svc.release)
        return svc

    def replace_project(self):
        """What the guided setup does while it holds the lock: old files to a backup, a new project."""
        backup = self.instance / 'backup-1'
        backup.mkdir()
        for name in ('project.json', 'plan.json', 'state', 'questions', 'logs'):
            if (self.instance / name).exists():
                shutil.move(str(self.instance / name), str(backup / name))
        project = self.project()
        project['project'] = {'id': 'fresh', 'name': 'Fresh project'}
        write_json(self.instance / 'project.json', project)
        write_json(self.instance / 'plan.json', self.plan())

    def installed(self):
        """A project with an installed plan, a question and a task, whose engine is not running."""
        svc = self.service()
        svc.tick()
        svc.block(svc.store.task('T1'), 'technical', 'old question')
        svc.jobs.clear()
        svc.save_svc()
        svc.release()

    def test_old_state_is_not_written_into_the_new_project(self):
        self.installed()
        late = self.waiting_start()
        self.assertTrue(late.plan)
        self.replace_project()
        with self.assertRaisesRegex(StartupRefused, 'No plan installed'):
            late.start()
        saved = read_json(self.instance / 'state' / 'service.json')
        self.assertIsNone(saved.get('plan'))
        self.assertEqual(saved['project_name'], 'Fresh project')
        self.assertEqual(late.config.project_id, 'fresh')
        self.assertEqual((late.plan, late.store.tasks(), late.questions.items()), (None, {}, []))
        self.assertFalse((self.instance / 'state' / 'plan' / 'current.json').exists())
        self.assertFalse(is_locked(self.instance / 'instance.lock'))

    def test_plan_approval_given_for_the_old_project_is_not_used(self):
        late = self.waiting_start()
        self.replace_project()
        with self.assertRaisesRegex(StartupRefused, 'project changed'):
            late.start('op')
        self.assertFalse((self.instance / 'state' / 'plan' / 'current.json').exists())
        self.assertFalse(is_locked(self.instance / 'instance.lock'))
        again = self.waiting_start()          # the same command, given again, works
        again.start('op')
        self.assertEqual(again.svc['plan']['rev'], 1)

    def test_work_saved_by_another_engine_in_the_window_is_kept(self):
        self.installed()
        late = self.waiting_start()
        other = self.waiting_start()
        other.start()
        self.assertTrue(self.control(other, 'priority-set', task='T1', priority='P0', reason='first')['ok'])
        other.svc['counters']['reviews'] = 7
        other.save_svc()
        other.release()
        late.start()
        self.assertEqual(late.svc['plan']['rev'], 2)
        self.assertEqual(late.task('T1')['priority'], 'P0')
        self.assertEqual(late.svc['counters']['reviews'], 7)

    def test_busy_instance_is_not_read_again_nor_changed(self):
        running = self.service()
        late = self.waiting_start()
        before = (self.instance / 'state' / 'service.json').read_bytes()
        with self.assertRaises(InstanceBusy):
            late.start()
        self.assertEqual((self.instance / 'state' / 'service.json').read_bytes(), before)
        self.assertIsNotNone(running._plock.fd)

    def test_drive_detection_chosen_by_the_caller_survives_the_second_read(self):
        late = self.waiting_start()
        before = late.storage
        before.detector = lambda: ['drive']
        late.start('op')
        self.assertIsNot(late.storage, before)
        self.assertEqual(late.storage.detector(), ['drive'])

    def test_unreadable_settings_after_the_lock_release_it(self):
        late = self.waiting_start()
        (self.instance / 'project.json').write_text('{', encoding='utf-8')
        with self.assertRaises(StartupRefused):
            late.start('op')
        self.assertFalse(is_locked(self.instance / 'instance.lock'))
        self.assertFalse(os.path.exists(self.instance / 'RUNNING.lock'))


if __name__ == '__main__':
    unittest.main()
