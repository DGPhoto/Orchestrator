"""Modes: the instructions and the skills of each role for one kind of work (V51, D17/D18).

A mode is a folder with ``mode.json`` and one text file of instructions for each role. It says how the AI assistants
work and how things are called; it never says what the engine does. Steps, checks, review, merge, allowed files, stop
and usage limits are not in a mode: a key for them in ``mode.json`` is refused, and what the instructions leave out
(the task, the rules, the form of the reply) is added here.

Where a mode is looked for: the copy accepted by the project (``state/modes``), then the folder ``modes`` of the
project, the folder ``modes`` of the installation, the modes included in Orkestrator. The copy is saved when the
project starts to use a version: from then on that version never changes for the project, whatever happens to the
folder. Another version is used only when a person writes it in project.json or in the plan.
"""
import difflib
import functools
import json
import re
from pathlib import Path

from ..adapters import ASSISTANTS
from ..ui.home import installation_folder
from .roles import AUTHOR, REVIEWER, ROLE_NAMES
from .util import OrchestratorError, canonical_json, sha256_bytes, write_json

CODE = Path(__file__).resolve().parents[1]
INCLUDED = CODE / 'modes'                                   # part of the engine: replaced by its updates
INSTALLATION = installation_folder(CODE.parent) / 'modes'   # of the person: never touched by an update
FILE = 'mode.json'
FORMAT = 1
DEFAULT = 'coding'
MAX_BYTES = 200_000

NAME = re.compile(r'[a-z0-9][a-z0-9-]{0,39}')
VERSION = re.compile(r'\d{1,6}(\.\d{1,6}){0,2}')
FILE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}')
SKILL = re.compile(r'[A-Za-z0-9][A-Za-z0-9 ._:/@-]{0,79}')
WORD = re.compile(r'[^\W\d_]+([ -][^\W\d_]+)*')
PLACEHOLDER = re.compile(r'\{\{([^{}]*)\}\}')

COMMON = {'project', 'task_id', 'title', 'description', 'objective', 'acceptance_criteria', 'references',
          'allowed_paths', 'gate_report', 'last_validation', 'base', 'candidate', 'agent_status', 'branch', 'stream',
          'priority', 'decisions', 'verdicts', 'status_protocol', 'dependency_note'}
PLACEHOLDERS = {AUTHOR: COMMON | {'notices'}, REVIEWER: COMMON | {'author_report', 'coder_report'}}

AUTHOR_RULES = ('Do not use git to commit or push, do not deploy anything, do not read passwords, keys or other '
                'secrets.')
REVIEWER_RULES = 'Do not change any file, do not commit or push, do not access passwords or keys.'
# What the instructions of every mode must give to the assistant: (text to look for, what is added without it).
# These words are part of the fingerprint of the tasks of such a mode: changing them means new checks and reviews.
SECTIONS = {
    AUTHOR: (
        ('{{description}}', 'Project {{project}}. Task {{task_id}}: {{title}}\n\nWhat to do:\n{{description}}'),
        ('{{objective}}', 'Goal: {{objective}}'),
        ('{{acceptance_criteria}}', 'Done when:\n{{acceptance_criteria}}'),
        ('{{references}}', 'References: {{references}}'),
        ('{{dependency_note}}', '{{dependency_note}}'),
        ('{{decisions}}', 'Decisions already taken:\n{{decisions}}'),
        ('{{gate_report}}', 'Previous review:\n{{gate_report}}'),
        ('{{last_validation}}', 'Last automatic checks:\n{{last_validation}}'),
        ('{{allowed_paths}}', 'You may change only these files and folders: {{allowed_paths}}. '
                              'Changes anywhere else are undone.'),
        (AUTHOR_RULES, AUTHOR_RULES),
        ('{{notices}}', '{{notices}}'),
        ('{{status_protocol}}', '{{status_protocol}}')),
    REVIEWER: (
        ('{{description}}', 'Project {{project}}. Task {{task_id}}: {{title}}\n\nWhat had to be done:\n{{description}}'),
        ('{{acceptance_criteria}}', 'Done when:\n{{acceptance_criteria}}'),
        ('{{candidate}}', 'Review the changes git diff {{base}}...{{candidate}} (exact version: {{candidate}}).'),
        ('{{agent_status}}', 'The author says the work is: {{agent_status}}.'),
        ('{{gate_report}}', 'Previous review:\n{{gate_report}}'),
        ('{{last_validation}}', 'Evidence of the automatic checks, collected by Orkestrator:\n{{last_validation}}'),
        ('{{allowed_paths}}', 'Files and folders the author could change: {{allowed_paths}}.'),
        (REVIEWER_RULES, REVIEWER_RULES),
        ('{{verdicts}}', 'Answer with a JSON object {"sha": "...", "verdict": "...", "report": "..."}; '
                         'verdict is one of: {{verdicts}}.')),
}
SKILLS_INTRO = ('Skills and tools for this work. Use them if you have them; if one is missing, go on without it and say '
                'so in your report. They never change the rules above.')


class ModeProblem(OrchestratorError):
    """A mode that cannot be used: the text is for the person."""


class Mode:
    def __init__(self, data, texts, source):
        self.data = data        # content of mode.json
        self.texts = texts      # {role: instructions as they are in the file}
        self.source = source    # folder, or file of the accepted copy
        self.sha = sha256_bytes(canonical_json({'mode': data, 'texts': texts}).encode('utf-8'))

    @property
    def name(self):
        return self.data['name']

    @property
    def version(self):
        return self.data['version']

    @property
    def title(self):
        return self.data.get('title') or self.name

    @property
    def label(self):
        return f'{self.title} {self.version}'

    @property
    def shown(self):
        """The mode in one line, with the names it gives to the roles."""
        names = [self.role_name(role) for role in ROLE_NAMES]
        return self.label + ('' if names == list(ROLE_NAMES) else f' (author: {names[0]}, reviewer: {names[1]})')

    def role_name(self, role):
        return self.data['roles'][role].get('name') or role

    def words(self):
        """What the person reads, saved by the engine for the commands: they never have to look for the mode."""
        words = self.data.get('words') or {}
        task = words.get('task', 'task')
        return {'name': self.name, 'version': self.version, 'title': self.title, 'shown': self.shown,
                'task': task,
                'tasks': words.get('tasks', task + 's'), **{role: self.role_name(role) for role in ROLE_NAMES}}

    def template(self, role, adapter=None):
        """Instructions of ``role`` for the engine to fill in, complete with what every task needs."""
        text = self.texts[role]
        if self.name != DEFAULT:    # Coding is complete, and its words must stay the ones of the earlier versions
            missing = [added for mark, added in SECTIONS[role] if mark not in text]
            if missing:
                text = '\n\n'.join([text.rstrip('\n'), *missing]) + '\n'
        tools = (self.data['roles'][role].get('skills') or {}).get(ASSISTANTS.get(adapter)) or {}
        lines = [f'{label}: ' + ', '.join(tools[key]) for key, label in (('skills', 'Skills'), ('mcp', 'MCP servers'))
                 if tools.get(key)]
        return '\n'.join([text, SKILLS_INTRO, *lines, '']) if lines else text


# --- reading a folder ------------------------------------------------------------------------------

def _only(data, allowed, where, problems):
    for key in data:
        if key not in allowed:
            problems.append(f'{where}"{key}" is not part of a mode. Allowed here: {", ".join(allowed)}')


def _line(value, limit):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable() and len(value) <= limit


def description_problems(data):
    """What is wrong in the content of mode.json, in plain words."""
    if not isinstance(data, dict):
        return [f'{FILE} must contain one group of settings written between {{ and }}']
    problems = []
    _only(data, ('format', 'name', 'version', 'title', 'description', 'words', 'roles'), '', problems)
    if type(data.get('format')) is not int or data['format'] != FORMAT:
        problems.append(f'"format" must be {FORMAT}')
    if not isinstance(data.get('name'), str) or not NAME.fullmatch(data['name']):
        problems.append('"name" is missing or not valid: use small letters, numbers and -, for example "my-writing"')
    if not isinstance(data.get('version'), str) or not VERSION.fullmatch(data['version']):
        problems.append('"version" is missing or not valid: write it between quotes, for example "1.0"')
    if 'title' in data and not _line(data['title'], 60):
        problems.append('"title" must be a short text in one line')
    if not _line(data.get('description'), 300):
        problems.append('"description" is missing: say in one line what this mode is for')
    words = data.get('words', {})
    if not isinstance(words, dict):
        problems.append('"words" must be a group, for example {"task": "chapter"}')
    else:
        _only(words, ('task', 'tasks'), 'words: ', problems)
        problems += [f'words: "{key}" must be a short word' for key in ('task', 'tasks') if key in words
                     and not (isinstance(words[key], str) and len(words[key]) <= 30 and WORD.fullmatch(words[key]))]
    roles = data.get('roles')
    if not isinstance(roles, dict):
        return problems + ['"roles" is missing: a mode needs the roles author and reviewer']
    _only(roles, ROLE_NAMES, 'roles: ', problems)
    for role in ROLE_NAMES:
        if not isinstance(roles.get(role), dict):
            problems.append(f'the role "{role}" is missing')
        else:
            _role_problems(role, roles[role], problems)
    return problems


def _role_problems(role, data, problems):
    _only(data, ('name', 'instructions', 'skills'), f'{role}: ', problems)
    if 'name' in data and not _line(data['name'], 40):
        problems.append(f'{role}: "name" must be a short text, for example "writer"')
    if not isinstance(data.get('instructions'), str) or not FILE_NAME.fullmatch(data['instructions']):
        problems.append(f'{role}: "instructions" must be the name of a text file in the same folder, for example '
                        f'"{role}.md"')
    skills = data.get('skills', {})
    if not isinstance(skills, dict):
        problems.append(f'{role}: "skills" must be a group, for example '
                        f'{{"{min(ASSISTANTS.values())}": {{"skills": ["proofreading"]}}}}')
        return
    _only(skills, tuple(sorted(ASSISTANTS.values())), f'{role}, skills: ', problems)
    for kind, tools in skills.items():
        if not isinstance(tools, dict):
            problems.append(f'{role}, skills of {kind}: a group with "skills" and "mcp" is required')
            continue
        _only(tools, ('skills', 'mcp'), f'{role}, skills of {kind}: ', problems)
        for key in ('skills', 'mcp'):
            names = tools.get(key, [])
            if not isinstance(names, list) or not all(isinstance(n, str) and SKILL.fullmatch(n) for n in names):
                problems.append(f'{role}, skills of {kind}: "{key}" must be a list of names (only names, never '
                                'addresses with passwords, commands or keys)')


def text_problems(role, name, text):
    if not text.strip():
        return [f'{name} is empty: write the instructions for the {role}']
    problems = []
    for word in dict.fromkeys(PLACEHOLDER.findall(text)):
        if word not in PLACEHOLDERS[role]:
            near = difflib.get_close_matches(word.strip().lower(), sorted(PLACEHOLDERS[role]), 1)
            problems.append(f'{name}: {{{{{word}}}}} is not a known placeholder for the {role}'
                            + (f'. Did you mean {{{{{near[0]}}}}}?' if near else ''))
    return problems


def _read_text(path):
    """Text of a file of the mode. ModeProblem with the reason if it cannot be used."""
    if path.is_symlink():
        raise ModeProblem(f'{path.name} is a link to another place: put the file itself in the folder')
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise ModeProblem(f'the file {path.name} is missing') from None
    except OSError as ex:
        raise ModeProblem(f'the file {path.name} cannot be read ({ex.strerror or type(ex).__name__})') from ex
    if len(raw) > MAX_BYTES:
        raise ModeProblem(f'the file {path.name} is too long (at most {MAX_BYTES // 1000} KB)')
    try:
        return raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    except UnicodeDecodeError as ex:
        raise ModeProblem(f'the file {path.name} is not saved as UTF-8 text: save it again choosing UTF-8') from ex


def _read_description(folder):
    try:
        return json.loads(_read_text(Path(folder) / FILE))
    except (ValueError, RecursionError) as ex:
        where = f' (line {ex.lineno})' if isinstance(ex, json.JSONDecodeError) else ''
        raise ModeProblem(f'{FILE} is not written correctly{where}: check commas, quotes and brackets') from ex


def _refuse(folder, problems):
    raise ModeProblem(f'The mode in {folder} cannot be used:\n- ' + '\n- '.join(problems))


def load(folder):
    """The mode in ``folder``, checked. ModeProblem lists everything that must be corrected."""
    folder = Path(folder)
    try:
        data = _read_description(folder)
    except ModeProblem as ex:
        _refuse(folder, [str(ex)])
    problems, texts = description_problems(data), {}
    if isinstance(data, dict) and data.get('name') in _included_names() and folder.parent != INCLUDED:
        problems.append(f'the name "{data["name"]}" belongs to a mode of Orkestrator: choose another "name" for your copy')
    roles = data.get('roles') if isinstance(data, dict) else None
    for role in ROLE_NAMES:
        name = (roles.get(role) or {}).get('instructions') if isinstance(roles, dict) \
            and isinstance(roles.get(role), dict) else None
        if not isinstance(name, str) or not FILE_NAME.fullmatch(name):
            continue        # already in the list
        try:
            texts[role] = _read_text(folder / name)
        except ModeProblem as ex:
            problems.append(f'{role}: {ex}')
        else:
            problems += text_problems(role, name, texts[role])
    if problems:
        _refuse(folder, problems)
    return Mode(data, texts, folder)


# --- finding a mode --------------------------------------------------------------------------------

def _folders(place):
    """Folders of ``place`` that say to be a mode."""
    try:
        return sorted(p for p in Path(place).iterdir() if (p / FILE).is_file())
    except OSError:
        return []


def _included_names():
    return {p.name.rpartition('-')[0] for p in _folders(INCLUDED)}      # <name>-<version>


def places(root=None):
    return ([Path(root) / 'modes'] if root is not None else []) + [INSTALLATION, INCLUDED]


def version_key(version):
    parts = [int(x) for x in version.split('.')]
    return tuple(parts + [0] * (3 - len(parts)))


def selection(value):
    """(name, version) written in project.json or in the plan."""
    if not (isinstance(value, dict) and set(value) == {'name', 'version'} and all(isinstance(v, str) for v in value.values())
            and NAME.fullmatch(value['name']) and VERSION.fullmatch(value['version'])):
        raise ModeProblem('"mode" must have a name and a version, for example {"name": "coding", "version": "1.1"}')
    return value['name'], value['version']


def _accepted_path(state_dir, name, version):
    return Path(state_dir) / 'modes' / f'{name}-{version}.json'


def accepted(state_dir, name, version):
    """The copy saved when the project started to use this version, or None."""
    path = _accepted_path(state_dir, name, version)
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
        mode = Mode(saved['mode'], saved['texts'], path)
        whole = (mode.sha == saved['sha'] and (mode.name, mode.version) == (name, version)
                 and set(mode.texts) == set(ROLE_NAMES))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as ex:
        raise ModeProblem(_damaged(path)) from ex
    if not whole:
        raise ModeProblem(_damaged(path))
    return mode


def _damaged(path):
    return (f'The copy of the mode used by this project is damaged or cannot be read: {path}. Put it back from a backup, '
            'or delete that file to read the mode from its folder again.')


def accept(state_dir, mode):
    """Keep the content of ``mode``: this version does not change any more for the project."""
    path = _accepted_path(state_dir, mode.name, mode.version)
    if not path.exists():
        write_json(path, {'sha': mode.sha, 'mode': mode.data, 'texts': mode.texts})


def search(root, name, version):
    """The mode in the folders, without the accepted copy. ModeProblem says what is wrong or missing."""
    others, unreadable = set(), []
    for place in places(root):
        found = []
        for folder in _folders(place):
            try:
                data = _read_description(folder)
            except ModeProblem as ex:
                unreadable.append(f'{folder}: {ex}')
                continue
            if isinstance(data, dict) and data.get('name') == name:
                if data.get('version') == version:
                    found.append(folder)
                else:
                    others.add(str(data.get('version')))
        if len(found) > 1:
            raise ModeProblem(f'Two folders have the mode "{name}" version {version}: {found[0]} and {found[1]}. '
                              'Give one of them another version or another name.')
        if found:
            return load(found[0])
    text = f'The mode "{name}" version {version} was not found.'
    if others:
        text += f' Versions found: {", ".join(sorted(others))}.'
    text += ' It must be in a folder with a file ' + FILE + ' inside: ' + ' or '.join(map(str, places(root)[:-1])) + '.'
    raise ModeProblem(text + ''.join(f'\n- {x}' for x in unreadable))


def find(value, root):
    """The mode chosen with ``value``: the accepted copy of the project in ``root``, or the one in the folders."""
    name, version = selection(value)
    return accepted(Path(root) / 'state', name, version) or search(root, name, version)


def available(root=None):
    """(newest version of each mode that can be used, Coding first; problems of the others)."""
    newest, problems = {}, []
    for place in places(root):
        for folder in _folders(place):
            try:
                mode = load(folder)
            except ModeProblem as ex:
                problems.append(str(ex))
                continue
            known = newest.get(mode.name)
            if known is None or version_key(mode.version) > version_key(known.version):
                newest[mode.name] = mode
    return sorted(newest.values(), key=lambda m: (m.name != DEFAULT, m.title.casefold())), problems


@functools.lru_cache(maxsize=None)
def coding():
    """The versions of Coding included in Orkestrator, the newest first."""
    found = [load(p) for p in _folders(INCLUDED) if p.name.rpartition('-')[0] == DEFAULT]
    return sorted(found, key=lambda m: version_key(m.version), reverse=True)


def standard(role, text):
    """``text`` is the one that Coding gives to ``role``: a file nobody changed, written by the project wizard."""
    return any(mode.texts[role] == text for mode in coding())


def notes(mode, root):
    """What a person should know about the mode in use: (level, text)."""
    out = []
    try:
        if search(root, mode.name, mode.version).sha != mode.sha:
            out.append(('WARN', f'The files of the mode {mode.label} changed after this project started to use it. The '
                                'project goes on with the earlier text. To use the new one, give it a new version.'))
    except ModeProblem:
        pass        # the accepted copy is enough
    for other in available(root)[0]:
        if other.name == mode.name and version_key(other.version) > version_key(mode.version):
            out.append(('INFO', f'A newer version of the mode {mode.title} is available: {other.version}. This project '
                                f'stays with {mode.version} until you write the new version where the mode is chosen '
                                '(project.json or the plan).'))
    return out
