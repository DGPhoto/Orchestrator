"""Registro delle domande agli esseri umani: questions.json (strutturato) e QUESTIONS.md (leggibile).

Una domanda blocca soltanto il task interessato. Le domande identiche aperte per lo stesso task
non si duplicano; le risposte si registrano mentre il servizio è in esecuzione.

V29: the engine describes a problem with a ``topic`` of the catalogue below. The person reads plain
English: what happened, why a decision is needed, numbered choices and a suggestion. The engine's own
text (any language) is kept under "Details" in ``context`` and, complete, in ``technical``.
"""
import hashlib
import re
from pathlib import PureWindowsPath
from typing import NamedTuple

from .util import iso, read_json, write_json, write_text_atomic

OPEN, ANSWERED, WITHDRAWN = 'open', 'answered', 'withdrawn'

# What the engine does with a choice. An answer in the person's own words works like RETRY.
RETRY = 'retry'      # try the same step again; the answer is given to the AI
REWORK = 'rework'    # back to the development step, then checks and review again
PAUSE = 'pause'      # as RETRY, but all work is paused until `ork resume`
LIFT = 'lift'        # quarantined branch: check it again
ACCEPT = 'accept'    # quarantined branch: its present content is right
CHECK = 'check'      # earlier process: look again now
HOLD = 'hold'        # only this task stops, until its new question is answered (V23)
RESTART = 'restart'  # start the task again from the present project; the old work stays as a reference (V23)

PAUSE_ALL = ('Pause all work. This is tried again when you continue with: ork resume', PAUSE)
AGAIN = ('Try again.', RETRY)
START_AGAIN = ('Discard this work and do the task again, from the present version of the project. '
               'The AI can still read the old work.', RESTART)
DO_AGAIN = ('Send the task back to the AI, then check and review it again.', REWORK)
ON_HOLD = 'This task is on hold until you answer. Its work so far is saved, and other tasks continue.'


class Topic(NamedTuple):
    what: str            # one line, also shown in the log window
    why: str
    choices: tuple       # ((label, action), ...)
    suggestion: str


TOPICS = {
    # --- decisions asked by the AI assistants
    'agent_stop': Topic(
        'The AI working on this task needs a decision from you.', ON_HOLD,
        (('Go on with the solution you think is best.', RETRY), PAUSE_ALL),
        'Choose the option that suits your project, or answer in your own words.'),
    'reviewer_stop': Topic(
        'The AI reviewer asked to stop this task.',
        'The reviewer found something that a person should look at first (see Details). ' + ON_HOLD,
        (('Let the AI correct the work, following the remarks of the reviewer.', RETRY), PAUSE_ALL),
        'Read the remarks of the reviewer, then choose 1 or write your own instructions.'),
    'review_loop': Topic(
        'The AI reviewer has refused the work on this task {n} times in a row.',
        'More rounds use your AI subscription and may not help without new instructions. ' + ON_HOLD,
        (('Let the AI try more corrections.', RETRY), PAUSE_ALL),
        'Read the last remarks in Details. Choose 1, or write instructions that make the task clearer.'),
    'regate_exhausted': Topic(
        'The AI says this task is finished, but the review does not agree and nothing more was changed.',
        'The same work was already checked twice, so another round would give the same result. ' + ON_HOLD,
        (('Let the AI work on the task again.', RETRY), PAUSE_ALL),
        'Write what is still missing, or choose 1.'),
    'approval': Topic(
        'The work on this task is ready, but an approval is missing.',
        'It is not merged into the project without the approval. ' + ON_HOLD,
        (('I have given the approval: go on.', RETRY), PAUSE_ALL),
        'Give the approval first (ork menu, choice 4), then choose 1.'),
    # --- an AI assistant cannot finish its step
    'agent_errors': Topic(
        '{who} stopped with an error {n} times in a row.',
        'Trying without end would only use your AI subscription. ' + ON_HOLD,
        (AGAIN, PAUSE_ALL),
        'Choose 1. If it happens again, check your computer with: ork doctor'),
    'stalled': Topic(
        '{who} ran out of time {n} times in a row without changing any file.',
        'The task may be too large or not clear enough. ' + ON_HOLD,
        (AGAIN, PAUSE_ALL),
        'Write shorter or clearer instructions as your answer, or choose 1.'),
    'no_change': Topic(
        'The AI worked on this task {n} times in a row without producing a usable change.',
        'The task may already be done, or not be clear enough. ' + ON_HOLD,
        (AGAIN, PAUSE_ALL),
        'Write what you expect to change, or choose 1.'),
    'protocol_error': Topic(
        'The replies of the AI could not be understood, {n} times in a row.',
        'Orchestrator cannot tell whether the work is finished. ' + ON_HOLD,
        (('Ask the AI for its reply again.', RETRY), DO_AGAIN, PAUSE_ALL),
        'Choose 1. If it happens again, choose 2.'),
    'protocol_integrity': Topic(
        'The work or the task changed while Orchestrator was asking the AI to repeat an unclear reply.',
        'The old reply no longer describes the work, so it cannot be used. ' + ON_HOLD,
        (DO_AGAIN, PAUSE_ALL),
        'Choose 1.'),
    'validation_stagnation': Topic(
        'The automatic checks of this task keep failing, and the corrections of the AI do not help.',
        'The reviewer already looked for the cause (see Details). ' + ON_HOLD,
        (('Let the AI try again.', RETRY), PAUSE_ALL),
        'If you know the cause, write it as your answer. Otherwise choose 1.'),
    'review_wrong_version': Topic(
        'The AI reviewer looked at a different version of the work.',
        'A review of another version does not count. ' + ON_HOLD,
        (('Ask for the review again.', RETRY), DO_AGAIN, PAUSE_ALL),
        'Choose 1.'),
    # --- files, checks and versions
    'agent_changed_copy': Topic(
        'The AI changed the version history or the git settings of its working copy, which is not allowed.',
        'Orchestrator no longer trusts this copy and does not use it. ' + ON_HOLD,
        (('I have repaired the working copy: try again.', RETRY), PAUSE_ALL),
        'Ask someone who knows git to look at the working copy, then choose 1.'),
    'working_copy': Topic(
        'The working copy of this task is not as Orchestrator left it.',
        'Going on could lose work or mix in unknown changes. ' + ON_HOLD,
        (('I have checked or repaired the working copy: try again.', RETRY), PAUSE_ALL),
        'If you changed something in that folder, undo it, then choose 1.'),
    'copy_missing': Topic(
        'The folder with the work on this task is missing.',
        'Orchestrator does not start from zero by itself, because the saved work would be lost. '
        'This task is on hold until you answer. Other tasks continue.',
        (('I have put the folder back: try again.', RETRY), PAUSE_ALL),
        'Restore the folder (for example from a backup or the recycle bin), then choose 1.'),
    'branch_exists': Topic(
        'The online copy of the project already has a branch called {branch}, the name this task needs.',
        'It may contain work of someone else, so Orchestrator does not touch it. '
        'This task is on hold until you answer. Other tasks continue.',
        (('I have renamed or removed that branch: try again.', RETRY), PAUSE_ALL),
        'Look at the content of that branch, keep what you need under another name, then choose 1.'),
    'branch_changed': Topic(
        'The online version of this task was changed by someone else after the review.',
        'Only the version that was reviewed may be merged. ' + ON_HOLD,
        (('I have put back the reviewed version: try again.', RETRY), PAUSE_ALL),
        'Find out who changed it, put the reviewed version back, then choose 1.'),
    'changed_during_review': Topic(
        'The work on this task changed while it was being reviewed.',
        'The review no longer describes the work, so it does not count. ' + ON_HOLD,
        (AGAIN, DO_AGAIN, PAUSE_ALL),
        'Choose 2, unless you changed the files yourself and have put them back.'),
    'instructions_missing': Topic(
        'The file with the instructions for the AI was not found: {path}',
        'The AI cannot start without it. ' + ON_HOLD,
        (('I have put the file back: try again.', RETRY), PAUSE_ALL),
        'Put the file back, or remove it from "instructions" in project.json, then choose 1.'),
    'check_setup_failed': Topic(
        'A command that prepares the automatic checks failed: {command}',
        'The work cannot be checked without it. ' + ON_HOLD,
        (AGAIN, DO_AGAIN, PAUSE_ALL),
        'Check that the command works on this computer, then choose 1.'),
    'checks_changed_files': Topic(
        'The automatic checks changed the files they had to check.',
        'It is not certain any more which version was checked. ' + ON_HOLD,
        (AGAIN, DO_AGAIN, PAUSE_ALL),
        'Correct the check command so that it only reads the files, then choose 1.'),
    'mandate_changed': Topic(
        'The description or the settings of this task changed while it was being checked.',
        'The result belongs to the old version of the task. ' + ON_HOLD,
        (DO_AGAIN, ('Only repeat the last step.', RETRY), PAUSE_ALL),
        'Choose 1.'),
    'out_of_scope': Topic(
        'The work on this task contains files that the task is not allowed to change.',
        'Such changes are never merged. ' + ON_HOLD,
        (('I have added these files to the allowed files of the task: try again.', RETRY), PAUSE_ALL),
        'Look at the files in Details. If the task really needs them, allow them in the plan, then choose 1.'),
    'no_result': Topic(
        'The work on this task contains no change compared with the project.',
        'There is nothing to check or merge. ' + ON_HOLD,
        (DO_AGAIN, PAUSE_ALL),
        'Write what you expect to change, or choose 1.'),
    'gate_invalid': Topic(
        'This task is ready to be merged, but its checks or its review are not valid any more.',
        'Only work that passed both is merged. ' + ON_HOLD,
        (DO_AGAIN, PAUSE_ALL),
        'Choose 1.'),
    'merge_record': Topic(
        'An interrupted merge of this task does not match its present version.',
        'Going on could merge the wrong version. ' + ON_HOLD,
        (('I have checked the project history: try again.', RETRY), PAUSE_ALL),
        'Ask someone who knows git to look at the Details, then choose 1.'),
    'integration_conflict': Topic(
        'This task and work merged in the meantime changed the same parts of the project ({branch}), '
        'and the AI could not combine the two changes.',
        'If the AI asked something, its question is in the Details. ' + ON_HOLD,
        (('Let the AI try again.', RETRY),
         ('Put only this task on hold. Other tasks continue.', HOLD), START_AGAIN),
        'Choose 1, or write in your own words what the result must be. If it fails again, choose 3.'),
    'task_on_hold': Topic(
        'This task is on hold, as you asked.',
        'Its work so far is saved, and other tasks continue. It waits until you choose, without a time limit.',
        (('Continue the task: let the AI try again.', RETRY), START_AGAIN),
        'Choose 1 when you want to continue.'),
    # --- programs and services
    'missing_program': Topic(
        'A program needed for this task was not found on this computer: {program}',
        'The step cannot run without it. ' + ON_HOLD,
        (('I have installed it: try again.', RETRY), PAUSE_ALL),
        'Install the program and check with: ork doctor. Then choose 1.'),
    'step_error': Topic(
        'An unexpected error stopped this task {step}.',
        'Orchestrator does not know whether trying again helps. ' + ON_HOLD,
        (AGAIN, PAUSE_ALL),
        'Choose 1. If it happens again, check your computer with: ork doctor'),
    'process_alive': Topic(
        'A program started for this task before the last stop is still running.',
        'Two programs working on the same files could damage the work. ' + ON_HOLD,
        (('It has ended: go on.', RETRY), PAUSE_ALL),
        'Wait until it ends, or restart the computer. Then choose 1.'),
    'process_registry': Topic(
        'Orchestrator could not follow the programs it started for this task.',
        'Without this it cannot stop them safely. ' + ON_HOLD,
        (AGAIN, PAUSE_ALL),
        'Check that the disk is not full, then choose 1.'),
    'process_recovery': Topic(
        'A program started earlier for this task has not ended yet.',
        'Two programs working on the same files could damage the work, so this task waits. '
        'It goes on by itself when the program has ended: you do not have to answer.',
        (('Check again now.', CHECK), ('Pause all work until you continue with: ork resume', PAUSE)),
        'Wait. If it does not end, restart the computer.'),
    'resume_unsafe': Topic(
        'Your answer was saved, but this task cannot go on yet: its working copy is not in order.',
        'Going on could lose work or mix in unknown changes. ' + ON_HOLD,
        (('I have checked or repaired the working copy: try again.', RETRY), PAUSE_ALL),
        'If you changed something in that folder, undo it, then choose 1.'),
    'service_auth': Topic(
        '{who} is not signed in on this computer. {signin}',
        'It cannot work until you sign in. Tasks that need it are on hold, and nothing is lost.',
        (('I have signed in: go on.', RETRY), PAUSE_ALL),
        'Sign in, then choose 1.'),
    'service_credit': Topic(
        'The credit or the subscription of {who} has ended.',
        'It cannot work until you renew it. Waiting does not help. Tasks that need it are on hold, and nothing is lost.',
        (('I have renewed it: go on.', RETRY), PAUSE_ALL),
        'Check your account on the website of the service, then choose 1.'),
    'service_missing': Topic(
        '{who} is not installed on this computer, or cannot be found. The program "{program}" is missing.',
        'It cannot work without its program. Tasks that need it are on hold, and nothing is lost.',
        (('I have installed it: go on.', RETRY), PAUSE_ALL),
        'Install the program, sign in once and check with: ork doctor. Then choose 1.'),
    'service': Topic(
        '{who} cannot work and needs your attention.',
        'Tasks that need it are on hold, and nothing is lost.',
        (('I have solved the problem: go on.', RETRY), PAUSE_ALL),
        'Look at the Details, solve the problem, then choose 1.'),
    'quarantine': Topic(
        'The version of the project on the branch {branch} is not the one Orchestrator knows.',
        'Someone may have changed it outside Orchestrator. To protect that work nothing is merged into this branch '
        'and no new task starts from it until you decide.',
        (('The present content of the branch is right: accept it and go on.', ACCEPT),
         ('I have corrected the branch: check it again.', LIFT)),
        'Look at the latest changes of the branch. If you know them, choose 1.'),
    # --- anything else, and questions saved by an earlier version
    'decision': Topic(
        'This task needs a decision from you.', ON_HOLD, (('Go on.', RETRY), PAUSE_ALL),
        'Read the Details, then choose 1 or answer in your own words.'),
    'technical_block': Topic(
        'A technical problem stopped this task.', ON_HOLD, (AGAIN, PAUSE_ALL),
        'Read the Details. If the problem is solved, choose 1.'),
}
# Written in English, with their own choices, by the code that asks them (storage.py).
OWN_TEXT = ('storage_changes',)
# Only a listed choice makes sense: other words would close the question and change nothing.
ONLY_CHOICES = ('quarantine', 'process_recovery')

DEFAULTS = {'who': 'The AI assistant', 'n': 'several', 'branch': 'of this task', 'program': 'unknown', 'path': 'unknown',
            'command': 'unknown', 'step': 'while it was running', 'signin': 'Sign in again in its program.'}
STEP_WORDS = {'develop': 'while the AI was working on it', 'publish': 'during the automatic checks',
              'review': 'during the review', 'integrate': 'during the merge into the project'}

# Questions saved by an earlier version have no topic: it is recognised from the engine's text.
EARLIER = (
    (r"(?P<n>\d+) errori consecutivi dell'agente", 'agent_errors'),
    (r'Agente interrotto (?P<n>\d+) volte', 'stalled'),
    (r'per (?P<n>\d+) giri consecutivi', 'no_change'),
    (r'^Protocollo \w+: (?P<n>\d+) risposte', 'protocol_error'),
    (r'^Conflitto di integrazione con (?P<branch>\S+)', 'integration_conflict'),
    (r'^Approvazioni necessarie', 'approval'),
    (r'^Errore nel passo (?P<step>\w+)', 'step_error'),
    (r'^Il branch di sviluppo (?P<branch>\S+) esiste', 'branch_exists'),
    (r'^Il servizio (?P<sid>\S+) richiede.*?: (?P<cause>auth|credit) \(', 'service'),
    (r'^Il servizio (?P<sid>\S+) richiede', 'service'),
    (r'^Branch (?P<branch>\S+) \(', 'quarantine'),
)


def assistant(sid, cfg=None):
    """Words for an AI assistant: {'who', 'program', 'signin'}. ``cfg``: its settings in project.json."""
    cfg = cfg or {}
    command = cfg.get('command') or []
    path = PureWindowsPath(str(command[0])) if command else None  # also splits the paths of Linux and macOS
    stem = path.stem.lower() if path else ''
    # The engine names no product: a supported assistant is known by its adapter, and its program has the same
    # name. Started by hand without a sign-in, that program asks for it.
    from ..adapters import REGISTRY  # here: the adapters import modules of this package
    for key in (adapter.split('-')[0] for adapter in REGISTRY if adapter != 'command'):
        if stem == key or str(cfg.get('adapter') or '').startswith(key) or (not cfg and key in str(sid).lower()):
            return {'who': key.capitalize(), 'program': path.name if path else key,
                    'signin': f'Run: {key} (then follow the sign-in).'}
    program = path.name if path else str(sid)
    return {'who': f'The AI assistant "{sid}"', 'program': program,
            'signin': f'Sign in again in the program it uses ({program}).'}


def without_traceback(text):
    """Details for the person: never the lines of a Python traceback (they stay in the technical log)."""
    out, skip, found = [], False, False
    for line in str(text or '').splitlines():
        if 'Traceback (most recent call last)' in line or re.match(r'\s*File ".*", line \d+', line):
            skip = found = True
        elif not (skip and (not line.strip() or line[0] in ' \t')):
            skip = False
            out.append(line)
    if found:
        out.append('(The full error is in the technical log.)')
    return '\n'.join(out).strip()


def earlier_topic(kind, problem):
    """(topic, values) of a question without a topic."""
    for pattern, topic in EARLIER:
        m = re.search(pattern, problem or '')
        if m:
            values = {k: v for k, v in m.groupdict().items() if v}
            if 'step' in values:
                values['step'] = STEP_WORDS.get(values['step'], DEFAULTS['step'])
            if 'sid' in values:
                values.update(assistant(values.pop('sid')))
                cause = values.pop('cause', None)
                topic = f'service_{cause}' if cause else topic
            return topic, values
    return (kind if kind in TOPICS else 'technical_block'), {}


def compose(kind, problem, context='', alternatives=None, recommendation='', consequences='', topic=None, values=None):
    """The fields of a question as the person reads them, with the engine's text kept in ``technical``."""
    technical = {'problem': problem[:6000], 'context': context[:4000], 'recommendation': recommendation[:2000],
                 'consequences': consequences[:2000]}
    if topic not in TOPICS:
        topic, found = earlier_topic(kind, problem)
        values = {**found, **(values or {})}
    t = TOPICS[topic]
    words = {**DEFAULTS, **{k: ' '.join(str(v).split())[:300] for k, v in (values or {}).items() if v not in (None, '')}}
    what = t.what.format_map(words)
    lines, details = [what, t.why], [problem, context]
    choices, suggestion = list(t.choices), t.suggestion
    if topic == 'agent_stop':
        # The question of the AI is what the person decides about: quoted after the explanation, as it was written.
        lines.append('It asks: ' + without_traceback(problem))
        details = [context]
        if any(str(a).strip() for a in alternatives or []):
            # A bare number as an option would be confused with the number of a choice.
            choices = [(f'Value: {a}' if re.fullmatch(r'\s*\d+[.):]?\s*', a) else a, None)
                       for a in map(str, alternatives) if a.strip()]
        elif recommendation.strip():
            choices[0] = ('Follow the suggestion of the AI.', RETRY)
        if choices[0][1]:  # the AI gave no options: its question may ask for a number
            lines.append('A number alone means one of the choices below. If your answer is a number, add a word, '
                         'for example: 2 items')
        suggestion = without_traceback(recommendation) or suggestion
    details = '\n'.join(x for x in map(without_traceback, details) if x)
    return {'topic': topic, 'summary': what, 'problem': '\n'.join(lines)[:6000],
            'context': f'Details: {details}'[:4000] if details else '',
            'alternatives': [label for label, _ in choices], 'actions': [action for _, action in choices],
            'recommendation': suggestion[:2000], 'consequences': '', 'technical': technical}


def asked(q):
    """What the AI reads as the question of a recorded decision. A new session does not know what the earlier one
    suggested: an answer such as "Follow the suggestion of the AI." means nothing without the suggestion."""
    source = q.get('technical') or q
    text = source['problem'][:500]
    suggestion = (source.get('recommendation') or '').strip()
    if q.get('kind') == 'agent_stop' and suggestion:
        text += f' [Suggestion of the AI: {suggestion}]'
    return text


def upgrade(q):
    """A question saved by an earlier version, in plain English. Others are returned as they are."""
    if (q.get('status') != OPEN or not q.get('kind') or q['kind'] in OWN_TEXT or q.get('technical')
            or q.get('storage')):
        return q
    return {**q, **compose(q['kind'], str(q.get('problem') or ''), str(q.get('context') or ''), q.get('alternatives'),
                           str(q.get('recommendation') or ''), str(q.get('consequences') or ''))}


def resolve(q, text):
    """(answer, action) for what the person typed: the number of a choice, its text, or other words.
    ValueError, with the reason in English, when the number is not in the list."""
    options = [str(x) for x in q.get('alternatives') or []]
    if q.get('storage') or q.get('kind') in OWN_TEXT or not options:
        return text, None
    raw = (text or '').strip()
    number = re.fullmatch(r'(\d{1,9})[.):]?', raw)
    if raw in options:
        index = options.index(raw)
    elif number and 1 <= int(number.group(1)) <= len(options):
        index = int(number.group(1)) - 1
    elif number or q.get('kind') in ONLY_CHOICES:
        raise ValueError(f'"{raw[:40]}" is not one of the choices. Type a number from 1 to {len(options)}'
                         + ('.' if q.get('kind') in ONLY_CHOICES else ', or write your answer in words.'))
    else:
        return text, None
    actions = q.get('actions') or []
    return options[index], actions[index] if index < len(actions) else None


def fingerprint(task, kind, text):
    norm = re.sub(r'\s+', ' ', re.sub(r'[0-9a-f]{12,40}', '<sha>', (text or '').lower()))[:600]
    return hashlib.sha256(f'{task}|{kind}|{norm}'.encode('utf-8')).hexdigest()[:16]


class Questions:
    def __init__(self, instance_dir, clock, project_id):
        self.dir = instance_dir / 'questions'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / 'questions.json'
        self.md_path = instance_dir / 'QUESTIONS.md'
        self.clock = clock
        self.project = project_id
        self.data = read_json(self.path, {'next': 1, 'items': []})
        items = [upgrade(q) for q in self.data['items']]
        self.upgraded = items != self.data['items']  # saved by the service, when it holds the lock
        self.data['items'] = items

    def save(self):
        write_json(self.path, self.data)
        self.upgraded = False
        self.render()

    def items(self, status=None):
        return [q for q in self.data['items'] if status is None or q['status'] == status]

    def get(self, qid):
        return next((q for q in self.data['items'] if q['id'] == qid), None)

    def open_for(self, task):
        return [q for q in self.items(OPEN) if q.get('task') == task]

    def ask(self, *, task, recipient, problem, context='', alternatives=None, recommendation='',
            consequences='', blocked=None, kind='decision', phase=None, branch=None, sha=None, category='technical',
            topic=None, values=None):
        """Restituisce (domanda, nuova). Nessun duplicato per problemi invariati.

        ``problem`` è il testo tecnico del motore; ``topic`` e ``values`` scelgono il testo per l'utente (TOPICS)."""
        fp = fingerprint(task, kind, problem)
        for q in self.items(OPEN):
            if q.get('fingerprint') == fp:
                return q, False
        q = {'id': f"Q-{self.data['next']:03d}", 'created': iso(self.clock.now()), 'project': self.project,
             'task': task, 'recipient': recipient, 'category': category, 'kind': kind, 'problem': problem[:6000],
             'context': context[:4000], 'alternatives': alternatives or [], 'recommendation': recommendation[:2000],
             'consequences': consequences[:2000], 'blocked_tasks': blocked or ([task] if task else []),
             'phase': phase, 'branch': branch, 'sha': sha, 'status': OPEN, 'answer': None, 'answered_by': None,
             'answered_at': None, 'decision': None, 'fingerprint': fp}
        if kind not in OWN_TEXT:
            q.update(compose(kind, problem, context, alternatives, recommendation, consequences, topic, values))
        self.data['next'] += 1
        self.data['items'].append(q)
        self.save()
        return q, True

    def answer(self, qid, who, text, decision=None):
        q = self.get(qid)
        if q is None:
            raise KeyError(qid)
        q.update(status=ANSWERED, answer=text, answered_by=who, answered_at=iso(self.clock.now()),
                 decision=decision or text)
        self.save()
        return q

    def withdraw(self, qid, reason):
        q = self.get(qid)
        if q and q['status'] == OPEN:
            q.update(status=WITHDRAWN, decision=reason, answered_at=iso(self.clock.now()))
            self.save()

    def render(self):
        lines = ['# Open questions and decisions', '',
                 'Written by Orchestrator: do not edit. Answer with: `ork answer Q-001 1` (question, number of the choice).', '']
        opens = self.items(OPEN)
        lines.append(f'## Open ({len(opens)})')
        lines.append('')
        if not opens:
            lines.append('No open questions.')
            lines.append('')
        for q in opens:
            lines += [f"### {q['id']} · {q.get('task') or 'whole project'} · for {q['recipient']}", '',
                      f"- Asked: {q['created']} · step {q.get('phase') or '-'} · branch {q.get('branch') or '-'} · version {(q.get('sha') or '-')[:12]}",
                      f"- Tasks on hold: {', '.join(q.get('blocked_tasks') or []) or '-'}", '', q['problem'], '']
            if q.get('alternatives'):
                own = q.get('kind') in OWN_TEXT  # its choices already have their numbers
                lines += ['**Choices**', ''] + [f'- {a}' if own else f'{n}. {a}'
                                                for n, a in enumerate(q['alternatives'], 1)] + ['']
            if q.get('recommendation'):
                lines += ['**Suggested answer**', '', q['recommendation'], '']
            if q.get('consequences'):
                lines += ['**What happens meanwhile**', '', q['consequences'], '']
            if q.get('context'):
                lines += ['**Details**', '', q['context'].removeprefix('Details: '), '']
        done = [q for q in self.data['items'] if q['status'] != OPEN][-50:]
        lines += [f'## Closed (last {len(done)})', '']
        for q in reversed(done):
            lines.append(f"- {q['id']} · {q.get('task') or '-'} · {q['status']} by {q.get('answered_by') or '-'} at {q.get('answered_at')}: {(q.get('decision') or '')[:300]}")
        try:
            write_text_atomic(self.md_path, '\n'.join(lines) + '\n')
        except OSError:
            pass  # rappresentazione accessoria: il registro JSON resta la fonte
