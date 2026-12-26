"""V08: the two ways of the guides that meet work already online: a GitHub project created again (section 10) and the
backup copy of a version 3 project (section 14).

Real engine and real git on repositories in temporary folders, simulated assistants, injected clock. No network.
"""
import contextlib
import io
import json
import os
import re
import shlex
import shutil
import tarfile
import unittest
from unittest.mock import patch

from helpers import Env, agent, git  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys
from test_v27_guides import blocks
from test_v27_setup_steps import guide_sections
from test_v32_support import RealGitCase
from orchestrator import cli
from orchestrator.core.questions import OPEN
from orchestrator.core.service import Service
from orchestrator.core.util import FakeClock

NAME = 'My second project'
TASK = ('Say hello', 'Write hello', 'It says hello', '', '', '')


def flat(text):
    return ' '.join(text.split())


def without_disk_sync(case):
    """The files are temporary and no crash is simulated: waiting for the disk would only make the test slow."""
    sync = patch('os.fsync')
    sync.start()
    case.addCleanup(sync.stop)


def work_until(service, tid, status):
    """Engine cycles until ``tid`` has ``status``. The states of all tasks are the message of a failure."""
    for _ in range(25):
        service.tick()
        if (service.store.task(tid) or {}).get('status') == status:
            return
    raise AssertionError(f'{tid} is not {status}: {service.store.tasks()}')


class GitHubProjectAgain(RealGitCase):
    def setUp(self):
        super().setUp()
        without_disk_sync(self)
        self.scenario = self.root / 'scenario.json'
        for key, value in (('FAKE_SCENARIO', self.scenario), ('ORCH_KEY_DIR', self.root / 'keys')):
            before = os.environ.get(key)
            os.environ[key] = str(value)
            self.addCleanup(lambda k=key, b=before: os.environ.pop(k, None) if b is None else os.environ.update({k: b}))

    def work(self, pid, file, status):
        """Add one task with the menu and let the engine work until T01 has ``status``."""
        instance = self.engine_instances / pid
        path = instance / 'project.json'
        data = json.loads(path.read_text(encoding='utf-8'))
        data['agents'] = {aid: agent(name=aid) for aid in data['agents']}
        data['validation'] = {'steps': [{'name': 'check', 'command': ['git', '--version']}]}
        data.update(network={'retry_delays_seconds': []}, monitoring={'loop_seconds': 0, 'report_every_seconds': 0})
        path.write_text(json.dumps(data), encoding='utf-8')
        self.scenario.write_text(json.dumps({'code': [{'write': {file: file}, 'status': 'DONE'}],
                                             'review': [{'verdict': 'APPROVED'}]}), encoding='utf-8')
        (self.root / 'scenario.json.state').unlink(missing_ok=True)
        self.assertEqual(self.orch_default('menu', stdin=Keys('6', *TASK, 'y', '0')), 0, self.text)
        service = Service(instance, clock=FakeClock(), inline=True, echo=False)
        self.addCleanup(service.release)
        service.start('human')
        work_until(service, 'T01', status)
        return service

    def create(self, name, bare, *more):
        code = self.new('--name', name, '--storage', 'github', '--github-url', str(bare), '--autonomy', 'autonomous',
                        '--yes', *more)
        self.assertEqual(code, 0, self.text)

    def first_project(self):
        self.create(NAME, self.bare)
        self.work('my-second-project', 'first.txt', 'DONE').release()

    def test_a_new_repository_with_the_downloaded_files_works(self):
        """What the guides say: Download ZIP, another name, a new empty repository, the extracted folder."""
        self.first_project()
        archive = self.root / 'download.tar'
        self.git('--git-dir', str(self.bare), 'archive', '-o', str(archive), '--prefix=my-second-project-main/', 'main')
        with tarfile.open(archive) as f:
            names = f.getnames()
            for member in f.getmembers():
                if member.isfile():
                    target = self.root / member.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(f.extractfile(member).read())
        self.assertIn('my-second-project-main/first.txt', names)
        before, first = self.refs(), self.bare
        self.bare = self.root / 'second.git'
        self.git('init', '-q', '--bare', str(self.bare))
        self.create(f'{NAME} 2', self.bare, '--project-dir', str(self.root / 'my-second-project-main'), '--publish-files')
        self.work('my-second-project-2', 'second.txt', 'DONE')
        self.assertEqual(self.published(), ['README.md', 'first.txt', 'second.txt'])
        self.bare = first
        self.assertEqual(self.refs(), before, 'the old repository stays as it is')

    def test_the_same_repository_stops_the_first_task_and_the_guides_say_how_to_go_on(self):
        self.first_project()
        self.create(NAME, self.bare)
        service = self.work('my-second-project', 'second.txt', 'BLOCKED_HUMAN')
        [question] = service.questions.items(OPEN)
        self.assertEqual(self.orch_default('questions'), 0)
        shown = 'The online copy of the project already has a branch called orchestrator/t01'
        self.assertIn(shown, flat(self.text))
        for lang, found in guide_sections().items():
            self.assertIn(shown, flat(found['problems']), lang)
        # The way out of the guides: delete that branch on the page of the repository, then answer 1.
        self.git('--git-dir', str(self.bare), 'update-ref', '-d', 'refs/heads/orchestrator/t01')
        self.assertEqual(self.orch_default('answer', question['id'], '1'), 0, self.text)
        service.process_control()
        work_until(service, 'T01', 'DONE')
        self.assertEqual(self.published(), ['README.md', 'first.txt', 'second.txt'])


class BackupCopy(Env):
    """The backup was made before other work was merged online. This engine has the same check as version 3."""

    def plan(self):
        tasks = [self.task('T1', ['src/*']), self.task('T2', ['src/*'], deps=['T1'], status='suspended'),
                 self.task('T4', ['src/*'], deps=['T1'], status='suspended')]
        return {**super().plan(), 'tasks': tasks}

    def scene(self, name):
        self.set_scenario({'code': [{'write': {f'src/{name}.txt': name}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})

    def setUp(self):
        super().setUp()
        without_disk_sync(self)
        service = self.service()
        work_until(service, 'T1', 'DONE')
        self.assertTrue(self.control(service, 'task-reactivate', task='T2', reason='go')['ok'])
        service.release()
        backup = self.root / 'backup'
        shutil.copytree(self.instance, backup, symlinks=True)
        self.scene('two')
        service = self.service()
        work_until(service, 'T2', 'DONE')
        service.release()
        self.instance.rename(self.root / 'used')
        backup.rename(self.instance)
        self.scene('four')

    def test_without_the_two_commands_the_project_stops(self):
        service = self.service()
        self.run_ticks(service, 4)
        self.assertEqual(list(service.svc['quarantined']), ['app:dev'])
        self.assertTrue(self.control(service, 'integration-accept', repo='app', branch='dev')['ok'])
        work_until(service, 'T2', 'BLOCKED_HUMAN')
        [question] = service.questions.items(OPEN)
        self.assertIn('work/t2', question['problem'])       # its branch is online already

    def test_the_commands_of_the_guides_before_the_start(self):
        typed = {}
        for lang, found in guide_sections().items():
            back = re.split(r'^### (?:Go back|Tornare).*$', found['earlier-version'], flags=re.M)[1]
            typed[lang] = [x for kind, body in blocks(back) if kind == 'sh' for x in body.splitlines()
                           if ' task suspend ' in x or ' integration accept ' in x]
        self.assertEqual(typed['en'], typed['it'])
        self.assertEqual(len(typed['en']), 2, typed)
        for line in typed['en']:
            for name, value in (('FOLDER', self.instance.as_posix()), ('NAME', 'op'), ('TASK', 'T2'),
                                ('REPOSITORY', 'app'), ('BRANCH', 'dev')):
                line = re.sub(rf'\b{name}\b', value, line)
            args = shlex.split(line)
            self.assertEqual(args[:3], ['python3', '-m', 'orchestrator'])
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(args[3:]), 0, line)
        service = self.service()
        self.run_ticks(service, 4)
        self.assertEqual(service.svc.get('quarantined') or {}, {})
        self.assertEqual(service.questions.items(OPEN), [])
        self.assertTrue(self.control(service, 'task-reactivate', task='T4', reason='go')['ok'])
        work_until(service, 'T4', 'DONE')
        files = git(self.root, '--git-dir', str(self.remote), 'ls-tree', '-r', '--name-only', 'dev').splitlines()
        self.assertLessEqual({'src/a.txt', 'src/two.txt', 'src/four.txt'}, set(files))


class Words(unittest.TestCase):
    def test_the_guides_ask_for_a_new_repository(self):
        wanted = {'en': ('**Download ZIP**', '**another name**', '**new, empty** repository', 'Do not use the old repository'),
                  'it': ('**Download ZIP**', '**un altro nome**', 'repository **nuovo e vuoto**',
                         'Non usare il vecchio repository')}
        for lang, found in guide_sections().items():
            body = flat(found['problems'])
            for text in wanted[lang]:
                self.assertIn(text, body, lang)
            self.assertNotRegex(body, r'paste the address of the same repository|indirizzo dello stesso repository', lang)

    def test_the_guides_say_when_the_backup_is_not_enough(self):
        wanted = {'en': ('quarantena', 'keeps waiting', 'go on with version 4'),
                  'it': ('quarantena', 'resta in attesa', 'continua con la versione 4')}
        for lang, found in guide_sections().items():
            for text in wanted[lang]:
                self.assertIn(text, flat(found['earlier-version']), lang)


if __name__ == '__main__':
    unittest.main()
