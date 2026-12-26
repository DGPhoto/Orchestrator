"""Numbered text menu: ``ork`` with nothing after it, or ``ork menu``.

Only ``input()``/``print()`` style reading and writing: no curses, no extra packages.
Every choice reuses the simple commands of ``commands.py``; the input and output come
from ``commands.System`` so a whole session can be scripted in the tests.

Ctrl+C while a choice is running goes back to the menu (a request already sent is not
taken back, and the message says so); Ctrl+C at the menu prompt, choice 0 or the end of
the input closes the menu without an error.
"""
import argparse
import copy
import json
import re
import sys

from ..core.config import ConfigError, load_config
from ..core.plan import (AUTONOMY_IDS, AUTONOMY_LEVELS, DEFAULT_AUTONOMY, autonomy_role, level_approvals,
                         plan_hash, task_approvals, validate_plan)
from ..core.state import STEP_INTEGRATE
from ..core.util import write_json
from . import commands, updates
from .activity import short_command
from .commands import (Stop, _questions, _read, _when, computer_reason, engine_state, find_instance, identity,
                       one_line, others_running, plan_errors, project_name, settings_problem)

ITEMS = (  # (key, title, one-line explanation, method)
    ('1', 'Start', 'Start working in the background and open the activity window.', 'do_start'),
    ('2', 'Stop', 'Stop after the current work. Nothing is lost.', 'do_stop'),
    ('3', 'Status', 'Show what is happening right now.', 'do_status'),
    ('4', 'Questions and approvals', 'Answer the questions and give the approvals that are waiting for you.', 'do_questions'),
    ('5', 'Show log', 'Follow the activity. Press Ctrl+C to come back to this menu.', 'do_show_log'),
    ('6', 'New task', 'Describe a new piece of work, step by step, and add it to the plan.', 'do_new_task'),
    ('7', 'Project settings', 'Show the settings of this project and where to change them.', 'do_project'),
    ('8', 'New project', 'Create a new project.', 'do_new_project'),
    ('9', 'Check my computer (doctor)', 'Check that everything needed is installed and tell how to fix problems.', 'do_check'),
    ('0', 'Exit', 'Close this menu. Orkestrator keeps working in the background.', None),
)
STAGES = {'start': 'permission to start the work on this task',
          'integrate': 'permission to put the finished work into the project'}
NEW_TASK_REASON = 'New task added from the menu'
KEPT = {'github': 'GitHub (online)', 'gdrive': 'Google Drive', 'local': 'this computer'}
WHOLE_PROJECT = '*'
PATH_EXAMPLE = 'for example: src/ or docs/guide.md'


def numbers_text(count):
    """What to type to choose one of ``count`` things."""
    return 'Type 1' if count == 1 else f'Type a number from 1 to {count}'


def approval_name(ap):
    """How an approval is called on the screen: a name written in the plan by a person is shown, the one the
    engine gives to the approvals of the autonomy level says nothing to anybody (V48)."""
    name = 'Approval' if ap['id'] == AUTONOMY_IDS.get(ap['stage']) else f"Approval {ap['id']}"
    return f"{name} for task {ap['task']}"


def pick(text, count):
    """The number typed, from 1 to ``count``, or None. Never fails: digits such as a superscript two
    or thousands of digits are not a choice (V32, V4RC14-X08)."""
    if not (text.isascii() and text.isdigit() and len(text) <= 9):
        return None
    number = int(text)
    return number if 1 <= number <= count else None


# --- state read by the menu ---------------------------------------------------------------------

PLAN_CHANGES = ('plan-apply', 'scope-add', 'priority-set', 'task-suspend', 'task-reactivate')


def queued(instance):
    """Requests sent but not yet read by the engine (they stay in control/inbox until then)."""
    out = []
    for path in sorted((instance / 'control' / 'inbox').glob('*.json')):
        req = _read(path, {})
        if isinstance(req.get('args'), dict):
            out.append(req)
    return out


def open_questions(instance):
    return [q for q in _questions(instance) if q.get('status') == 'open']


def waiting_for_you(instance):
    """(questions, approvals) still to do, and (questions, approvals) already sent but not yet read."""
    requests = queued(instance)
    answered = {r['args'].get('question') for r in requests if r.get('cmd') == 'answer'}
    approved = {(r['args'].get('id'), r['args'].get('task'), r['args'].get('stage'))
                for r in requests if r.get('cmd') == 'approve'}
    questions, approvals = open_questions(instance), pending_approvals(instance)
    sent = ([q for q in questions if q.get('id') in answered],
            [ap for ap in approvals if (ap['id'], ap['task'], ap['stage']) in approved])
    todo = ([q for q in questions if q.get('id') not in answered],
            [ap for ap in approvals if (ap['id'], ap['task'], ap['stage']) not in approved])
    return todo, sent


def installed_plan(instance):
    """(plan, revision, sha) installed by the engine, or (None, None, None)."""
    plan = _read(instance / 'state' / 'plan' / 'current.json', {})
    meta = _read(instance / 'state' / 'service.json', {}).get('plan')
    if not plan.get('tasks') or not isinstance(meta, dict):
        return None, None, None
    return plan, meta.get('rev'), meta.get('sha')


def plan_approvals(instance):
    """(given, pending) approvals of the installed plan, for tasks that are not finished.

    An approval belongs to one plan revision (same key as the engine). Like the engine, the
    approval to integrate is pending only when the work is finished and ready to go in.
    """
    plan, rev, _ = installed_plan(instance)
    if plan is None:
        return [], []
    recorded = _read(instance / 'state' / 'approvals.json', {})
    project = _read(instance / 'project.json', {})  # tolerant: the engine checks everything again
    level, role = project.get('autonomy'), autonomy_role(project)
    given, pending = [], []
    for task in plan.get('tasks') or []:
        if not isinstance(task, dict) or task.get('status', 'approved') != 'approved':
            continue
        state = _read(instance / 'state' / 'tasks' / f"{task.get('id')}.json", {})
        if state.get('status') == 'DONE':
            continue
        # Same rule as the engine: explicit approvals of the plan, otherwise the autonomy level (V06).
        for ap in task_approvals(task, level, role, state):
            if not isinstance(ap, dict) or not ap.get('id'):
                continue
            stage = ap.get('stage', 'start')
            key = json.dumps([rev, task.get('id'), ap['id'], stage], separators=(',', ':'))
            item = {'id': ap['id'], 'task': task.get('id'), 'title': task.get('title') or '',
                    'stage': stage, 'role': ap.get('role') or '', 'rev': rev}
            if key in recorded:
                given.append(item)
            elif stage != 'integrate' or state.get('step') == STEP_INTEGRATE:
                pending.append(item)
    return given, pending


def pending_approvals(instance):
    return plan_approvals(instance)[1]


def plan_change_waiting(instance):
    return any(r.get('cmd') in PLAN_CHANGES for r in queued(instance))


def check_ready_for_new_task(instance):
    """Stop a plan change that would be refused later, or that would void an approval just given."""
    if plan_change_waiting(instance):
        raise Stop('An earlier change to the plan has not been read by Orkestrator yet. If Orkestrator is '
                   'stopped, start it (menu choice 1). Wait a moment, then add the new task.', 1)
    if any(r.get('cmd') == 'approve' for r in queued(instance)):
        raise Stop('An approval you gave has not been read by Orkestrator yet, and changing the plan now would '
                   'make it useless. If Orkestrator is stopped, start it (menu choice 1). Wait a moment, then '
                   'add the new task.', 1)


def check_approval(instance, ap):
    """Stop an approval that would count for a plan the person has not seen."""
    # The queue is read first: a change that has just left it is already in the installed plan.
    if plan_change_waiting(instance):
        raise Stop('A change to the plan has not been read by Orkestrator yet, so this approval would count for '
                   'a plan you have not seen. If Orkestrator is stopped, start it (menu choice 1). Wait a '
                   'moment, then open menu choice 4 again.', 1)
    if ap not in pending_approvals(instance):
        raise Stop('The plan or the task changed in the meantime, so nothing was sent. '
                   'Open menu choice 4 again to see what is waiting for you now.', 1)


def written_by_menu(instance, disk):
    """True if plan.json is a plan this menu sent earlier (even if refused later), not a manual edit."""
    sha = plan_hash(disk)
    for path in (instance / 'control' / 'processed').glob('*.json'):
        req = _read(path, {}).get('request')
        args = req.get('args') if isinstance(req, dict) else None
        if (isinstance(args, dict) and req.get('cmd') == 'plan-apply' and args.get('reason') == NEW_TASK_REASON
                and isinstance(args.get('plan'), dict) and plan_hash(args['plan']) == sha):
            return True
    return False


# --- new task helpers ---------------------------------------------------------------------------

def clean_paths(text):
    """Turn what the user typed into plan patterns. Returns (patterns, error message)."""
    entries = [x.strip() for x in re.split(r'[,;\n]', text or '') if x.strip()]
    if not entries:
        return [WHOLE_PROJECT], None
    out = []
    for entry in entries:
        path = entry.replace('\\', '/')
        while path.startswith('./'):
            path = path[2:]
        if (path.startswith(('/', '~')) or re.match(r'^[A-Za-z]:', path) or '..' in path.split('/')):
            return None, f'"{entry}" is outside the project. Write paths inside the project, {PATH_EXAMPLE}'
        path = path.rstrip('/')
        if not path:
            return None, f'"{entry}" is not a file or folder name. Write paths inside the project, {PATH_EXAMPLE}'
        if ':' in path:
            return None, f'"{entry}" contains ":", which cannot be used in a file name.'
        if path.startswith('.'):
            return None, (f'"{entry}" starts with a dot. Hidden files and folders (like .env) cannot be '
                          'given to a task.')
        patterns = [path] if any(c in path for c in '*?[') else [path, path + '/*']
        out += [p for p in patterns if p not in out]
    return out, None


def shown_paths(patterns):
    """The files of a task as the person typed them: without the ``path/*`` that ``clean_paths`` adds (V48)."""
    if patterns == [WHOLE_PROJECT]:
        return 'the whole project'
    return ', '.join(p for p in patterns if not (p.endswith('/*') and p[:-2] in patterns))


def next_task_id(plan):
    used = {str(t.get('id')).casefold() for t in plan.get('tasks') or [] if isinstance(t, dict)}
    n = len(used) + 1
    while f't{n:02d}' in used:
        n += 1
    return f'T{n:02d}'


def assistant_name(cfg, aid):
    """The program behind an assistant, by the name people know: "Claude (Claude Code)". The name used in
    project.json is added when a person chose it (V48)."""
    from .wizard import AGENTS
    command = (cfg.agents.get(aid) or {}).get('command') or ['']
    program = re.split(r'[\\/]', str(command[0]))[-1].lower()
    program = re.sub(r'\.(exe|cmd|bat)$', '', program)
    if program not in AGENTS:
        return str(aid)
    label = AGENTS[program]['label']
    return label if aid in (program, *(f'{program}-{role}' for role in ('author', 'coder', 'reviewer'))) else f'{label}, named "{aid}"'


def check_text(step):
    """An automatic check with the command it runs. The name is left out when it is the one of the wizard (V48)."""
    from .wizard import CHECK_NAME, SYNTAX_CHECK
    name, command = str(step.get('name') or CHECK_NAME), step.get('command') or []
    if SYNTAX_CHECK in command:
        shown = 'only that Python files have no syntax errors'
    else:
        shown = short_command(' '.join(map(str, command)) if isinstance(command, list) else str(command))
    return shown if name == CHECK_NAME else f'{name} ({shown})'


AUTONOMY_TEXT = {
    'autonomous': 'Asks you only when it is stuck or must decide something it cannot work out.',
    'balanced': 'Also asks your approval before each finished task goes into your project.',
    'supervised': 'Also asks your approval before it starts each task, and before it goes into your project.',
}


def autonomy_approvals(cfg, task):
    """Approvals written in a new task. None: the task gets the approvals of the autonomy level
    from the engine (V06), so a later change of the level still applies until the task starts."""
    return []


def autonomy_note(level):
    """One line for the new task summary: which approvals the autonomy level asks for."""
    stages = [ap['stage'] for ap in level_approvals(level)]
    if not stages:
        return None
    when = ' and '.join({'start': 'before it starts', 'integrate': 'before it goes into your project'}[s]
                        for s in stages)
    return f'Your approval is asked {when} (change this in menu choice 7).'


# --- the menu -----------------------------------------------------------------------------------

class Menu:
    def __init__(self, a, ctx):
        self.a = a
        self.ctx = ctx

    # input and output
    def say(self, text='', level=None):
        self.ctx.write(text, level)

    def read(self, prompt):
        """One line of input. EOFError at the end of the input."""
        ctx = self.ctx
        stdin = ctx.stdin
        if stdin is None or ctx.output_closed:  # nobody can answer a question that cannot be seen
            raise EOFError
        if stdin is sys.stdin and ctx.stdout is sys.stdout:
            return input(prompt).strip()
        ctx.write(prompt, end='')
        line = stdin.readline()
        if not line:
            ctx.write('')
            raise EOFError
        text = line.rstrip('\r\n').strip()
        try:
            typed = stdin.isatty()
        except (AttributeError, ValueError, OSError):
            typed = False
        if not typed:
            ctx.write(text)  # nobody typed it: show it, so a scripted session reads well
        return text

    def confirm(self, prompt, default=False):
        """Enter means ``default``. An unclear answer is never taken for a no: it is asked again (V28, V48)."""
        while True:
            answer = self.read(f'{prompt} Type y for yes, n for no [{"Y/n" if default else "n"}]: ').lower()
            if answer in ('y', 'yes') or (default and not answer):
                return True
            if not answer or answer in ('n', 'no'):
                self.say('Nothing was changed.')
                return False
            self.say('Type y for yes or n for no.', 'ERROR')

    def args(self, **values):
        return argparse.Namespace(instance=getattr(self.a, 'instance', None), **values)

    def project(self):
        return find_instance(self.a, self.ctx)

    # main loop
    def run(self):
        try:
            self.loop()
        except EOFError:
            pass  # no more input (closed window, end of a script): leave quietly
        self.say('Goodbye. Orkestrator keeps working in the background if it was started.')
        return 0

    def loop(self):
        while True:
            self.show()
            try:
                choice = self.read('Choose a number and press Enter: ')
            except KeyboardInterrupt:
                self.say('')
                return
            if choice == '0':
                return
            if not choice:
                continue  # Enter alone, for example "to go on" after a choice: only the menu again (V28, V4UX-13)
            item = next((i for i in ITEMS if i[0] == choice), None)
            if item is None:
                self.say(f'"{one_line(choice, 40)}" is not a choice. Type one of the numbers from 0 to 9, then press '
                         'Enter.', 'ERROR')
                continue
            self.say('')
            self.say(f'{item[1]}: {item[2]}')
            try:
                getattr(self, item[3])()
            except Stop as ex:
                hint = ' In this menu: choose 8.' if 'Create one with: ork new-project' in str(ex) else ''
                self.say(str(ex) + hint, 'ERROR')
            except KeyboardInterrupt:
                self.say('')
                self.say('Cancelled. Back to the menu.')
            except OSError as ex:
                where = f' File: {one_line(ex.filename)}.' if isinstance(ex.filename, str) else ''
                self.say(f'A file could not be read or written ({computer_reason(ex)}).{where} Check the '
                         'free disk space and the folder permissions (menu choice 9 helps), then try again.', 'ERROR')

    def show(self):
        self.say('')
        try:
            instance = self.project()
        except Stop:
            instance = None
        if instance is None:
            self.say('Orkestrator menu (no project found: choose 8 to create one)')
            count = ''
        else:
            self.say(f'Orkestrator menu - project: {project_name(instance)}')
            (questions, approvals), _ = waiting_for_you(instance)
            n = len(questions) + len(approvals)
            count = f' ({n})'
        for key, title, *_ in ITEMS:
            label = title + (count if key == '4' else '')
            self.say(f'  {key}) {label}', 'QUESTION' if key == '4' and count not in ('', ' (0)') else None)

    # choices
    def do_start(self):
        return commands.cmd_start(self.args(no_log_window=False, approve_plan=False), self.ctx)

    def do_stop(self):
        instance = self.project()
        if engine_state(instance, self.ctx) == 'stopped':
            others = others_running(instance, self.ctx)
            if not others:
                self.say('Orkestrator is not running.')
                return 0
            self.say(f'The project "{project_name(instance)}" is not running.')
            for other in others:
                if self.confirm(f'Another project, "{project_name(other)}", is still running. Stop it? Work in '
                                'progress finishes first; nothing is lost.'):
                    commands.cmd_stop(argparse.Namespace(instance=str(other), now=False, wait=600.0), self.ctx)
            return 0
        if not self.confirm('Stop Orkestrator? Work in progress finishes first; nothing is lost.'):
            return 0
        return commands.cmd_stop(self.args(now=False, wait=600.0), self.ctx)

    def do_status(self):
        return commands.cmd_status(self.args(), self.ctx)

    def do_show_log(self):
        return commands.cmd_log(self.args(lines=20, no_follow=False), self.ctx)

    def do_project(self):
        instance = self.project()
        self.say(f"Orkestrator's files for this project: {instance}")
        try:
            cfg = load_config(instance)
        except (ConfigError, OSError, ValueError, TypeError, KeyError, AttributeError) as ex:
            raise Stop(f'The project settings have a problem. {settings_problem(ex)} '
                       'Check your computer with menu choice 9.') from ex
        project = cfg.data.get('project') or {}
        self.say(f"Name: {project.get('name') or project.get('id') or instance.name}")
        words = commands.mode_words(instance)
        if words.get('shown'):      # V51
            self.say(f"Kind of work: {words['shown']}")
        roles = cfg.data.get('roles') or {}
        if roles.get('author'):
            self.say(f"AI assistant that writes the code: {assistant_name(cfg, roles['author'])}")
        if roles.get('reviewer'):
            self.say(f"AI assistant that checks the code: {assistant_name(cfg, roles['reviewer'])}")
        steps = [check_text(s) for s in cfg.data['validation']['steps'] if isinstance(s, dict)]
        self.say('Automatic checks: ' + ('; '.join(steps) or 'none'))
        storage = cfg.data.get('storage') or {}
        mode = storage.get('mode', 'github')
        self.say(f'Where the project is kept: {KEPT.get(mode, mode)}')
        if storage.get('project_dir'):
            self.say(f"Project folder (your program): {storage['project_dir']}")
        self.say(f"AI assistants writing code at the same time: {cfg.data['workers']['development']}")
        level = cfg.data.get('autonomy')
        self.say('How much Orkestrator asks you: '
                 + (f'{level}. {AUTONOMY_TEXT[level]}' if level in AUTONOMY_TEXT
                    else 'not set: only the approvals written in the plan.'))
        self.say(f'Default project file: {self.ctx.settings}')
        self.say(f"To change the other settings, edit {instance / 'project.json'}. They apply after the current task; "
                 'the activity log says if one needs a restart.')
        policy = updates.read_policy(self.ctx.engine)
        if policy:
            self.say('Automatic updates of Orkestrator (all projects): ' + updates.policy_text(policy))
        while True:
            choice = self.read('Type 1 to change how much Orkestrator asks you, '
                               + ('2 to change the automatic updates, ' if policy else '')
                               + 'or press Enter to go back: ')
            if not choice:
                return 0
            if choice == '1':
                return self.change_autonomy(instance, level)
            if choice == '2' and policy:
                return self.change_updates(policy)
            self.say(f'"{one_line(choice, 40)}" is not a choice here.', 'ERROR')

    def change_updates(self, policy):
        current = updates.choice_of(policy)
        auto, channel = updates.ask_updates(self, current)
        if (auto, channel) == current and not policy.damaged:
            self.say('Nothing was changed.')
            return 0
        return updates.cmd_settings(argparse.Namespace(auto_update='on' if auto else 'off', update_channel=channel),
                                    self.ctx)

    def ask_autonomy(self, current):
        choices = [(lvl, f'{lvl}: {AUTONOMY_TEXT[lvl]}') for lvl in AUTONOMY_LEVELS]
        return self.ask_choice('How much should Orkestrator ask you before going ahead?', choices,
                               current if current in AUTONOMY_LEVELS else DEFAULT_AUTONOMY)

    def change_autonomy(self, instance, current):
        level = self.ask_autonomy(current)
        if level == current:
            self.say('Nothing was changed.')
            return 0
        if not self.confirm(f'Change it to "{level}"? It applies to the tasks that have not started yet.'):
            return 0
        path = instance / 'project.json'
        try:
            raw = json.loads(path.read_bytes().decode('utf-8-sig'))
            if not isinstance(raw, dict):
                raise ValueError('not an object')
            raw['autonomy'] = level
            load_config(instance, json.dumps(raw).encode('utf-8'))  # the new file must stay valid
        except (ConfigError, ValueError, TypeError, KeyError, AttributeError, UnicodeError) as ex:
            raise Stop(f'The project settings have a problem. {settings_problem(ex)} '
                       'Check your computer with menu choice 9.') from ex
        write_json(path, raw)
        running = engine_state(instance, self.ctx) != 'stopped'
        self.say(f'Saved: "{level}". It applies to the tasks that have not started yet'
                 + ('; Orkestrator uses it as soon as the steps running now end.' if running
                    else '; Orkestrator uses it when it starts.'), 'OK')
        return 0

    def do_new_project(self):
        return commands.COMMANDS['new-project'](self.args(), self.ctx)

    def do_check(self):
        return commands.cmd_doctor(self.args(), self.ctx)

    # 4) questions and approvals
    def do_questions(self):
        while True:
            instance = self.project()
            (questions, approvals), (sent_q, sent_ap) = waiting_for_you(instance)
            for q in sent_q:
                self.say(f"Question {q.get('id')}: your answer was sent. Orkestrator reads it when it runs.")
            for ap in sent_ap:
                self.say(f"{approval_name(ap)}: sent. Orkestrator reads it when it runs.")
            if not questions and not approvals:
                self.say('Nothing else is waiting for you.' if sent_q or sent_ap
                         else 'Nothing is waiting for you: no questions and no approvals.', 'OK')
                return 0
            entries = [('question', q) for q in questions] + [('approval', ap) for ap in approvals]
            for n, (kind, item) in enumerate(entries, 1):
                self.say('')
                if kind == 'question':
                    self.show_question(n, item)
                else:
                    self.show_approval(n, item)
            self.say('')
            numbers = 'Type 1' if len(entries) == 1 else f'Choose a number from 1 to {len(entries)}'
            choice = self.read(f'{numbers} to reply, or press Enter to go back: ')
            if not choice:
                return 0
            number = pick(choice, len(entries))
            if number is None:
                self.say(f'"{one_line(choice, 40)}" is not in the list. {numbers_text(len(entries))}.', 'ERROR')
                continue
            kind, item = entries[number - 1]
            if kind == 'question':
                self.answer(item)
            else:
                self.approve(item)

    def show_question(self, n, q):
        about = f"task {q['task']}" if q.get('task') else 'the whole project'
        self.say(f"{n}) Question {q.get('id')} about {about} (asked {_when(q.get('created'), self.ctx)})", 'QUESTION')
        for line in str(q.get('problem') or '').splitlines() or ['']:
            self.say('   ' + line, 'QUESTION')
        if q.get('context'):
            for line in str(q['context']).splitlines():
                self.say('   ' + line)
        options = [str(x) for x in q.get('alternatives') or []]
        if options:
            self.say('   Options:', 'QUESTION')
            for i, option in enumerate(options, 1):
                self.say(f'     {i}. {option}', 'QUESTION')
        if q.get('recommendation'):
            self.say(f"   Suggested answer: {q['recommendation']}")

    def show_approval(self, n, ap):
        title = f' "{ap["title"]}"' if ap['title'] else ''
        what = STAGES.get(ap['stage'], f'approval for the step "{ap["stage"]}"')
        self.say(f'{n}) {approval_name(ap)}{title}', 'QUESTION')
        self.say(f'   You are asked for {what}.', 'QUESTION')
        if ap['role'] and not self.may_approve(ap['role']):
            self.say(f"   You cannot give it yourself: this project asks for a person with the role \"{ap['role']}\".")

    def may_approve(self, role):
        """False only if the person of this computer certainly does not have ``role``. Asks nothing."""
        try:
            cfg = load_config(self.project())
            return cfg.human_has_role(cfg.resolve_human(None, None), role)
        except (ConfigError, OSError, ValueError, TypeError, KeyError, AttributeError):
            return True  # not known: checked again when the approval is given

    def answer(self, q):
        options = [str(x) for x in q.get('alternatives') or []]
        hint = 'type an option number or write your answer' if options else 'write your answer'
        while True:
            text = self.read(f"Your answer to {q.get('id')} ({hint}; press Enter to go back): ")
            if not text:
                return 0
            if options and text.isdigit():
                number = pick(text, len(options))
                if number is None:
                    self.say(f'There is no option {one_line(text, 40)}. Choose '
                             f'{"1" if len(options) == 1 else f"from 1 to {len(options)}"}, '
                             'or write your answer in words.', 'ERROR')
                    continue
                text = options[number - 1]
            break
        self.say(f"Your answer to {q.get('id')}: {text}")
        if not self.confirm('Send this answer?'):
            return 0
        return commands.cmd_answer(self.args(question=q.get('id'), text=text, file=None), self.ctx)

    def approve(self, ap):
        instance = self.project()
        check_approval(instance, ap)
        what = STAGES.get(ap['stage'], f'the step "{ap["stage"]}"')
        if ap['role']:
            try:
                cfg = load_config(instance)
                who = identity(instance, None, ctx=self.ctx)
                allowed = cfg.human_has_role(who, ap['role'])
            except (ConfigError, OSError, ValueError, TypeError, KeyError, AttributeError):
                allowed = True  # the engine checks it again in any case
            if not allowed:
                raise Stop(f"Your identity \"{who}\" does not have the role \"{ap['role']}\" needed for this "
                           f"approval. Ask someone with that role, or add the role to \"{who}\" under "
                           f"governance.humans in {instance / 'project.json'}.", 1)
        if not self.confirm(f"Give {what} (task {ap['task']})?"):
            return 0
        check_approval(instance, ap)  # again: time passed while the person was reading
        return commands.request(
            self.ctx, instance, 'approve', {'id': ap['id'], 'note': '', 'task': ap['task'], 'stage': ap['stage']},
            None, 'Your approval was saved.', 'Your approval was saved. It will be used when Orkestrator starts.')

    # 6) new task
    def ask_text(self, prompt, empty_error):
        while True:
            text = self.read(prompt)
            if text:
                return text
            self.say(empty_error, 'ERROR')

    def ask_choice(self, what, choices, default):
        """Pick one of ``choices`` (list of (value, label)) by number; Enter keeps ``default``."""
        if len(choices) == 1:
            return choices[0][0]
        self.say(what if what.endswith(('?', ':')) else what + ':')
        for i, (value, label) in enumerate(choices, 1):
            self.say(f'  {i}) {label}' + (' (default)' if value == default else ''))
        while True:
            text = self.read(f'Choose a number from 1 to {len(choices)}, or press Enter for the default: ')
            if not text:
                return default
            number = pick(text, len(choices))
            if number is not None:
                return choices[number - 1][0]
            self.say(f'"{one_line(text, 40)}" is not in the list. Type a number from 1 to {len(choices)}.', 'ERROR')

    def do_new_task(self):
        instance = self.project()
        try:
            cfg = load_config(instance)
        except (ConfigError, OSError, ValueError, TypeError, KeyError, AttributeError) as ex:
            raise Stop(f'The project settings have a problem. {settings_problem(ex)} '
                       'Check your computer with menu choice 9.') from ex
        identity(instance, 'plan_approvers', ctx=self.ctx)  # clear message now, not after all the questions
        check_ready_for_new_task(instance)
        installed, rev, sha = installed_plan(instance)
        disk_path = instance / 'plan.json'
        disk = _read(disk_path, {})
        base = copy.deepcopy(installed if installed is not None else disk)
        if not isinstance(base.get('tasks'), list):
            base = {'schema_version': 1, 'tasks': []}
        base.setdefault('schema_version', 1)
        tasks = [t for t in base['tasks'] if isinstance(t, dict)]
        last = tasks[-1] if tasks else {}

        self.say('Answer a few questions. Press Ctrl+C at any time to cancel; nothing is saved until you confirm.')
        title = self.ask_text('Title (a few words, for example "Print the monthly report"): ',
                              'The title cannot be empty. Write a few words that name the task.')
        description = self.ask_text('What should be done? Describe it in plain words: ',
                                    'The description cannot be empty. Explain in one or two sentences what you need.')
        self.say('How will you know it is done? Write one point per line; press Enter on an empty line to finish.')
        criteria = []
        while True:
            line = self.read(f'  Point {len(criteria) + 1}: ')
            if line:
                criteria.append(line)
            elif criteria:
                break
            else:
                self.say('Write at least one point, for example "The report opens without errors".', 'ERROR')
        while True:
            text = self.read('Which files or folders may be changed? Separate them with commas '
                             f'({PATH_EXAMPLE}). Press Enter for the whole project: ')
            paths, error = clean_paths(text)
            if not error:
                break
            self.say(error, 'ERROR')
        priorities = [str(p) for p in base.get('priorities') or []] or ['P1', 'P2', 'P3']
        default_priority = priorities[-1] if len(priorities) < 3 else priorities[len(priorities) // 2]
        labels = [(p, p + (' (most urgent)' if i == 0 else ' (least urgent)' if i == len(priorities) - 1 else ''))
                  for i, p in enumerate(priorities)]
        priority = self.ask_choice('How urgent is it?', labels, default_priority)

        repos = cfg.data.get('repositories') or {}
        if not repos:
            raise Stop(f"The project has no code location configured. Check {instance / 'project.json'}.", 1)
        repo_default = last.get('repository') if last.get('repository') in repos else next(iter(repos))
        repository = self.ask_choice('Which part of the project?', [(r, r) for r in repos], repo_default)
        branches = list((repos[repository].get('integration_branches') or {}))
        if not branches:
            raise Stop(f'"{repository}" has no place configured where finished work goes. '
                       f"Check {instance / 'project.json'}.", 1)
        branch_default = (last.get('integration_branch') if last.get('repository') == repository
                          and last.get('integration_branch') in branches else branches[0])
        branch = self.ask_choice('Where should the finished work go?', [(b, b) for b in branches], branch_default)

        task = {'id': next_task_id(base), 'title': title, 'description': description, 'objective': description,
                'stream': last.get('stream') or 'main', 'priority': priority, 'repository': repository,
                'integration_branch': branch, 'allowed_paths': paths, 'acceptance_criteria': criteria}
        approvals = autonomy_approvals(cfg, task)
        if approvals:
            task['approval_required'] = approvals
        new = copy.deepcopy(base)
        new['tasks'] = list(new['tasks']) + [task]
        if 'priorities' not in new and priority not in ('P1', 'P2', 'P3'):
            new['priorities'] = priorities

        errors, _ = validate_plan(new, cfg, cfg.data['workers']['development'])
        if errors:
            raise Stop(f'The task was not saved. {plan_errors(errors)} Correct it, then add the task again.', 1)

        self.say('')
        self.say(f'New task {task["id"]}: {title}')
        self.say(f'  What: {description}')
        self.say('  Done when: ' + '; '.join(criteria))
        self.say('  May change: ' + shown_paths(paths))
        self.say(f'  Urgency: {priority}')
        note = None if approvals else autonomy_note(cfg.data.get('autonomy'))
        if note:
            self.say('  ' + note)
        while True:
            given = plan_approvals(instance)[0]
            names = ', '.join(approval_name(ap).removeprefix('Approval for ').removeprefix('Approval ') for ap in given)
            if given:
                self.say('  Note: approvals count only for the plan they were given for. After this change you '
                         f'will be asked again for: {names}.', 'WARN')
            if not self.confirm('Save this task?', default=True):
                return 0
            # Again: time passed while the person was typing.
            check_ready_for_new_task(instance)
            if installed_plan(instance)[2] != sha:
                raise Stop('The plan changed while you were answering, so the task was not added. '
                           'Choose 6 again to add it to the new plan.', 1)
            if plan_approvals(instance)[0] == given:
                break
            self.say('The approvals changed while you were answering. Please check again.', 'WARN')
        code = self.apply_plan(instance, new, task, installed, sha, disk, disk_path)
        if code == 0 and given:
            self.say(f'Remember to give these approvals again when menu choice 4 shows them: {names}.', 'WARN')
        return code

    def apply_plan(self, instance, new, task, installed, sha, disk, disk_path):
        running = engine_state(instance, self.ctx) != 'stopped'
        if installed is None:
            # No plan installed yet: plan.json is what the first start approves. If an engine
            # is starting right now it may already have read the file, so it also gets the request.
            write_json(disk_path, new)
            if running:
                commands.request(self.ctx, instance, 'plan-apply',
                                 {'plan': new, 'reason': NEW_TASK_REASON, 'expected_sha': None},
                                 'plan_approvers', f'Task {task["id"]} was added to the plan.',
                                 f'Task {task["id"]} was added to the plan.')
            else:
                self.say(f'Task {task["id"]} was added to the plan. It will be approved when you start '
                         'Orkestrator (ork start, or menu choice 1).', 'OK')
            return 0
        in_sync = not disk_path.exists() or (isinstance(disk, dict) and disk.get('tasks') is not None
                                              and (plan_hash(disk) == sha or written_by_menu(instance, disk)))
        code = commands.request(
            self.ctx, instance, 'plan-apply', {'plan': new, 'reason': NEW_TASK_REASON, 'expected_sha': sha},
            'plan_approvers', f'Task {task["id"]} was added to the plan.',
            f'Task {task["id"]} will be added to the plan when Orkestrator starts.')
        if code == 0 and in_sync:
            write_json(disk_path, new)  # keep plan.json equal to the installed plan
        if code == 0:
            self.say('See it with menu choice 3 (Status).')
        return code


def cmd_menu(a, ctx):
    return Menu(a, ctx).run()


def interactive(ctx):
    """True when a person is typing: both input and output are a terminal."""
    try:
        return bool(ctx.stdin is not None and ctx.stdin.isatty() and ctx.stdout.isatty())
    except (AttributeError, ValueError, OSError):
        return False


