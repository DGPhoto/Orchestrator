"""Project wizard: ``ork new-project`` and menu choice 8 (V06).

The wizard asks, in this order, with a default and a one-line explanation for each choice:
  1. project name;
  2. where the project is kept: GitHub (recommended), Google Drive (offered when found), or a
     folder on this computer. GitHub: paste the address of an existing repository (checked with
     ``git ls-remote``), or create one: with the GitHub CLI ``gh`` when it is signed in (private by
     default, explicit confirmation), otherwise step by step in the browser. The wizard proposes the
     sign-in (``gh auth login --web``) or says how to install ``gh``; after three addresses that
     cannot be used it goes on with a folder on this computer or stops with clear steps (V28). An
     empty repository gets a first version (the files of a folder, or a short README) so the engine
     can start;
  3. the AI assistants: which one writes the code and which one checks it. Coder and reviewer are
     always two separate assistants, even when they use the same program;
  4. how many coders work at the same time (1-3);
  5. the autonomy level (``autonomy`` in project.json);
  6. the automatic check run on every change.
Nothing is written, created online or published before the final confirmation. Files of the person
go online only after their own confirmation, given with the exact folder, address and list of files
in view. Every check is repeated just before the action it protects, because the computer can change
while the person answers (V32; the rules on files are in ``project_files.py``). Then the wizard
writes the instance folder (project.json, an empty plan.json, English instruction templates),
checks the settings with the engine's own validation and makes the new project the default one. At the
end it offers to stop the previous project, if it is still working, and to describe the first task.

With ``--name`` the wizard asks nothing (scripts and tests): every choice comes from the options
and every confirmation needs ``--yes`` (``--publish-files`` to put files online,
``--replace-damaged`` to replace a project whose settings are damaged). Programs, browser, Google Drive detection, input and output
come from ``commands.System``: tests never start a real AI assistant, GitHub tool or browser.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.config import ConfigError, ProjectConfig
from ..core.plan import AUTONOMY_LEVELS, DEFAULT_AUTONOMY
from ..core.storage import ENGINE_IDENTITY, GIT_OPTS, file_hash, folder_name, scan
from . import commands, home, project_files
from .commands import GIT_FIX, GIT_FIX_DEFAULT, Stop, engine_state, one_line, others_running, project_name
from .project_files import inside, plain_error, shown_names, typed_path

GITHUB_NEW = 'https://github.com/new'
GH_PAGE = 'https://cli.github.com'
# How to install the GitHub tool; on Linux by the package manager found on this computer.
GH_INSTALL = {'win32': 'winget install --id GitHub.cli -e', 'darwin': 'brew install gh'}
GH_INSTALL_LINUX = (('apt', 'sudo apt install gh'), ('dnf', 'sudo dnf install gh'),
                    ('pacman', 'sudo pacman -S github-cli'), ('zypper', 'sudo zypper install gh'))
GH_LOGIN = ('auth', 'login', '--web', '--hostname', 'github.com', '--git-protocol', 'https')
GH_LOGIN_SECONDS = 900          # a person signs in with the browser meanwhile
MAX_ADDRESS_TRIES = 3
PUBLIC_WARNING = 'Everyone on the internet will be able to see this project.'
GITHUB_LATER = ('To move to GitHub later: run ork new-project again, choose GitHub, and give this project folder when '
                'you are asked for the files you already have.')
MAX_CODERS = 3
DEFAULT_BRANCH = 'main'
CHECK_NAME = 'checks'
TEMPLATES = {'coder': 'templates/coder.md', 'reviewer': 'templates/reviewer.md'}
STORAGE_TEXT = {
    'github': 'GitHub (recommended): a private online copy of your project, with its whole history.',
    'gdrive': 'Google Drive: your project folder inside Google Drive, history kept on this computer.',
    'local': 'A folder on this computer: your project folder, history kept on this computer.',
}
AUTONOMY_TEXT = {
    'autonomous': 'asks you only when it is stuck or must decide something it cannot work out.',
    'balanced': 'also asks your approval before each finished task goes into your project.',
    'supervised': 'also asks your approval before it starts each task.',
}
AGENTS = {
    'codex': {'label': 'ChatGPT (Codex)', 'install': 'https://github.com/openai/codex', 'login': 'codex login'},
    'claude': {'label': 'Claude (Claude Code)', 'install': 'https://docs.claude.com/en/docs/claude-code',
               'login': 'claude, then type /login'},
}
AGENT_ORDER = ('codex', 'claude')
PREFERRED = {'coder': 'codex', 'reviewer': 'claude'}
README = '# {name}\n\nThis project is developed with Orchestrator.\n'
# Syntax check without writing any file (compileall would leave __pycache__ folders in the project).
SYNTAX_CHECK = ('import ast, pathlib, sys\n'
                'bad = 0\n'
                'for p in sorted(pathlib.Path(".").rglob("*.py")):\n'
                '    if ".git" in p.parts:\n'
                '        continue\n'
                '    try:\n'
                '        ast.parse(p.read_bytes(), str(p))\n'
                '    except (SyntaxError, ValueError) as ex:\n'
                '        print(f"{p}: {ex}")\n'
                '        bad = 1\n'
                'sys.exit(bad)\n')

CODER_TEMPLATE = """You are the developer of the project {{project}}.
Task {{task_id}}: {{title}}

What to do:
{{description}}

Goal: {{objective}}

Done when:
{{acceptance_criteria}}

References: {{references}}

You may change only these files and folders: {{allowed_paths}}. Changes anywhere else are undone.
Do not use git to commit or push, do not deploy anything, do not read passwords, keys or other secrets.
Never change a test just to make it pass.
{{dependency_note}}
Before asking for a decision, check whether the references and the project documents already answer it.

Decisions already taken:
{{decisions}}

Previous review:
{{gate_report}}

Last automatic checks:
{{last_validation}}
{{notices}}
{{status_protocol}}
"""

REVIEWER_TEMPLATE = """You are the independent reviewer of the project {{project}}.
Task {{task_id}}: {{title}}. Review the changes git diff {{base}}...{{candidate}} (exact version: {{candidate}}).

What had to be done:
{{description}}

Done when:
{{acceptance_criteria}}

Files and folders the developer could change: {{allowed_paths}}.
Do not change any file, do not commit or push, do not access passwords or keys.
The developer says the work is: {{agent_status}}. The evidence below was collected by Orchestrator.
Answer with a JSON object {"sha": "...", "verdict": "...", "report": "..."}; verdict is one of: {{verdicts}}.

Previous review:
{{gate_report}}

Evidence:
{{last_validation}}
"""


# --- options (non-interactive mode) ---------------------------------------------------------------

def add_options(sp):
    sp.add_argument('--name', help='project name; with it the wizard asks nothing')
    sp.add_argument('--storage', choices=('github', 'gdrive', 'local'))
    sp.add_argument('--project-dir', metavar='FOLDER',
                    help='project folder (gdrive/local); with github: files for the first version')
    sp.add_argument('--github-url', metavar='URL')
    sp.add_argument('--create-github-repo', action='store_true', help='create the repository with gh')
    sp.add_argument('--public', action='store_true', help='with --create-github-repo: public instead of private')
    sp.add_argument('--coder', choices=AGENT_ORDER)
    sp.add_argument('--reviewer', choices=AGENT_ORDER)
    sp.add_argument('--coders', type=int, metavar='N')
    sp.add_argument('--autonomy', choices=AUTONOMY_LEVELS)
    sp.add_argument('--validation', metavar='COMMAND', help='command run on every change')
    sp.add_argument('--instance-dir', metavar='FOLDER', help='where Orchestrator keeps this project')
    sp.add_argument('--yes', action='store_true', help='confirm folder creation and replacements')
    sp.add_argument('--publish-files', action='store_true',
                    help='confirm that the files of --project-dir are put in the online repository')
    sp.add_argument('--replace-damaged', action='store_true',
                    help='confirm the replacement of a project whose settings are damaged')


# --- helpers that touch the computer (all through ctx) -------------------------------------------

def _run(ctx, argv, timeout=60, cwd=None):
    """Run a program; None if it cannot be started or does not finish in time."""
    env = {**ctx.env, 'GIT_TERMINAL_PROMPT': '0'}
    try:
        return ctx.run(list(argv), capture_output=True, text=True, timeout=timeout,
                       stdin=subprocess.DEVNULL, env=env, **({'cwd': str(cwd)} if cwd else {}))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _output(result):
    if result is None:
        return ''
    return f"{getattr(result, 'stdout', '') or ''}\n{getattr(result, 'stderr', '') or ''}".strip()


def detect_agents(ctx):
    """AI assistants on this computer. Only version and sign-in status commands: no AI request."""
    found = {}
    for cli in AGENT_ORDER:
        path = ctx.which(cli)
        if not path:
            continue
        version = _run(ctx, [path, '--version'], 30)
        works = version is not None and version.returncode == 0
        signed_in = None  # unknown: Claude Code has no status command that costs nothing
        if cli == 'codex' and works:
            status = _run(ctx, [path, 'login', 'status'], 30)
            signed_in = status is not None and status.returncode == 0
        found[cli] = {'path': path, 'works': works, 'signed_in': signed_in,
                      'version': (_output(version).splitlines() or [''])[0][:80] if works else ''}
    return found


def project_id(name):
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:64].strip('-')
    return slug or 'project'


def normalize_url(text):
    """A repository address as typed or pasted, or None if it cannot be one."""
    url = (text or '').strip().strip('"\'').strip()
    if not url or any(c.isspace() for c in url):
        return None
    if re.match(r'^(www\.)?github\.com/', url, re.I):
        url = 'https://' + url
    if re.match(r'^(https?|ssh|file)://', url, re.I) or re.match(r'^[\w.-]+@[\w.-]+:', url):
        return url.rstrip('/')
    if Path(url).is_absolute() and Path(url).exists():
        return url  # a repository on this computer or on a shared disk
    return None


class Problem(str):
    """Plain English reason why a repository cannot be used. ``kind``: ``denied`` (this computer has no
    access), ``unsure`` (no access or no such repository: without a sign-in GitHub gives the same answer),
    ``missing``, ``network``, ``other``."""

    def __new__(cls, text, kind='other'):
        problem = super().__new__(cls, text)
        problem.kind = kind
        return problem


def remote_problem(text):
    """Plain English reason why ``git ls-remote`` failed (a Problem)."""
    t = text.lower()
    if any(k in t for k in ('authentication failed', 'permission denied', 'access denied',
                            'returned error: 403', 'invalid username or password')):
        return Problem('Access was denied. Sign in to GitHub on this computer with an account that can use this '
                       'repository, then try again.', 'denied')
    if any(k in t for k in ('could not read username', 'could not read password', 'terminal prompts disabled')):
        return Problem('Access was denied, or there is no repository at this address: GitHub gives the same answer in '
                       'both cases to a computer that is not signed in. Check the address first. If it is right, the '
                       'repository is private: sign in to GitHub on this computer, then try again.', 'unsure')
    if any(k in t for k in ('not found', 'does not exist', 'does not appear to be a git repository')):
        return Problem('This repository was not found. Check the address. If the repository is private, make sure '
                       'you are signed in to GitHub on this computer with an account that can see it.', 'missing')
    if any(k in t for k in ('could not resolve host', 'unable to access', 'timed out', 'network is unreachable',
                            'connection refused')):
        return Problem('GitHub could not be reached. Check the internet connection and try again.', 'network')
    return Problem('The repository could not be checked' + (f': {one_line(text, 200)}' if text else '.'))


def check_repository(ctx, git, url):
    """(info, problem): info = {'url', 'empty', 'branch'} when the repository can be read."""
    result = _run(ctx, [git, 'ls-remote', '--symref', url], 120)
    if result is None:
        return None, Problem('The repository could not be checked in time. Check the internet connection and try '
                             'again.', 'network')
    if result.returncode != 0:
        return None, remote_problem(_output(result))
    heads, others, symref = [], [], None
    for line in (result.stdout or '').splitlines():
        match = re.match(r'^ref:\s*refs/heads/(\S+)\s+HEAD$', line.strip())
        if match:
            symref = match.group(1)
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith('refs/heads/'):
            heads.append(parts[1][len('refs/heads/'):])
        elif len(parts) == 2 and parts[0] != 'ref:':
            others.append(re.sub(r'^refs/(tags/)?', '', parts[1]))
    if not heads and others:
        # Not empty: it holds saved versions, only without a branch (V32, V4RC14-X07).
        return None, Problem('This repository is not empty, but it has no branch to work on (it holds: '
                             + ', '.join(shown_names(others, 5)) + '). Nothing was changed in it. Create the branch '
                             'you want to use in that repository, or use an empty one.')
    if not heads:
        return {'url': url, 'empty': True, 'branch': DEFAULT_BRANCH}, None
    branch = symref if symref in heads else DEFAULT_BRANCH if DEFAULT_BRANCH in heads else heads[0]
    return {'url': url, 'empty': False, 'branch': branch}, None


def gh_ready(ctx):
    """Path of the GitHub CLI when it is installed and signed in, otherwise None."""
    gh = ctx.which('gh')
    if not gh:
        return None
    status = _run(ctx, [gh, 'auth', 'status'], 30)
    return gh if status is not None and status.returncode == 0 else None


def gh_install(ctx):
    """The command that installs the GitHub tool on this computer, or None."""
    if ctx.platform in GH_INSTALL:
        return GH_INSTALL[ctx.platform]
    return next((command for program, command in GH_INSTALL_LINUX if ctx.which(program)), None)


def gh_login(ctx, gh):
    """Sign in with the browser: the GitHub tool talks to the person directly (it shows a one-time code).
    True if the sign-in works at the end."""
    try:
        ctx.run([gh, *GH_LOGIN], timeout=GH_LOGIN_SECONDS, env=dict(ctx.env))
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return gh_ready(ctx) is not None and gh_link(ctx, gh)


def gh_link(ctx, gh):
    """Let git use the sign-in of the GitHub tool: Orchestrator works in the background and cannot ask."""
    result = _run(ctx, [gh, 'auth', 'setup-git', '--hostname', 'github.com'], 60)
    return result is not None and result.returncode == 0


REUSE = ('To go on, run this again and use that address: answer that you already have a repository, or '
         'add --github-url with the address.')


class Unsure(Stop):
    """It stopped, but something may already be online: never say that nothing was created."""


def maybe_created(name):
    return (f'The repository "{name}" may already exist on GitHub: look at https://github.com before trying '
            f'again. If it is there, {REUSE[0].lower()}{REUSE[1:]}')


def gh_create(ctx, gh, name, private=True):
    """(address, problem) of a new repository created with ``gh repo create``. A result that is not
    certain says so: the repository may exist."""
    result = _run(ctx, [gh, 'repo', 'create', name, '--private' if private else '--public'], 120)
    if result is None:
        return None, f'GitHub did not answer in time. {maybe_created(name)}'
    if result.returncode != 0:
        return None, 'GitHub could not create the repository' + (
            f': {one_line(_output(result), 200)}' if _output(result) else '.')
    match = re.search(r'https://github\.com/[^\s]+', _output(result))
    if not match:
        view = _run(ctx, [gh, 'repo', 'view', name, '--json', 'url', '--jq', '.url'], 60)
        match = re.search(r'https://github\.com/[^\s]+', _output(view))
    if not match:
        return None, (f'The repository "{name}" was created on GitHub, but its address could not be read. Copy it '
                      f'from the GitHub page. {REUSE}')
    return match.group(0).rstrip('/.') + '.git', None


def first_version(ctx, git, url, branch, source, name, expected=None):
    """Put a first version in an empty repository: the files of ``source`` or a short README.

    ``expected`` ({file: fingerprint}) is what the person agreed to publish: exactly those files with
    exactly that content go online, or nothing does."""
    changed = Stop(f'The files in {source} changed after you agreed to publish them, so nothing was put '
                   'online. Run this again to see the new list.', 1)
    with tempfile.TemporaryDirectory(prefix='ork-first-version-') as tmp:
        work = Path(tmp) / 'repo'
        work.mkdir()
        files = {} if source is None else scan(source)  # same exclusions as the project folder: no secrets, no .git
        if expected is not None and files != expected:
            raise changed
        for rel in sorted(files):
            target = work / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(Path(source) / rel, target)
            if file_hash(target) != files[rel]:
                raise changed
        if not files:
            (work / 'README.md').write_text(README.format(name=name), encoding='utf-8')
        identity = ('-c', f"user.name={ENGINE_IDENTITY['name']}", '-c', f"user.email={ENGINE_IDENTITY['email']}")
        for args in (['init', '-q', str(work)],
                     ['-C', str(work), 'symbolic-ref', 'HEAD', f'refs/heads/{branch}'],
                     ['-C', str(work), *GIT_OPTS, 'add', '-A'],
                     ['-C', str(work), *GIT_OPTS, *identity, 'commit', '-q', '--no-verify', '-m', 'First version']):
            result = _run(ctx, [git, *args], 300)
            if result is None or result.returncode != 0:
                raise Stop('The first version could not be put in the repository. git could not prepare it: '
                           f'{one_line(_output(result), 200)}', 1)
        # Again, just before publishing: the repository must still be empty.
        info, problem = check_repository(ctx, git, url)
        if problem or not info['empty']:
            raise Stop('The first version could not be put in the repository. '
                       + (problem or 'It is not empty any more: somebody else put files in it meanwhile. '
                                     'It was not changed.'), 1)
        result = _run(ctx, [git, '-C', str(work), 'push', '-q', url, f'HEAD:refs/heads/{branch}'], 300)
        if result is None:
            raise Unsure(f'The repository {url} did not answer in time: the first version may or may not be '
                         f'there. {REUSE}', 1)
        if result.returncode != 0:
            raise Stop(f'The first version could not be put in the repository. {remote_problem(_output(result))}', 1)
    return len(files)


def suggest_check(folder, python):
    """(name, command, explanation) of the automatic check proposed for the files in ``folder``."""
    names = set()
    if folder is not None:
        try:
            names = set(os.listdir(folder))
        except OSError:
            names = set()

    def text(name):
        try:
            return (Path(folder) / name).read_text(encoding='utf-8', errors='replace')
        except OSError:
            return ''
    tests_dir = next((d for d in ('tests', 'test') if d in names and (Path(folder) / d).is_dir()), None)
    if tests_dir or any(n.startswith('test_') and n.endswith('.py') for n in names):
        if names & {'pytest.ini', 'conftest.py'} or '[tool.pytest' in text('pyproject.toml') \
                or '[tool:pytest]' in text('setup.cfg'):
            return 'tests', [python, '-m', 'pytest', '-q'], 'run the tests of the project (pytest)'
        return 'tests', [python, '-m', 'unittest', 'discover', *(['-s', tests_dir] if tests_dir else [])], \
            'run the tests of the project (unittest)'
    return CHECK_NAME, [python, '-c', SYNTAX_CHECK], 'only a very basic check, that Python files have no syntax errors'


READ_STDIN = 'Read the instructions on standard input.'
# {program: (command of the coder, command of the reviewer)}. The coder changes files only in the folder
# it works in; the reviewer changes nothing (V28, V4UX-18).
#   codex   the sandbox of the program: workspace-write / read-only (as in the examples of the engine);
#   claude  acceptEdits: file changes are accepted in the working folder, anything else that needs a
#           permission is refused, because nobody can answer. dontAsk: only reading (files, git diff),
#           and the tools that change files are taken away whatever the settings of the person say.
AGENT_COMMANDS = {
    'codex': (['codex', 'exec', '--sandbox', 'workspace-write', '--output-last-message', '{output_file}', '-'],
              ['codex', 'exec', '--sandbox', 'read-only', '--output-schema', '{schema_file}',
               '--output-last-message', '{output_file}', '-']),
    # --disallowedTools takes every word up to the next option: it never comes just before the prompt.
    'claude': (['claude', '-p', '--output-format', 'json', '--permission-mode', 'acceptEdits', READ_STDIN],
               ['claude', '--disallowedTools', 'Edit,Write,NotebookEdit', '-p', '--output-format', 'json',
                '--permission-mode', 'dontAsk', READ_STDIN]),
}
ADAPTERS = {'codex': 'codex', 'claude': 'claude-code'}


def agent_config(cli, role, sessions):
    """Settings of one AI assistant. A review is always read-only; the assistant that only reviews has no
    command that can change files."""
    write, read = AGENT_COMMANDS[cli]
    agent = {'adapter': ADAPTERS[cli], 'command': list(write if role == 'coder' else read),
             'commands': {'review': list(read)}}
    agent['capabilities'] = ['code', 'review']
    agent['max_sessions'] = sessions
    agent['instructions'] = {'code': TEMPLATES['coder']} if role == 'coder' else {'review': TEMPLATES['reviewer']}
    return agent


def agent_ids(coder, reviewer):
    """Two different assistants, also when both use the same program."""
    if coder != reviewer:
        return coder, reviewer
    return f'{coder}-coder', f'{reviewer}-reviewer'


def build_project(answers):
    """project.json for the answers. Raises ValueError if coder and reviewer would be the same assistant."""
    coder_id, reviewer_id = agent_ids(answers['coder'], answers['reviewer'])
    if coder_id == reviewer_id:
        raise ValueError('coder and reviewer must be two different assistants')
    coders = answers['coders']
    data = {
        'schema_version': 1,
        'project': {'id': answers['id'], 'name': answers['name']},
        'autonomy': answers['autonomy'],
        'workers': {'development': coders},
        'agents': {coder_id: agent_config(answers['coder'], 'coder', coders),
                   reviewer_id: agent_config(answers['reviewer'], 'reviewer', 1)},
        'roles': {'coder': coder_id, 'reviewer': reviewer_id},
        'validation': {'steps': [{'name': answers['check_name'], 'command': answers['check']}]},
        'governance': {'humans': {'human': {'roles': ['operator']}}, 'plan_approvers': ['operator'],
                       'question_routing': {'default': 'operator'}},
    }
    if answers['storage'] == 'github':
        branch = answers['branch']
        data['repositories'] = {'app': {'url': answers['url'], 'base_branch': branch, 'push': True,
                                        'integration_branches': {branch: {}}}}
        data['storage'] = {'mode': 'github'}
    else:
        data['repositories'] = {'app': {'integration_branches': {DEFAULT_BRANCH: {}}}}
        data['storage'] = {'mode': answers['storage'], 'project_dir': str(answers['project_dir'])}
    return data


def split_windows(text):
    """Arguments of a command typed on Windows, with the rules Windows programs use: only double quotes
    group words; a backslash is an ordinary character unless it comes before a double quote (``\\\\"``
    ends with a backslash, ``\\"`` is a quote inside the argument). ValueError for a quote never closed."""
    args, i, n = [], 0, len(text)
    while True:
        while i < n and text[i] in ' \t\r\n':
            i += 1
        if i >= n:
            return args
        word, quoted = [], False
        while i < n and (quoted or text[i] not in ' \t\r\n'):
            slashes = 0
            while i < n and text[i] == '\\':
                slashes += 1
                i += 1
            if i < n and text[i] == '"':
                word.append('\\' * (slashes // 2 if args else slashes))  # the program name has no escapes
                if slashes % 2 and args:
                    word.append('"')
                elif quoted and args and text[i + 1:i + 2] == '"':
                    word.append('"')                                    # "" inside quotes is one quote
                    i += 1
                else:
                    quoted = not quoted
                i += 1
            else:
                word.append('\\' * slashes)
                if i < n and (quoted or text[i] not in ' \t\r\n'):
                    word.append(text[i])
                    i += 1
        if quoted:
            raise ValueError('No closing quotation')
        args.append(''.join(word))


# --- the wizard ----------------------------------------------------------------------------------

class Wizard:
    def __init__(self, a, ctx):
        from .menu import Menu
        self.a = a
        self.ctx = ctx
        self.io = Menu(a, ctx)
        self.scripted = getattr(a, 'name', None) is not None
        self.yes = bool(getattr(a, 'yes', False))
        self.answers = {}
        self.create_dir = False
        self.replace = False
        self.before = None
        self.drives = []
        self.new_repository = None
        self.manifest = None
        self.sign_in_offered = False
        self.online = ''  # what already exists online if the creation stops halfway

    def opt(self, name):
        return getattr(self.a, name, None)

    # input and output
    def say(self, text='', level=None):
        self.ctx.write(text, level)

    def explain(self, number, title, line):
        self.say('')
        self.say(f'{number}. {title}', 'INFO')
        self.say(f'   {line}')

    def ask(self, prompt, default=None):
        shown = f' [{default}]' if default else ''
        text = self.io.read(f'{prompt}{shown}: ')
        return text or (default or '')

    def yes_no(self, prompt, default=False):
        while True:
            hint = 'Y/n' if default else 'y/N'
            text = self.io.read(f'{prompt} Type y for yes, n for no [{hint}]: ').lower()
            if not text:
                return default
            if text in ('y', 'yes'):
                return True
            if text in ('n', 'no'):
                return False
            self.say('Type y for yes or n for no.', 'ERROR')

    def confirmed(self, prompt, scripted_hint):
        """Explicit confirmation; scripts confirm with --yes."""
        if self.scripted:
            if not self.yes:
                raise Stop(f'{scripted_hint} Add --yes to confirm. Nothing was created.', 1)
            return True
        return self.yes_no(prompt)

    def choose(self, what, choices, default):
        return self.io.ask_choice(what, choices, default)

    # the steps
    def run(self):
        ctx = self.ctx
        agents = detect_agents(ctx)
        if not agents:
            self.say('No AI assistant was found on this computer. Orchestrator needs at least one to write '
                     'and check the code.', 'WARN')
            for cli in AGENT_ORDER:
                info = AGENTS[cli]
                self.say(f"  {info['label']}: install it from {info['install']}, then sign in once ({info['login']}).")
            self.say('Then run this again: ork new-project (or menu choice 8). No project was created.')
            return 0
        if not self.scripted:
            self.say('A new project in 6 short steps. Press Enter to keep the suggestion in [brackets]. '
                     'Press Ctrl+C at any time to stop: nothing is created until you confirm at the end.')
        self.step_name()
        self.step_storage()
        self.step_agents(agents)
        self.step_coders()
        self.step_autonomy()
        self.step_check()
        if not self.summary():
            self.say('Nothing was created.')
            return 0
        return self.create()

    # 1) name and instance folder
    def step_name(self):
        while True:
            if self.scripted:
                name = self.opt('name').strip()
            else:
                self.explain(1, 'Project name', 'A short name you will recognise, for example "My app".')
                name = self.ask('Project name', 'My project').strip()
            if not name or len(name) > 100 or not name.isprintable():
                if self.scripted:
                    raise Stop('Write a project name of 1 to 100 letters, numbers or spaces.', 2)
                self.say('Write a name of 1 to 100 letters, numbers or spaces.', 'ERROR')
                continue
            pid = project_id(name)
            instance = typed_path(self.opt('instance_dir'), self.ctx) if self.opt('instance_dir') \
                else self.ctx.engine / 'instances' / pid
            instance = project_files.real(instance)  # the folder itself: a link never hides what it is
            if self.check_instance(instance):
                self.answers.update(name=name, id=pid, instance=instance)
                return
            if self.scripted:
                raise Stop('Nothing was created.', 1)

    def check_instance(self, instance):
        """True if the instance folder can be used (new, empty, or replacing with confirmation)."""
        reason = project_files.reserved_place(instance, self.ctx)
        if reason:
            raise Stop(f'{reason} It cannot hold a project. Choose an empty folder or another name. '
                       'Nothing was created.', 1)
        problem = project_files.folder_problem(instance)
        if problem:
            raise Stop(f'{problem} Choose another name or another place. Nothing was created.', 1)
        if not instance.exists():
            return True
        fixed = bool(self.opt('instance_dir'))  # the same folder whatever the name
        kind, foreign = project_files.look(instance)
        if kind == 'empty':
            return True
        if kind == 'other':
            # Only an Orchestrator project is ever replaced: other files are never moved.
            message = (f'The folder {instance} already has other files and is not an Orchestrator project. '
                       if not foreign else
                       f'The folder {instance} already has other files that are not part of an Orchestrator project '
                       f'({", ".join(shown_names(foreign, 5))}), so it is not an Orchestrator project that can be '
                       'replaced. ') + 'Choose an empty folder or another name.'
            if self.scripted or fixed:
                raise Stop(message + ' Nothing was created.', 1)
            self.say(message, 'ERROR')
            return False
        self.ensure_stopped(instance)
        before = project_files.fingerprint(instance)
        if kind == 'damaged':
            agreed = self.agree_damaged(instance)
        else:
            self.say(f'A project already exists in {instance}.', 'WARN')
            if self.scripted and not self.yes:
                raise Stop(f'A project already exists in {instance}. Add --yes to replace it (everything '
                           'in that folder, settings, tasks and history, is moved to a backup folder there), '
                           'or choose another name.', 1)
            agreed = self.scripted or self.yes_no(
                'Replace it? Everything in that folder (settings, tasks and history) is moved to a backup folder, '
                'and the new project starts empty.')
        if agreed:
            self.replace, self.before = True, before
            return True
        if fixed:
            raise Stop('Nothing was created. Choose another folder with --instance-dir.', 1)
        self.say('Choose another name.')
        return False

    def agree_damaged(self, instance):
        """A project whose settings cannot be read: never covered by a general yes."""
        self.say(f'There is a project in {instance}, but its settings (project.json) are missing or damaged. '
                 'You can correct them by hand and keep the project, or replace it with a new, empty one.', 'WARN')
        self.say('Replacing moves these to a backup folder there: ' + ', '.join(shown_names(sorted(
            p.name for p in instance.iterdir() if not p.name.startswith('backup-')), 12)))
        if not self.scripted:
            return self.yes_no('Replace the damaged project?')
        if not self.opt('replace_damaged'):
            raise Stop(f'The project in {instance} is damaged. Correct its project.json, add --replace-damaged to '
                       'replace it, or choose another name. Nothing was created.', 1)
        return True

    def ensure_stopped(self, instance):
        if engine_state(instance, self.ctx) != 'stopped':
            raise Stop(f'A project with this name is running in {instance}. Stop it first (ork stop), '
                       'or choose another name. Nothing was created.', 1)

    # 2) where the project is kept
    def step_storage(self):
        drives = self.drives = list(self.ctx.detect_drive() or [])
        choices = [('github', STORAGE_TEXT['github'])]
        if drives:
            choices.append(('gdrive', STORAGE_TEXT['gdrive']))
        choices.append(('local', STORAGE_TEXT['local']))
        if self.scripted:
            mode = self.opt('storage') or ('github' if self.opt('github_url') or self.opt('create_github_repo')
                                           else 'local')
        else:
            self.explain(2, 'Where your project is kept',
                         'Orchestrator keeps every approved version of your program there.')
            mode = self.choose('Where should the project be kept?', choices, 'github')
        self.answers['storage'] = mode
        if mode == 'github':
            self.step_github()
        else:
            self.step_folder(mode, drives)

    def step_folder(self, mode, drives):
        name = folder_name(self.answers['name'], self.answers['id'])
        if mode == 'gdrive':
            if not drives and not self.opt('project_dir'):
                raise Stop('Google Drive for desktop was not found on this computer. Install it and sign in, '
                           'or choose a folder on this computer.', 1)
            root = Path(drives[0]) if drives else None
            if len(drives) > 1 and not self.scripted:
                root = Path(self.choose('Which Google Drive?', [(d, d) for d in drives], drives[0]))
            default = root / name if root else None
        else:
            default = self.ctx.home / name
        instance = self.answers['instance']
        while True:
            if self.scripted:
                text = self.opt('project_dir') or str(default)
            else:
                self.say('Your project folder always holds the latest approved version of your program, as normal '
                         'files. It can be a folder you already have or a new one.')
                text = self.ask('Project folder', str(default))
            folder = typed_path(text, self.ctx)
            problem = self.place_problem(folder, instance)
            if problem:
                if self.scripted:
                    raise Stop(problem + ' Choose another folder.', 2)
                self.say(problem + ' Choose another folder.', 'ERROR')
                continue
            if mode == 'gdrive' and drives and not any(inside(folder, d) for d in drives):
                self.say('This folder is not inside Google Drive, so it will not be copied online.', 'WARN')
            if folder.is_dir():
                if any(folder.iterdir()):
                    self.say(f'This folder already has files: they become the first version of the project ({folder}).')
                self.create_dir = False
                break
            if self.confirmed(f'{folder} does not exist. Create it?', f'The folder {folder} does not exist.'):
                self.create_dir = True
                break
        self.answers['project_dir'] = folder
        self.answers['files'] = folder

    def place_problem(self, folder, instance):
        """Why ``folder`` cannot be the folder with the person's project files, or None."""
        if inside(folder, instance):
            return 'The project folder cannot be inside the folder where Orchestrator keeps its own files.'
        reserved = project_files.reserved_place(folder, self.ctx, self.drives)
        if reserved:
            return reserved + ' Use a folder that holds only this project.'
        if inside(instance, folder):
            return f'{folder} contains the folder where Orchestrator keeps its own files.'
        return project_files.folder_problem(folder)

    def git(self):
        git = self.ctx.which('git')
        if not git:
            raise Stop('git is missing. Orchestrator uses it to keep the versions of your project. '
                       + GIT_FIX.get(self.ctx.platform, GIT_FIX_DEFAULT) + ', then run this again.', 1)
        return git

    def step_github(self):
        git = self.git()
        info = None
        if self.scripted:
            if self.opt('github_url'):
                url = normalize_url(self.opt('github_url'))
                if not url:
                    raise Stop(f'"{self.opt("github_url")}" is not a repository address. Copy it from the '
                               'GitHub page, for example https://github.com/your-name/your-project', 2)
                info, problem = check_repository(self.ctx, git, url)
                if problem:
                    raise Stop(problem, 1)
            elif self.opt('create_github_repo'):
                info = self.create_with_gh(git)
                if info is None:
                    raise Stop('The GitHub tool (gh) is not installed or not signed in. Create the repository on '
                               f'{GITHUB_NEW}, then use --github-url.', 1)
            else:
                raise Stop('With GitHub, add --github-url (an existing repository) or --create-github-repo.', 2)
        else:
            self.say('Your project goes in a GitHub repository (an online project space). Only you can see a '
                     'private repository.')
            has = self.choose('Do you already have a repository for this project?',
                              [('paste', 'Yes: I will paste its address'),
                               ('new', 'No: create a new one now')], 'new')
            if has == 'new':
                self.offer_sign_in()
                info = self.create_with_gh(git)
                if info is None:
                    self.guide_browser()
            if info is None:
                info = self.ask_address(git)
            if info is None:
                return self.leave_github()
        self.answers.update(url=info['url'], branch=info['branch'], empty=info['empty'])
        self.answers['files'] = None
        if info['empty']:
            self.first_version_source()

    def offer_sign_in(self):
        """Take the person through the sign-in to GitHub, once. True if this computer is signed in now."""
        if gh_ready(self.ctx):
            return True
        if self.sign_in_offered:
            return False
        self.sign_in_offered = True
        gh = self.ctx.which('gh')
        if not gh:
            install = gh_install(self.ctx)
            self.say('Orchestrator needs to be signed in to GitHub on this computer. The easiest way is the free '
                     'GitHub tool (gh), which was not found here:', 'WARN')
            self.say(f'  1. Install it: {install + "  (or from " + GH_PAGE + ")" if install else GH_PAGE}')
            self.say('  2. Open a new terminal window and sign in: gh auth login --web')
            self.say('  3. Run this again: ork new-project')
            self.say('You can also go on now, or keep the project on this computer and move to GitHub later.')
            return False
        self.say('The GitHub tool (gh) is on this computer, but it is not signed in.', 'WARN')
        if not self.yes_no('Sign in to GitHub now? Your browser opens and shows you what to do; Orchestrator then '
                           'uses this sign-in to save your project.', default=True):
            return False
        if gh_login(self.ctx, gh):
            self.say('You are signed in to GitHub.', 'OK')
            return True
        self.say('The sign-in did not finish. You can try again later in a terminal window with: gh auth login --web',
                 'WARN')
        return False

    def leave_github(self):
        """The way out when GitHub cannot be used now: the project never ends in a dead end."""
        choices = [('local', 'Keep the project in a folder on this computer for now')]
        if self.drives:
            choices.append(('gdrive', 'Keep the project in Google Drive for now'))
        choices.append(('stop', 'Stop here and set up GitHub first'))
        mode = self.choose('How do you want to go on without GitHub?', choices, 'local')
        if mode == 'stop':
            raise Stop('Nothing was created. Before you try again: 1) open https://github.com in your browser, sign in '
                       'and look for your repository; 2) sign in on this computer (gh auth login --web; the tool is at '
                       f'{GH_PAGE}); 3) run: ork new-project', 1)
        self.say(GITHUB_LATER)
        self.answers['storage'] = mode
        return self.step_folder(mode, self.drives)

    def create_with_gh(self, git):
        """Agree on a new repository made with gh; it is created only after the final confirmation.
        None: gh missing, not signed in or declined."""
        gh = gh_ready(self.ctx)
        if not gh:
            return None
        name = self.answers['id']
        if self.scripted:
            private = not self.opt('public')
            if not private:
                self.say(PUBLIC_WARNING, 'WARN')
        else:
            private = self.choose('Who can see the new repository?',
                                  [('private', 'Only you (private)'), ('public', 'Everybody (public)')],
                                  'private') == 'private'
            if not private:
                self.say(PUBLIC_WARNING, 'WARN')
                if not self.yes_no('Do you really want a public project?'):
                    self.say('The repository will be private: only you can see it.')
                    private = True
        kind = 'private' if private else 'public'
        if not self.confirmed(f'Create the {kind} repository "{name}" on your GitHub account? (It is created at the '
                              'end, when you confirm the whole project.)',
                              f'Creating the {kind} repository "{name}" on GitHub needs a confirmation.'):
            return None
        self.new_repository = {'gh': gh, 'name': name, 'private': private, 'kind': kind}
        return {'url': None, 'branch': DEFAULT_BRANCH, 'empty': True}

    def create_repository(self):
        """Create the agreed repository now. From here on every message says that it exists."""
        new = self.new_repository
        self.say('Creating the repository on GitHub...')
        self.online = maybe_created(new['name'])
        url, problem = gh_create(self.ctx, new['gh'], new['name'], new['private'])
        if problem:
            self.online = ''  # the reason already says what is on GitHub
            raise (Unsure if REUSE[1:] in problem else Stop)(problem, 1)
        self.online = f'The repository {url} was created on GitHub and is still there. {REUSE}'
        self.answers['url'] = url
        self.say(f'The repository was created: {url}', 'OK')
        _, problem = check_repository(self.ctx, self.git(), url)
        if getattr(problem, 'kind', None) in ('denied', 'unsure', 'missing'):
            # gh is signed in but git does not use that sign-in: the first version could not be saved.
            self.say('Letting Orchestrator use your GitHub sign-in to save this project...')
            gh_link(self.ctx, new['gh'])

    def repository_text(self):
        new = self.new_repository
        return self.answers['url'] or f'a new {new["kind"]} repository "{new["name"]}" on your GitHub account'

    def guide_browser(self):
        name = self.answers['id']
        self.say('Create the repository on the GitHub page. Fill it in like this:')
        self.say(f'  - Repository name: {name}')
        self.say('  - Choose "Private"')
        self.say('  - Do NOT add a README, a .gitignore or a license (Orchestrator adds the first version)')
        self.say('  - Press "Create repository", then copy the address shown on the next page')
        if self.ctx.open_url(GITHUB_NEW):
            self.say(f'The page {GITHUB_NEW} was opened in your browser.')
        else:
            self.say(f'Open this page in your browser: {GITHUB_NEW}', 'WARN')

    def ask_address(self, git):
        """The repository to use, or None after MAX_ADDRESS_TRIES wrong addresses or on request."""
        for left in range(MAX_ADDRESS_TRIES - 1, -1, -1):
            text = self.io.read('Paste the repository address here (for example https://github.com/your-name/'
                                'your-project), or type 1 to go on without GitHub for now: ')
            if text == '1':
                return None
            info = self.paste_address(git, text)
            if info is not None:
                return info
            if left:
                self.say(f'You can try {left} more time{"s" if left > 1 else ""}.')
        return None

    def paste_address(self, git, text):
        url = normalize_url(text)
        if not url:
            self.say('This is not a repository address. Copy it from the GitHub page, for example '
                     'https://github.com/your-name/your-project', 'ERROR')
            return None
        self.say('Checking the repository...')
        if self.ctx.platform == 'win32':
            self.say('If a GitHub sign-in window appears, complete it.')
        info, problem = check_repository(self.ctx, git, url)
        if problem and problem.kind in ('denied', 'unsure') and self.repair_access(url):
            info, problem = check_repository(self.ctx, git, url)
        if problem and problem.kind == 'unsure' and gh_ready(self.ctx):
            problem = Problem('Your GitHub account cannot see a repository at this address. Check the address, or ask '
                              'the owner of the repository to give you access.', 'missing')
        if problem:
            self.say(problem, 'ERROR')
            return None
        self.say('The repository can be used.' + (' It is empty: Orchestrator will put a first version in it.'
                                                  if info['empty'] else ''), 'OK')
        return info

    def repair_access(self, url):
        """No access to a repository on GitHub: sign in, or let git use the sign-in that is already there.
        True if it is worth checking the address again."""
        if not re.match(r'^https?://([^/@]*@)?(www\.)?github\.com/', url, re.I):
            return False
        gh = gh_ready(self.ctx)
        if not gh:
            return self.offer_sign_in()
        if self.sign_in_offered:
            return False
        self.sign_in_offered = True
        return self.yes_no('You are signed in to GitHub with the GitHub tool (gh), but git does not use that sign-in '
                           'yet. Let it use it?', default=True) and gh_link(self.ctx, gh)

    def first_version_source(self):
        if self.scripted:
            text = self.opt('project_dir') or ''
        else:
            self.say('The repository is empty. Orchestrator puts a first version in it so it can start working.')
            text = None
        while True:
            if text is None:
                text = self.io.read('If you already have files for this project, type their folder; press Enter '
                                    'to start with a short description file (README): ')
            if not text.strip().strip('"\''):
                self.answers['files'] = None
                return
            folder = typed_path(text, self.ctx)
            problem = self.place_problem(folder, self.answers['instance'])
            if not problem and not folder.is_dir():
                problem = f'The folder {folder} was not found.'
            if not problem:
                self.answers['files'] = folder
                return
            if self.scripted:
                raise Stop(problem + ' Nothing was created.', 2)
            self.say(problem, 'ERROR')
            text = None

    def agree_to_publish(self):
        """Files of the person go online only after a yes of its own, with everything in view."""
        source = self.answers.get('files')
        if self.answers['storage'] != 'github' or not self.answers['empty'] or source is None:
            return True
        files = scan(source)
        self.manifest = files
        if not files:
            self.say(f'  No files to publish were found in {source}: the first version is a short README.')
            return True
        real = project_files.real(source)
        size = sum(os.path.getsize(Path(source) / rel) for rel in files)
        self.say('')
        self.say('These files of yours will be put online:', 'WARN')
        self.say(f'  From the folder: {source}' + (f' (really {real})' if real != source else ''))
        self.say(f'  To: {self.repository_text()}')
        self.say(f'  Files: {len(files)} ({max(1, round(size / 1024))} KB)')
        for line in shown_names(sorted(files)):
            self.say(f'    {line}')
        public = self.new_repository is not None and not self.new_repository['private']
        self.say('  Everybody on the Internet will be able to read them.' if public
                 else '  Everybody who can open that repository will be able to read them.', 'WARN' if public else None)
        if not self.scripted:
            return self.yes_no(f'Put these {len(files)} files online?')
        if not self.opt('publish_files'):
            raise Stop(f'Putting the {len(files)} files of {source} online needs its own confirmation: add '
                       '--publish-files. Nothing was created or published.', 1)
        return True

    # 3) AI assistants
    def step_agents(self, agents):
        found = [cli for cli in AGENT_ORDER if cli in agents]
        if not self.scripted:
            self.explain(3, 'AI assistants', 'One assistant writes the code (coder), another one checks it '
                                             '(reviewer).')
        for cli in found:
            info = agents[cli]
            note = '' if info['works'] else ' (it did not answer: check that it is installed correctly)'
            if info['signed_in'] is False:
                note += f" (not signed in: sign in with: {AGENTS[cli]['login']})"
            elif info['signed_in'] is None and info['works']:
                note += f" (make sure you signed in once: {AGENTS[cli]['login']})"
            self.say(f"Found: {AGENTS[cli]['label']}{note}", 'OK' if info['works'] else 'WARN')
        coder_default = PREFERRED['coder'] if PREFERRED['coder'] in found else found[0]
        others = [c for c in found if c != coder_default]
        reviewer_default = PREFERRED['reviewer'] if PREFERRED['reviewer'] in others else (others or found)[0]
        labels = [(cli, AGENTS[cli]['label']) for cli in found]
        if self.scripted:
            coder = self.opt('coder') or coder_default
            reviewer = self.opt('reviewer') or (reviewer_default if coder == coder_default
                                               else next((c for c in found if c != coder), coder))
            for cli in (coder, reviewer):
                if cli not in found:
                    raise Stop(f'{AGENTS[cli]["label"]} was not found on this computer.', 1)
        else:
            if len(found) == 1:
                self.say(f"Only {AGENTS[found[0]]['label']} was found: it works as two separate assistants, one "
                         'writes the code and the other one checks it.')
            coder = self.choose('Which assistant writes the code?', labels, coder_default)
            reviewer = self.choose('Which assistant checks the code?', labels,
                                   reviewer_default if coder == coder_default
                                   else next((c for c in found if c != coder), coder))
            if coder == reviewer and len(found) > 1:
                self.say('The same program does both jobs, as two separate assistants. A different program '
                         'usually checks the work more independently.', 'WARN')
        self.answers.update(coder=coder, reviewer=reviewer)

    # 4) coders at the same time
    def step_coders(self):
        if self.scripted:
            count = 1 if self.opt('coders') is None else self.opt('coders')
            if not 1 <= count <= MAX_CODERS:
                raise Stop(f'--coders: write a number from 1 to {MAX_CODERS}.', 2)
        else:
            self.explain(4, 'Coders at the same time', 'More coders finish sooner, but use up your AI '
                                                      'subscription faster. One reviewer checks all their work.')
            count = int(self.choose('How many coders should work at the same time?',
                                    [(str(n), str(n) + (' (uses the subscription faster)' if n > 1 else ''))
                                     for n in range(1, MAX_CODERS + 1)], '1'))
        self.answers['coders'] = count

    # 5) autonomy
    def step_autonomy(self):
        if self.scripted:
            level = self.opt('autonomy') or DEFAULT_AUTONOMY
        else:
            self.explain(5, 'How much Orchestrator asks you', 'Choose how often it stops to ask your permission. '
                                                               'You can change this later in Project settings.')
            level = self.choose('How much should Orchestrator ask you before going ahead?',
                                [(lvl, f'{lvl}: {AUTONOMY_TEXT[lvl]}') for lvl in AUTONOMY_LEVELS], DEFAULT_AUTONOMY)
        self.answers['autonomy'] = level

    # 6) automatic check
    def step_check(self):
        python = self.ctx.python
        name, command, what = suggest_check(self.answers.get('files'), python)
        if self.scripted:
            if self.opt('validation'):
                name, command = CHECK_NAME, self.split(self.opt('validation'))
                what = ' '.join(command)
                if not command:
                    raise Stop('--validation: write the command to run, for example "python -m pytest".', 2)
        else:
            self.explain(6, 'Automatic check', 'Orchestrator runs it on every change before it is reviewed.')
            if name == CHECK_NAME:
                self.say('   No tests were found in this project. The suggested check only looks for typing mistakes in '
                         'Python files: it does not tell you that the program works, and it always passes when there '
                         'are no Python files. If you have a better command, type it now; you can also change it later.')
            choice = self.choose('Which check should run?',
                                 [('suggested', f'Suggested: {what}'), ('own', 'My own command')], 'suggested')
            while choice == 'own':
                own = self.split(self.io.read('Type the command (for example: python -m pytest): '))
                if own:
                    name, command, what = CHECK_NAME, own, ' '.join(own)
                    break
                self.say('The command cannot be empty, and every quote must be closed.', 'ERROR')
        self.answers.update(check_name=name, check=command, check_text=what)

    def split(self, text):
        try:
            command = split_windows(text or '') if self.ctx.platform == 'win32' else shlex.split(text or '')
        except ValueError:
            return []
        return command if command and command[0].strip() else []

    # summary and creation
    def summary(self):
        ans = self.answers
        self.say('')
        self.say('Your new project:', 'INFO')
        self.say(f"  Name: {ans['name']}")
        if ans['storage'] == 'github':
            extra = ' (empty: a first version will be put in it)' if ans['empty'] else ''
            self.say(f"  Kept on GitHub: {self.repository_text()}{extra}")
        else:
            where = 'Google Drive' if ans['storage'] == 'gdrive' else 'this computer'
            self.say(f"  Project folder ({where}): {ans['project_dir']}" + (' (new)' if self.create_dir else ''))
        self.say(f"  Writes the code: {AGENTS[ans['coder']]['label']}   Checks the code: "
                 f"{AGENTS[ans['reviewer']]['label']}")
        self.say(f"  Coders at the same time: {ans['coders']}")
        self.say(f"  How much it asks you: {ans['autonomy']}, {AUTONOMY_TEXT[ans['autonomy']]}")
        self.say(f"  Automatic check: {ans['check_text'][:100]}")
        self.say(f"  Orchestrator's files for this project: {ans['instance']}")
        if self.replace:
            self.say('  The project that is there now is moved to a backup folder.', 'WARN')
        if not self.agree_to_publish():
            return False
        if self.scripted:
            return True
        return self.yes_no('Create the project?', default=True)

    def create(self):
        dest = project_files.Destination(self.answers['instance'], self.ctx, self.replace, self.before)
        try:
            self.build(dest)
        except BaseException as ex:
            restored = dest.rollback()
            notes = [] if restored or not dest.backup_dir else [
                f'Some files of the old project could not be put back: they are in {dest.backup_dir}.']
            if self.online or isinstance(ex, Unsure):
                notes.append(f'No project was created on this computer. {self.online}'.strip())
            else:
                notes.append('Nothing was created.')
            if isinstance(ex, Stop):
                raise Stop(' '.join([str(ex), *notes]), ex.code) from ex
            if isinstance(ex, OSError):
                where = f' ({ex.filename})' if ex.filename else ''
                raise Stop(' '.join([f'The project could not be created: {plain_error(ex)}{where}. Correct this, then '
                                     'run this again.', *notes]), 1) from ex
            if isinstance(ex, ConfigError):  # never expected: the same check passed before writing
                raise Stop(' '.join([f'The settings could not be prepared ({one_line(ex)}).', *notes]), 1) from ex
            if isinstance(ex, KeyboardInterrupt) and (self.online or not restored):
                self.say('')
                self.say(' '.join(notes), 'WARN')
            raise
        return self.finished(dest)

    def texts(self):
        return {TEMPLATES['coder']: CODER_TEMPLATE, TEMPLATES['reviewer']: REVIEWER_TEMPLATE,
                'plan.json': json.dumps({'schema_version': 1, 'tasks': []}, indent=2) + '\n',
                'project.json': json.dumps(build_project(self.answers), indent=2, ensure_ascii=False) + '\n'}

    def build(self, dest):
        """Everything that can fail on this computer comes before anything online, which cannot be undone;
        each check is repeated just before the action it protects."""
        ans = self.answers
        github = ans['storage'] == 'github'
        if self.new_repository:  # the real address comes later: the other settings are checked now
            ans['url'] = f"https://github.com/new/{ans['id']}.git"
        ProjectConfig(json.loads(self.texts()['project.json']), dest.path)
        dest.open()
        dest.prepare(self.texts())
        if not github:
            self.check_project_dir()
        if self.new_repository:
            ans['url'] = None
            if self.manifest is not None and scan(ans['files']) != self.manifest:
                raise Stop(f"The files in {ans['files']} changed after you agreed to publish them. Run this again to "
                           'see the new list.', 1)
            dest.check()
            self.create_repository()
            dest.prepare(self.texts())
        if github and ans['empty']:
            self.say('Putting a first version in the repository...')
            dest.check()
            before = self.online
            self.online = before or f"The first version may already be in the repository {ans['url']}. {REUSE}"
            try:
                count = first_version(self.ctx, self.git(), ans['url'], ans['branch'], ans.get('files'), ans['name'],
                                      **({} if self.manifest is None else {'expected': self.manifest}))
            except Stop:  # the reason says what is online
                self.online = before
                raise
            self.online = f"The first version is already in the repository {ans['url']}. {REUSE}"
            self.say(f'First version saved ({count} files).' if count else 'First version saved (README).', 'OK')
        if not github:
            self.check_project_dir()
            if self.create_dir:
                dest.make_folder(ans['project_dir'])
        dest.check()  # the steps above can take minutes
        if self.replace:
            dest.backup()
        dest.publish()
        dest.done()

    def check_project_dir(self):
        """The project folder still is as the person saw it."""
        folder = self.answers['project_dir']
        problem = self.place_problem(folder, self.answers['instance'])
        if not problem and os.path.lexists(folder) == self.create_dir:
            problem = f'The folder {folder} ' + ('was created' if self.create_dir else 'disappeared') \
                + ' while you were answering.'
        if problem:
            raise Stop(problem + ' Run this again.', 1)

    def running_before(self, others):
        """Projects that are working while the new one takes their place as default project: without a word
        they would go on unseen, and ork stop would not find them (V28, V4UX-09)."""
        for other in others:
            name = project_name(other)
            how = f'ork stop --instance "{other}"'
            self.say(f'The project "{name}" is still running.', 'WARN')
            if self.scripted or not self.yes_no('Stop it now? Work in progress finishes first; nothing is lost.'):
                self.say(f'It goes on working. Stop it when you want with: {how}')
                continue
            try:
                commands.cmd_stop(argparse.Namespace(instance=str(other), now=False, wait=600.0), self.ctx)
            except (Stop, OSError) as ex:
                self.say(f'It could not be stopped now: {plain_error(ex) if isinstance(ex, OSError) else ex} '
                         f'Try again with: {how}', 'WARN')

    def first_task(self):
        """Offer to describe the first task. The project exists: nothing here can undo it. True if saved."""
        from .menu import Menu
        instance = self.answers['instance']
        try:
            self.say('')
            if not self.yes_no('Your project has no tasks yet. Describe the first piece of work now?', default=True):
                return False
            Menu(argparse.Namespace(instance=str(instance)), self.ctx).do_new_task()
        except (EOFError, KeyboardInterrupt):
            self.say('')
        except (Stop, OSError) as ex:
            self.say(f'The task was not saved: {plain_error(ex) if isinstance(ex, OSError) else ex}', 'WARN')
        return bool(commands.tasks_to_approve(instance))

    def finished(self, dest):
        """Everything after the creation. Whatever happens here, the project was created."""
        ans = self.answers
        others = others_running(ans['instance'], self.ctx)  # before the previous default project is forgotten
        if self.replace:
            self.say(f'The old project (settings, tasks and history) was moved to {dest.backup_dir}.')
        try:
            home.set_default_instance(self.ctx.settings, ans['instance'])
            default = True
        except OSError as ex:
            default = False
            self.say(f'The project was created, but it could not be made your default project: {plain_error(ex)}. '
                     f"Use it with: ork --instance \"{ans['instance']}\"", 'WARN')
        self.say('')
        self.say(f"The project \"{ans['name']}\" was created" + (' and is now your default project.' if default else '.'),
                 'OK')
        if ans['storage'] != 'github' and not self.ctx.which('git'):
            self.say('git is missing: Orchestrator needs it to keep the versions. '
                     + GIT_FIX.get(self.ctx.platform, GIT_FIX_DEFAULT), 'WARN')
        try:
            self.running_before(others)
        except (EOFError, KeyboardInterrupt):
            self.say('')
        start = 'Start working: ork start (or menu choice 1).'
        if not self.scripted and self.first_task():
            self.say(f'Next step: {start[0].lower()}{start[1:]}')
            return 0
        self.say('Next steps:')
        self.say('  1. Describe the first piece of work: ork task add (or ork menu, then choice 6, New task).')
        self.say(f'  2. {start}')
        return 0


def cmd_new_project(a, ctx):
    try:
        return Wizard(a, ctx).run()
    except EOFError:  # closed window or end of a script, before the final confirmation
        ctx.write('')
        ctx.write('No more answers were given. Nothing was created.', 'WARN')
        return 1
    except OSError as ex:  # while looking at folders, before anything is created
        where = f' ({ex.filename})' if ex.filename else ''
        raise Stop(f'The project cannot be created: {plain_error(ex)}{where}. Nothing was created.', 1) from ex
