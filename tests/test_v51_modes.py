"""V51: modes. Coding gives the prompts of the earlier versions; Writing and the modes of a person are checked before
use; a project keeps the version it accepted; the engine and its safety rules do not depend on the mode."""
import copy
import hashlib
import json
import shutil
import threading
from pathlib import Path
from unittest.mock import patch

from helpers import ROOT, Env, read_json, write_json  # noqa: I001  (sets up the test environment first)
from test_v04_menu import Keys
from test_v06_wizard import WizardCase
from orchestrator.core import modes
from orchestrator.core.config import ConfigError, load_config
from orchestrator.core.eventlog import read_events
from orchestrator.core.pipeline import DEFAULT_CODER_TEMPLATE, DEFAULT_REVIEWER_TEMPLATE, render
from orchestrator.core.plan import plan_hash, validate_plan
from orchestrator.core.service import Job
from orchestrator.core.state import DONE
from orchestrator.ui import commands, wizard

CODING_1_0 = {'name': 'coding', 'version': '1.0'}
CODING_1_1 = {'name': 'coding', 'version': '1.1'}
WRITING = {'name': 'writing', 'version': '1.0'}
MINE = {'name': 'my-writing', 'version': '1.0'}
# SHA-256 of the instructions in 4.0.0-rc1, taken before the modes existed: engine (1.0) and project wizard (1.1).
RC1 = {'1.0': {'author': '0fac22c4f833d5265a76fc2858e2824277e4ef9abf8510b2eef795ef90928805',
               'reviewer': '4d1a9559f26ea2c73134d166f7d9d53a8cb0306bbe89d72b452bb334a98e92aa'},
       '1.1': {'author': '76a10e05d9f137529cd1befcfe7c43a5c1a3d9c33a4b12af66da3231decaf4a4',
               'reviewer': '4c857c777674408a3b2be75df5705ccb47124704b5b2923b4ed0e7e3b3bedd5c'}}


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class ModeEnv(Env):
    def setUp(self):
        super().setUp()
        self.installation = self.root / 'installation' / 'modes'
        patcher = patch.object(modes, 'INSTALLATION', self.installation)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = self.instance / 'project.json'

    def copy_mode(self, place=None, source='writing-1.0', folder='mine', name='my-writing', **changes):
        """A copy of an included mode, changed as a person would do."""
        target = (place or self.instance / 'modes') / folder
        shutil.copytree(modes.INCLUDED / source, target)
        data = read_json(target / 'mode.json')
        data.update(name=name, **changes)
        write_json(target / 'mode.json', data)
        return target

    def use(self, mode=None, change=None):
        data = self.project()
        if mode:
            data['mode'] = mode
        if change:
            change(data)
        write_json(self.path, data)

    def own_files(self, data):
        """The instructions of a project made with the wizard of rc1."""
        folder = self.instance / 'templates'
        folder.mkdir(exist_ok=True)
        (folder / 'author.md').write_text(wizard.CODER_TEMPLATE, encoding='utf-8')
        (folder / 'reviewer.md').write_text(wizard.REVIEWER_TEMPLATE, encoding='utf-8')
        data['agents']['alpha']['instructions'] = {'code': 'templates/author.md'}
        data['agents']['beta']['instructions'] = {'review': 'templates/reviewer.md'}

    def events(self, name):
        return [e for e in read_events(self.instance / 'logs') if e['event'] == name]

    def problem(self, value=MINE):
        with self.assertRaises(modes.ModeProblem) as ctx:
            modes.find(value, self.instance)
        return str(ctx.exception)


class Coding(ModeEnv):
    def prompts_for(self, mode, change=None):
        """Complete prompts and fingerprint for the same task and the same state."""
        self.use(mode, change)
        svc = self.service()
        task = svc.task('T1')
        t = {'id': 'T1', 'base': 'b' * 40, 'candidate': 'c' * 40, 'agent_status': 'DONE', 'report': 'earlier review',
             'validation': [{'name': 'check', 'exit': 1, 'tail': 'failed line'}],
             'decisions': [{'question': 'Q', 'answer': 'A', 'by': 'op', 'at': 'now'}],
             'coder_report': {'sha': 'c' * 40, 'text': 'my report'}}
        p = svc.pipeline
        author = render(p.template(svc.config.agents['alpha'], 'code', DEFAULT_CODER_TEMPLATE),
                        p.values(task, t, {'notices': 'a notice'}))
        out = (author, p.review_prompt(task, t, svc.config.agents['beta']), p.mandate(task))
        svc.release()
        return out

    def test_the_texts_are_the_ones_of_rc1(self):
        for version, expected in RC1.items():
            mode = modes.load(modes.INCLUDED / f'coding-{version}')
            for role, sha in expected.items():
                self.assertEqual(digest(mode.texts[role]), sha, (version, role))
                self.assertEqual(mode.template(role, 'codex'), mode.texts[role], 'nothing is added')
        self.assertEqual(digest(DEFAULT_CODER_TEMPLATE), RC1['1.0']['author'])
        self.assertEqual(digest(DEFAULT_REVIEWER_TEMPLATE), RC1['1.0']['reviewer'])
        self.assertEqual(digest(wizard.CODER_TEMPLATE), RC1['1.1']['author'])
        self.assertEqual(digest(wizard.REVIEWER_TEMPLATE), RC1['1.1']['reviewer'])

    def test_same_prompts_without_a_mode_and_with_coding(self):
        engine = self.prompts_for(None)
        self.assertIn("Sei l'agente sviluppatore", engine[0])
        self.assertIn('a notice', engine[0])
        self.assertEqual(self.prompts_for(CODING_1_0), engine)
        project = self.prompts_for(None, self.own_files)
        self.assertIn('You are the developer', project[0])
        self.assertEqual(self.prompts_for(CODING_1_1, self.own_files), project)
        self.assertEqual(self.prompts_for(CODING_1_1), project, 'also without the files')

    def test_instructions_changed_by_the_person_are_kept(self):
        def change(data):
            self.own_files(data)
            (self.instance / 'templates' / 'author.md').write_text('MY OWN {{title}}', encoding='utf-8')
        self.assertEqual(self.prompts_for(CODING_1_1, change)[0], 'MY OWN Task T1')
        self.assertIn('follows the instructions of the project', self.events('mode_note')[0]['message'])

    def test_coding_is_the_first_and_newest_is_proposed(self):
        found, problems = modes.available(self.instance)
        self.assertEqual(([m.label for m in found], problems), (['Coding 1.1', 'Writing 1.0'], []))


class Writing(ModeEnv):
    def test_from_the_start_to_the_end(self):
        self.use(WRITING)
        svc = self.service()
        self.run_ticks(svc, 10)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], DONE)
        self.assertEqual([r['name'] for r in t['validation']], ['check'], 'the checks are the ones of the project')
        [author], [reviewer] = self.prompts('code'), self.prompts('review')
        self.assertIn('You are the writer of the project Demo generica', author)
        self.assertIn('You are the copy editor', reviewer)
        for text in ('src/*', modes.AUTHOR_RULES, 'STATUS: DONE', 'Mandato T1', 'test verdi'):
            self.assertIn(text, author)
        for text in (t['candidate'], modes.REVIEWER_RULES, 'CHANGES REQUIRED', '"verdict"'):
            self.assertIn(text, reviewer)
        for prompt in (author, reviewer):
            self.assertNotRegex(prompt, r'\{\{|(?i:\bcode\b|unit test|change a test)')
        svc.log.flush()
        activity = (self.instance / 'logs' / 'activity.log').read_text(encoding='utf-8')
        self.assertIn('Chapter T1 finished and merged.', activity)
        self.assertNotIn('Task T1', activity)

    def test_words_in_the_status(self):
        self.use(WRITING)
        self.service().save_svc()
        words = commands.mode_words(self.instance)
        self.assertEqual((words['tasks'], words['shown']),
                         ('chapters', 'Writing 1.0 (author: writer, reviewer: copy editor)'))
        log = self.instance / 'logs' / 'activity.log'
        with open(log, 'a', encoding='utf-8') as f:
            f.write('2026-01-01 10:00:00 +00:00  ERROR     Chapter T1 — This step failed.\n')
        self.assertIn('Chapter T1', commands.last_error(self.instance))
        write_json(self.instance / 'state' / 'tasks' / 'T1.json', {'id': 'T1', 'status': 'DONE'})
        self.assertIsNone(commands.last_error(self.instance), 'the error of a finished chapter is over')


class Checked(ModeEnv):
    def edit(self, folder, change):
        data = read_json(folder / 'mode.json')
        change(data)
        write_json(folder / 'mode.json', data)

    def test_a_copy_is_used(self):
        for place in (self.instance / 'modes', self.installation):
            folder = self.copy_mode(place)
            self.assertEqual(modes.find(MINE, self.instance).source, folder)
            shutil.rmtree(folder)

    def test_everything_wrong_is_said_at_once(self):
        folder = self.copy_mode()

        def change(data):
            del data['roles']['reviewer']
            data['validation'] = ['true']
            data['roles']['author']['instructions'] = 'writer.md'
        self.edit(folder, change)
        text = self.problem()
        for part in ('the role "reviewer" is missing', '"validation" is not part of a mode',
                     'author: the file writer.md is missing', str(folder)):
            self.assertIn(part, text)

    def test_single_problems(self):
        def role(**values):
            return lambda d: d['roles']['author'].update(values)
        cases = [
            (lambda d: d.update(steps=['develop']), '"steps" is not part of a mode'),
            (lambda d: d['roles'].update(tester={}), '"tester" is not part of a mode'),
            (lambda d: d.update(roles=[]), '"roles" is missing'),
            (lambda d: d.update(format=2), '"format" must be 1'),
            (lambda d: d.pop('description'), '"description" is missing'),
            (lambda d: d.update(words={'task': 'a\nb'}), 'must be a short word'),
            (role(instructions='../secret.md'), 'must be the name of a text file in the same folder'),
            (role(instructions=['x']), 'must be the name of a text file in the same folder'),
            (role(allowed_paths=['*']), '"allowed_paths" is not part of a mode'),
            (role(skills={'other': {}}), '"other" is not part of a mode. Allowed here: claude, codex'),
            (role(skills={'claude': {'mcp': ['https://x?key=1']}}), 'must be a list of names'),
            (role(skills={'claude': {'skills': ['{{title}}']}}), 'must be a list of names'),
        ]
        for change, expected in cases:
            with self.subTest(expected):
                folder = self.copy_mode()
                self.edit(folder, change)
                self.assertIn(expected, self.problem())
                shutil.rmtree(folder)

    def test_files_that_cannot_be_read(self):
        for content, expected in ((b'Write {{titel}}', '{{titel}} is not a known placeholder for the author. '
                                                       'Did you mean {{title}}?'),
                                  (b'{{ title }}', 'Did you mean {{title}}?'),
                                  (b'{{author_report}}', 'is not a known placeholder for the author'),
                                  (b' \n', 'author.md is empty'), (b'caff\xe8', 'not saved as UTF-8'),
                                  (b'x' * (modes.MAX_BYTES + 1), 'too long')):
            with self.subTest(expected):
                folder = self.copy_mode()
                (folder / 'author.md').write_bytes(content)
                self.assertIn(expected, self.problem())
                shutil.rmtree(folder)
        folder = self.copy_mode()
        (folder / 'mode.json').write_text('{"name": "my-writing",\n"version" "1.0"}', encoding='utf-8')
        text = self.problem()
        self.assertIn('was not found', text)
        self.assertIn('mode.json is not written correctly (line 2)', text)

    def test_windows_text_files(self):
        folder = self.copy_mode()
        (folder / 'author.md').write_bytes(b'\xef\xbb\xbfWrite.\r\nWell.\r\n')
        self.assertEqual(modes.find(MINE, self.instance).texts['author'], 'Write.\nWell.\n')

    def test_names_and_versions(self):
        self.assertIn('Versions found: 1.0', self.problem({'name': 'writing', 'version': '9.0'}))
        for value in ('coding', {'name': 'coding'}, {'name': '../x', 'version': '1.0'}, {'name': 'coding', 'version': 1}):
            self.assertIn('must have a name and a version', self.problem(value))
        first = self.copy_mode()
        self.copy_mode(folder='second')
        self.assertIn('Two folders have the mode', self.problem())
        shutil.rmtree(first)
        shutil.rmtree(self.instance / 'modes' / 'second')
        self.copy_mode(name='coding', version='7.0')
        self.assertIn('belongs to a mode of Orkestrator', self.problem({'name': 'coding', 'version': '7.0'}))

    def test_placeholders_are_the_ones_the_engine_fills_in(self):
        svc = self.service()
        values = set(svc.pipeline.values(svc.task('T1'), {}))
        self.assertEqual(values, modes.COMMON)

    def test_the_rules_cannot_be_removed(self):
        folder = self.copy_mode()
        for name in ('author.md', 'reviewer.md'):
            (folder / name).write_text('Do as you like.', encoding='utf-8')
        self.use(MINE)
        self.set_scenario({'code': [{'write': {'src/a.txt': 'A', 'outside.txt': 'X'}, 'status': 'DONE'}],
                           'review': [{'verdict': 'APPROVED'}]})
        svc = self.service()
        self.run_ticks(svc, 10)
        self.assertEqual(self.tstate(svc, 'T1')['status'], DONE)
        for text in ('Do as you like.', 'only these files and folders: src/*', modes.AUTHOR_RULES, 'STATUS: STOP', 'Mandato T1'):
            self.assertIn(text, self.prompts('code')[0])
        for text in ('Do as you like.', modes.REVIEWER_RULES, 'git diff', '"verdict"', 'Mandato T1'):
            self.assertIn(text, self.prompts('review')[0])
        self.assertTrue(self.events('discarded') or self.tstate(svc, 'T1')['discarded'], 'the file outside was undone')

    def test_skills_for_each_assistant(self):
        folder = self.copy_mode()
        self.edit(folder, lambda d: d['roles']['author'].update(skills={
            'claude': {'skills': ['proofreading'], 'mcp': ['dictionary']}, 'codex': {'mcp': ['library']}}))
        mode = modes.find(MINE, self.instance)
        self.assertTrue(mode.template('author', 'claude-code').endswith('Skills: proofreading\nMCP servers: dictionary\n'))
        codex = mode.template('author', 'codex')
        self.assertIn('MCP servers: library', codex)
        self.assertNotIn('proofreading', codex)
        self.assertNotIn(modes.SKILLS_INTRO, mode.template('author', 'command') + mode.template('reviewer', 'codex'))


class Refused(ModeEnv):
    def test_settings_and_plan(self):
        folder = self.copy_mode()
        (folder / 'reviewer.md').unlink()
        self.use(MINE)
        with self.assertRaises(ConfigError) as ctx:
            load_config(self.instance)
        self.assertEqual(ctx.exception.fields, ['mode'])
        shown = commands.settings_problem(ctx.exception)
        self.assertIn('reviewer: the file reviewer.md is missing', shown)
        with self.assertRaises(ConfigError):
            self.service()
        self.assertFalse((self.instance / 'state' / 'modes').exists())
        self.use()
        plan = {**self.plan(), 'mode': MINE}
        errors, _ = validate_plan(plan, load_config(self.instance))
        self.assertEqual(len(errors), 1)
        self.assertIn('reviewer: the file reviewer.md is missing', commands.plan_errors(errors))

    def test_while_the_engine_runs_and_corrected_without_touching_the_settings(self):
        svc = self.service()
        self.use(MINE)
        with patch.object(svc, 'dispatch'):
            self.run_ticks(svc, 3)
            self.assertIsNone(svc.mode)
            [event] = self.events('config_reload_rejected')
            self.assertIn('The mode "my-writing" version 1.0 was not found', event['data']['summary'])
            self.copy_mode()
            svc.tick()
        self.assertEqual(svc.mode.name, 'my-writing')

    def test_schemas(self):
        for name in ('plan', 'project'):
            schema = read_json(ROOT / 'schemas' / f'{name}.schema.json')['properties']['mode']
            self.assertEqual(schema['required'], ['name', 'version'])


class Pinned(ModeEnv):
    def notes(self):
        return [e['message'] for e in self.events('mode_note')]

    def test_changes_wait_for_the_operator(self):
        folder = self.copy_mode()
        self.use(MINE)
        svc = self.service()
        before = svc.pipeline.mandate(svc.task('T1'))
        svc.release()
        (folder / 'author.md').write_text('Another text.', encoding='utf-8')
        newer = self.copy_mode(folder='newer', version='1.1')
        (newer / 'author.md').write_text('Text of 1.1.', encoding='utf-8')
        svc = self.service(approve=False)
        self.assertEqual(svc.pipeline.mandate(svc.task('T1')), before)
        self.assertIn('changed after this project started to use it', self.notes()[0])
        self.assertIn('A newer version of the mode Writing is available: 1.1', self.notes()[1])
        svc.release()
        shutil.rmtree(folder)
        svc = self.service(approve=False)
        self.assertEqual(svc.pipeline.mandate(svc.task('T1')), before, 'the folder is not needed any more')
        self.use({**MINE, 'version': '1.1'})    # the person accepts it
        with patch.object(svc, 'dispatch'):
            svc.tick()
        self.assertIn('Text of 1.1.', svc.mode.template('author'))
        self.assertNotEqual(svc.pipeline.mandate(svc.task('T1')), before)

    def test_damaged_copy(self):
        self.use(WRITING)
        self.service().release()
        path = self.instance / 'state' / 'modes' / 'writing-1.0.json'
        saved = read_json(path)
        saved['texts']['author'] = 'changed'
        for content in (json.dumps(saved), '{', '[]'):
            path.write_text(content, encoding='utf-8')
            self.assertIn('is damaged', self.problem(WRITING))

    def test_the_plan_chooses(self):
        self.use(CODING_1_1)
        plan = {**self.plan(), 'mode': WRITING}
        write_json(self.instance / 'plan.json', plan)
        svc = self.service()
        self.assertEqual(svc.mode.name, 'writing')
        self.assertTrue((self.instance / 'state' / 'modes' / 'writing-1.0.json').is_file())
        svc.release()
        svc = self.service(approve=False)
        self.assertEqual(svc.mode.name, 'writing')

    def test_plan_with_another_mode_waits_for_the_running_step(self):
        svc = self.service()
        svc.tick()
        plan = {**copy.deepcopy(svc.plan), 'mode': WRITING}
        svc.jobs = {'T1': Job('T1', 'review', svc.task('T1'), {}, 0, threading.Event())}
        args = {'plan': plan, 'reason': 'writing', 'expected_sha': plan_hash(svc.plan)}
        self.assertTrue(svc.cmd_plan_change('op', 'plan-apply', args).get('deferred'))
        self.assertIsNone(svc.mode)
        svc.jobs = {}
        t = self.tstate(svc, 'T1')
        t['protocol_recovery'] = {'mandate': svc.pipeline.mandate(svc.task('T1'))}
        svc.save_task(t)
        self.assertTrue(svc.cmd_plan_change('op', 'plan-apply', args)['ok'])
        self.assertEqual(svc.mode.name, 'writing')
        self.assertNotIn('protocol_recovery', self.tstate(svc, 'T1'), 'the reply was for the earlier instructions')


class Resume(ModeEnv):
    def half_way(self, mode):
        self.use(mode)
        svc = self.service()
        self.run_ticks(svc, 2)
        svc.reap()
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['step'], 'review')
        svc.shutdown()
        return t

    def end(self):
        svc = self.service(approve=False)
        self.run_ticks(svc, 8)
        t = self.tstate(svc, 'T1')
        self.assertEqual(t['status'], DONE)
        return t, len(self.prompts('code')), len(self.prompts('review'))

    def test_half_way_through_the_review(self):
        folder = self.copy_mode()
        before = self.half_way(MINE)
        shutil.rmtree(folder)
        t, code, review = self.end()
        self.assertEqual((t['candidate'], code, review), (before['candidate'], 1, 1))
        self.assertIn('You are the copy editor', self.prompts('review')[0])

    def test_a_project_of_rc1_that_chooses_coding(self):
        before = self.half_way(None)
        self.use(CODING_1_0)
        t, code, review = self.end()
        self.assertEqual((t['candidate'], t['gate_mandate'], code, review),
                         (before['candidate'], before['validation_mandate'], 1, 1))

    def test_another_mode_means_new_checks(self):
        self.half_way(CODING_1_0)
        self.use(WRITING)
        _, code, review = self.end()
        self.assertEqual((code, review), (2, 1), 'the writer looks at the work of the coder before the review')
        self.assertIn('You are the writer', self.prompts('code')[1])


class NewProject(WizardCase):
    ARGS = ('--name', 'My app', '--storage', 'local', '--yes')

    def setUp(self):
        super().setUp()
        self.installation = self.root / 'installation' / 'modes'
        patcher = patch.object(modes, 'INSTALLATION', self.installation)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_coding_is_the_default(self):
        self.assertEqual(self.new(*self.ARGS), 0, self.text)
        cfg = self.assert_complete(self.engine_instances / 'my-app')
        self.assertEqual(cfg.data['mode'], CODING_1_1)
        self.assertIn('Kind of work: Coding 1.1\n', self.text)

    def test_option(self):
        self.assertEqual(self.new(*self.ARGS, '--mode', 'writing'), 0, self.text)
        cfg = self.project()
        self.assertEqual(cfg.mode.label, 'Writing 1.0')
        self.assertFalse((self.engine_instances / 'my-app' / 'templates').exists())
        self.assertEqual([a['instructions'] for a in cfg.agents.values()], [{}, {}])
        self.assertEqual(self.new('--name', 'Other', *self.ARGS[2:], '--mode', 'poems'), 2)
        self.assertIn('Choose one of: coding, writing', self.text)
        self.assertFalse((self.engine_instances / 'other').exists())

    def test_last_question(self):
        keys = Keys('My app', '2', '', 'y', '', '', '', '', '', 'mode', '2', 'y')
        self.assertEqual(self.orch_default('new-project', stdin=keys), 0, self.text)
        self.assertEqual(self.project().data['mode'], WRITING)
        self.assertIn('type mode at the next question', self.text)
        self.assertIn('Kind of work: Writing 1.0 (author: writer, reviewer: copy editor)', self.text)

    def test_modes_of_the_installation(self):
        for folder, name in (('good', 'my-writing'), ('bad', 'broken')):
            shutil.copytree(modes.INCLUDED / 'writing-1.0', self.installation / folder)
            data = read_json(self.installation / folder / 'mode.json')
            write_json(self.installation / folder / 'mode.json', {**data, 'name': name})
        Path(self.installation / 'bad' / 'author.md').unlink()
        self.assertEqual(self.new(*self.ARGS, '--mode', 'my-writing'), 0, self.text)
        self.assertEqual(self.project().mode.name, 'my-writing')
        self.assertIn('author: the file author.md is missing', self.text)
        self.assertEqual(self.new('--name', 'Other', *self.ARGS[2:], '--mode', 'broken'), 2)
