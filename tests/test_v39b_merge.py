"""V39B: where the data safety of V39 meets the path without dead ends of V28 (docs/V4-V39.md, "Merge with V28")."""
import json
import unittest
from pathlib import Path

from test_v32_support import Keys, RealGitCase, Result, V32Case
from orchestrator.core.util import ProcessLock
from orchestrator.ui import home, wizard

REST = ('', '', '', '', '')                                     # coder, reviewer, coders, autonomy, check
LOCAL = ('Demo', '2', '', 'y', *REST)                           # up to the last question
TASK = ('First page', 'Show a welcome page', 'It opens', '', '', '')
URL = 'https://github.com/someone/demo'
OID = '1' * 40


def titles(instance):
    return [t['title'] for t in json.loads((instance / 'plan.json').read_text(encoding='utf-8'))['tasks']]


class AddressesThatCannotBeUsed(V32Case):
    """The answers that only V39 refuses count as a try of V28, and the way out is offered."""

    def test_three_refusals_then_a_folder_on_this_computer(self):
        for name, answer in (('not understood', 'something else\n'), ('no TAB', f'{OID} refs/heads/main\n'),
                             ('detached HEAD', f'{OID}\tHEAD\n'), ('only a tag', f'{OID}\trefs/tags/A\u00a0B\n')):
            with self.subTest(name):
                self.remotes[URL] = Result(0, answer)
                keys = Keys(name, '', '1', URL, URL, URL, '', '', 'y', *REST, '', 'n')
                self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
                self.assertIn('How do you want to go on without GitHub?', self.text)
                cfg = self.project(wizard.project_id(name)).data
                self.assertEqual(cfg['storage'], {'mode': 'local', 'project_dir': str(self.home / name)})

    def test_every_problem_says_its_kind(self):
        for answer in ('something else\n', f'{OID}\tHEAD\n'):
            self.remotes[URL] = Result(0, answer)
            info, problem = wizard.check_repository(self.system(), '/bin/git', URL)
            self.assertIsNone(info)
            self.assertEqual(problem.kind, 'other')


class WayOutOfGitHub(V32Case):
    """The folder chosen after leaving GitHub follows the rules of V39."""

    def test_a_link_is_refused_and_another_folder_can_be_typed(self):
        real = self.folder('real', {'mine.txt': 'x'})
        link = self.link('link', real)
        keys = Keys('Demo', '', '1', '1', '', str(link), str(real), *REST, '', 'n')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn('reached through a link', self.text)
        self.assertEqual(self.project('demo').data['storage']['project_dir'], str(real))

    def test_a_folder_swapped_at_the_last_question_stops(self):
        chosen, other = self.folder('chosen', {'a.txt': 'a'}), self.folder('other', {'b.txt': 'b'})

        def swap():
            chosen.rename(self.root / 'moved')
            other.rename(chosen)
            return ''
        keys = Keys('Demo', '', '1', '1', '', str(chosen), *REST, swap)
        self.assertEqual(self.orch_default('new-project', stdin=keys), 1, self.text)
        self.assertIn('was replaced by another folder', self.text)
        self.assertFalse(self.engine_instances.exists())


class NotTheDefaultProject(V32Case):
    """Settings that cannot be read stay as they are (V39): the next steps of V28 name the new project."""

    def setUp(self):
        super().setUp()
        self.settings = Path(self.system().settings)
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        self.settings.write_bytes(b'keep')

    def test_the_commands_shown_work_on_the_new_project(self):
        self.assertEqual(self.orch_default('new-project', stdin=Keys(*LOCAL, '', 'n')), 0, self.text)
        self.assertEqual(self.settings.read_bytes(), b'keep')
        self.assertIn(f'ork task add --instance "{self.demo}"', self.text)
        self.assertIn(f'ork start --instance "{self.demo}"', self.text)
        self.assertNotIn('is now your default project', self.text)
        self.assertEqual(self.orch_default('task', 'add', '--instance', str(self.demo), stdin=Keys(*TASK, '')), 0,
                         self.text)
        self.assertEqual(titles(self.demo), ['First page'])

    def test_the_first_task_goes_to_the_new_project(self):
        self.assertEqual(self.orch_default('new-project', stdin=Keys(*LOCAL, '', '', *TASK, '')), 0, self.text)
        self.assertEqual(titles(self.demo), ['First page'])
        self.assertIn(f'Next step: start working: ork start --instance "{self.demo}"', self.text)
        self.assertEqual(self.settings.read_bytes(), b'keep')


class ReplacedThenFirstTask(V32Case):
    """The old project moves as a whole (V39); then the wizard goes on to the end (V28)."""

    def test_task_and_running_project_after_a_replacement(self):
        self.assertEqual(self.orch_default('new-project', stdin=Keys(*LOCAL, '', '', *TASK, '')), 0, self.text)
        running = ProcessLock(self.instance / 'instance.lock')
        self.assertTrue(running.try_acquire())
        self.addCleanup(running.release)
        home.set_default_instance(self.system().settings, self.instance)
        self.clock.t += 1
        second = ('Second page', *TASK[1:])
        # name, replace it, folder on this computer, its place (it exists now), ..., create, leave it running
        keys = Keys('Demo', 'y', '2', '', *REST, '', '', '', *second, '')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertIn(f'ork stop --instance "{self.instance}"', self.text)
        [backup] = self.demo.glob('backup-*')
        self.assertEqual(titles(backup), ['First page'])
        self.assertEqual(titles(self.demo), ['Second page'])


class PushThatCannotBeChecked(RealGitCase):
    """V39 never says what it does not know; V28 always tells the reason git gave."""

    def test_the_reason_is_told_and_nothing_is_promised(self):
        pushed = []

        def run(argv, **kw):
            if 'push' in argv:
                pushed.append(argv)
            if pushed and Path(argv[0]).name.startswith('git'):
                return Result(128, '', 'fatal: Authentication failed for x')
            return super(PushThatCannotBeChecked, self).fake_run(argv, **kw)
        self.assertEqual(self.new('--name', 'Demo', '--github-url', str(self.bare), run=run), 1, self.text)
        self.assertIn('may or may not be there', self.text)
        self.assertIn('Access was denied', self.text)
        self.assertNotIn('did not answer in time', self.text)
        self.assertNotIn('Nothing was created.', self.text)


if __name__ == '__main__':
    unittest.main()
