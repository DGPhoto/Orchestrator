"""Configurazione del progetto (project.json): caricamento, valori predefiniti, validazione.

Le credenziali non stanno nella configurazione: solo nomi di variabili d'ambiente o directory
di autenticazione già configurate dagli strumenti (es. `env.set_from_env`).
"""
import copy
import json
import math
import re
from pathlib import Path

from .util import OrchestratorError, safe_name
from . import modes
from . import storage as _storage
from .plan import AUTONOMY_LEVELS
from .roles import AUTHOR, EARLIER_AUTHOR, ROLE_NAMES, canonical_keys, canonical_role, two_names
from .procs import secret_like_name

# Marker read by `ork doctor` (V33): the reason a name is refused in env.set.
SECRET_IN_ENV_SET = ('the name looks like a secret: env.set also reaches the checks; '
                     'use env.agent_private')


class ConfigError(OrchestratorError):
    """``fields``: the settings that are missing or wrong, for example ``agents.a.command`` (V38). The
    simple commands show them instead of the text, which is written for the technical log."""

    def __init__(self, message, problems=()):
        super().__init__(message)
        self.fields = list(dict.fromkeys(filter(None, map(_field_of, problems))))


class _Problem(str):
    """The text of a problem that does not start with the name of its setting."""
    field = None


def _problem(field, text):
    problem = _Problem(text)
    problem.field = field
    return problem


def _field_of(problem):
    """The setting a problem is about: given by ``_problem``, or the text before the first ": "."""
    field = getattr(problem, 'field', None)
    if field is None:
        field = str(problem).partition(': ')[0]
        if field.partition('.')[0] not in (*SETTINGS_GROUPS, ROOT_FIELD):
            return None
    return field


class IdentityError(ConfigError):
    """Identity unknown (roles is None) or without an authorized role; the text stays the 3.x one."""

    def __init__(self, message, who, roles=None):
        super().__init__(message)
        self.who = who
        self.roles = roles


class RestartRequired(ConfigError):
    """Valid settings that a running engine cannot adopt (V12). ``restart``: {setting: reason}."""

    def __init__(self, restart):
        self.restart = restart
        self.summary = ('These settings change only with a restart: '
                        + '; '.join(f'{name} ({why})' for name, why in restart.items())
                        + '. Nothing in the file was applied. Run: ork stop, then: ork start')
        super().__init__('Change not possible while running: ' + ', '.join(restart) + '. ' + self.summary,
                         [f'{name}: ' for name in restart])


class ReloadBlocked(ConfigError):
    """The settings are refused because of something outside project.json (the plan, an instructions
    file): they are checked again without a new edit (V12)."""


class ModeNotUsable(ReloadBlocked):
    """The mode chosen in project.json or in the plan cannot be used (V51). The text is for the person."""

    def __init__(self, reason):
        super().__init__(str(reason), ['mode: '])
        self.summary = f'The new settings were not applied; the previous ones remain in use. {reason}'


VERDICTS = ('APPROVED', 'CHANGES_REQUIRED', 'VERIFICATION_PENDING', 'STOP')

DEFAULTS = {
    'schema_version': 1,
    'workers': {'development': 1, 'validation': 1, 'max_unreviewed_candidates': 1},
    'develop': {'stall_limit': 3, 'no_change_limit': 2, 'report_window_chars': 18000,
                'evidence_window_chars': 22000, 'protocol_error_limit': 3},
    'review': {'max_fix_rounds': 6, 'publish_reports': False,
               'verdict_labels': {'APPROVED': 'APPROVED', 'CHANGES_REQUIRED': 'CHANGES REQUIRED',
                                  'VERIFICATION_PENDING': 'VERIFICATION PENDING', 'STOP': 'STOP'}},
    'validation': {'timeout_seconds': 900, 'steps': [], 'pre_steps': [], 'max_consecutive_failures': 3},
    'limits': {'development_hours': None, 'reviews': None, 'agent_sessions': None, 'cost_usd': None,
               'window_hours': None, 'session_wall_hours': None},
    'network': {'retry_delays_seconds': [15, 30, 60, 120, 300, 300, 300, 300, 300, 300, 600, 600],
                'git_timeout_seconds': 120},
    'env': {'remove_prefixes': [], 'remove': [], 'agent_private': {}, 'set': {}},
    'governance': {'humans': {}, 'question_routing': {'default': 'operator'},
                   'plan_approvers': ['operator'], 'operator_roles': ['operator']},
    'logging': {'max_bytes': 10 * 1024 * 1024, 'keep_archives': None, 'level': 'INFO'},
    'notifications': {'command': None, 'events': ['question', 'service_requires_human', 'safe_mode',
                                                   'plan_complete', 'budget']},
    'monitoring': {'loop_seconds': 5, 'report_every_seconds': 15},
    'scheduling': {'step_order': ['integrate', 'review', 'publish', 'develop']},
}

ROOT_FIELD = 'project.json'
SETTINGS_GROUPS = (*DEFAULTS, 'project', 'repositories', 'agents', 'roles', 'storage', 'autonomy', 'mode')

AGENT_DEFAULTS = {
    'adapter': 'command', 'command': [], 'model': None, 'model_args': ['--model', '{model}'],
    'timeout_seconds': 2700, 'max_sessions': 1, 'capabilities': ['code', 'review'],
    'input': 'stdin', 'instructions': {}, 'git_identity': None,
    'quota': {'backoff_seconds': [900, 1800, 3600, 7200], 'alarm_after_hours': 6},
    'error_patterns': {}, 'cost_limit_usd': None, 'workdir': 'task', 'structured_output': 'auto',
}

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$')


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _valid_command(command):
    return (isinstance(command, list) and bool(command)
            and all(isinstance(arg, str) and '\x00' not in arg for arg in command)
            and bool(command[0]))


def _nonnegative(value):
    return type(value) in (int, float) and 0 <= value < float('inf')


def _positive(value):
    return _nonnegative(value) and value > 0


def _strings(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def _count(minimum):
    return lambda value: type(value) is int and value >= minimum


def _delays(value):
    return isinstance(value, list) and all(map(_nonnegative, value))


def _optional(check):
    return lambda value: value is None or check(value)


def _string(value):
    return isinstance(value, str)


def _git_identity(value):
    return isinstance(value, dict) and all(
        isinstance(value.get(k), str) and value[k].strip() and not set(value[k]) & set('\r\n\x00')
        for k in ('name', 'email'))


# V12: a wrong value here would stop a running engine or make its steps fail. These checks apply only to
# what a reload changes, so a file that already works at start is never refused because of them.
RELOAD_CHECKS = {
    'monitoring': {'loop_seconds': _nonnegative, 'report_every_seconds': _nonnegative},
    'develop': {'stall_limit': _count(1), 'no_change_limit': _count(1), 'agent_error_limit': _count(1),
                'report_window_chars': _count(0), 'evidence_window_chars': _count(0)},
    'review': {'max_fix_rounds': _count(1)},
    'network': {'retry_delays_seconds': _delays, 'git_timeout_seconds': _positive,
                'outage_backoff_seconds': _delays},
    'scheduling': {'step_order': _strings},
    'notifications': {'events': _strings, 'command': _optional(_valid_command)},
    'logging': {'max_bytes': _optional(_count(0)), 'keep_archives': _optional(_count(0)),
                'level': lambda v: v in ('DEBUG', 'INFO', 'WARN', 'ERROR', 'CRITICAL')},
    'env': {'remove_prefixes': _strings, 'remove': _strings, 'set': lambda v: isinstance(v, dict),
            'agent_private': lambda v: isinstance(v, dict) and all(map(_strings, v.values()))},
    'instructions': {'code': _string, 'review': _string},
}
AGENT_RELOAD_CHECKS = {
    'timeout_seconds': _positive, 'max_sessions': _count(1), 'capabilities': _strings, 'model_args': _strings,
    'git_identity': _optional(_git_identity), 'model': _optional(_string),
    'instructions': lambda v: isinstance(v, dict) and all(map(_string, v.values())),
    'error_patterns': lambda v: isinstance(v, dict) and all(map(_strings, v.values())),
}
# storage: these settings are read each time they are used. The others decide where the project is.
STORAGE_LIVE = ('ignore', 'scan_seconds', 'backup', 'backup_keep', 'backup_days')
WHY_REPOSITORIES = 'the working copies on this computer belong to these repositories and branches'
WHY_STORAGE = 'the project folder is prepared when Orkestrator starts'
WHY_PROJECT_ID = 'it identifies the saved work and the log'
WHY_PROJECT_NAME = 'it is also the name of the project folder'


def _validate_quota(path, quota, errors):
    if not isinstance(quota, dict):
        errors.append(f'{path}: a group of settings is required')
        return
    minimum = quota.get('min_remaining_percent', 0)
    if type(minimum) not in (int, float) or not 0 <= minimum <= 100:
        errors.append(f'{path}.min_remaining_percent: a number from 0 to 100')
    if 'usage_command' in quota and not _valid_command(quota['usage_command']):
        errors.append(f'{path}.usage_command: a list of texts that starts with a program')
    directory = quota.get('sessions_dir', '')
    if not isinstance(directory, str) or '\x00' in directory:
        errors.append(f'{path}.sessions_dir: a text is required')
    if 'usage_timeout_seconds' in quota and not _positive(quota['usage_timeout_seconds']):
        errors.append(f'{path}.usage_timeout_seconds: a positive number is required')
    alarm = quota.get('alarm_after_hours')
    if alarm is not None and not _nonnegative(alarm):
        errors.append(f'{path}.alarm_after_hours: a number, zero or more, or null')
    delays = quota['backoff_seconds']
    if not isinstance(delays, list) or not all(map(_positive, delays)):
        errors.append(f'{path}.backoff_seconds: a list of positive numbers')


class ProjectConfig:
    def __init__(self, data, root):
        self.raw = data
        self.root = Path(root)
        self.data = _merge(DEFAULTS, data)
        # V50: `coder` is read as `author`; the file and `raw` stay as they are.
        roles, self.two_authors = canonical_keys(self.data.get('roles'))
        if roles is not None:
            self.data['roles'] = roles
        # V05: senza `storage` nulla cambia; con local/gdrive il remoto è la copia locale dell'istanza.
        self.storage_errors = _storage.apply_defaults(self.data, self.root)
        governance = self.data['governance']
        if governance['humans'] == {}:
            governance['humans'] = {'human': {'roles': ['operator']}}
        self.agents = {aid: _merge(AGENT_DEFAULTS, a) for aid, a in self.data.get('agents', {}).items()}
        self.validate()

    # --- accesso
    @property
    def project_id(self):
        return self.data['project']['id']

    @property
    def project_name(self):
        return self.data['project'].get('name', self.project_id)

    def repo(self, rid):
        try:
            return self.data['repositories'][rid]
        except KeyError:
            raise ConfigError(f'Repository not configured: {rid}')

    def role_agent(self, role):
        return self.data['roles'].get(canonical_role(role))

    def resolve_human(self, who=None, role_group=None):
        governance = self.data['governance']
        if who is None:
            who = governance.get('default_human', 'human')
        if not isinstance(who, str) or who not in governance['humans']:
            raise IdentityError(f"Unknown identity {who!r}. Use --as with an ID from governance.humans "
                                "or set governance.default_human to a listed ID in project.json.", who)
        if role_group and not any(self.human_has_role(who, role) for role in governance[role_group]):
            raise IdentityError(self.role_error(who, governance[role_group]), who, list(governance[role_group]))
        return who

    @staticmethod
    def role_error(who, roles):
        if not roles:
            return "No roles are authorized. Configure the required roles in project.json under governance."
        return (f"{who!r} is not authorized. Use --as with an identity in governance.humans "
                f"that has one of these roles: {', '.join(roles)}.")

    def humans_with_role(self, role):
        return [hid for hid, h in self.data['governance']['humans'].items() if role in h.get('roles', [])]

    def human_has_role(self, who, role):
        h = self.data['governance']['humans'].get(who)
        return bool(h) and role in h.get('roles', [])

    def is_operator(self, who):
        return any(self.human_has_role(who, r) for r in self.data['governance']['operator_roles'])

    def can_approve_plan(self, who):
        return any(self.human_has_role(who, r) for r in self.data['governance']['plan_approvers'])

    def route_question(self, category):
        routing = self.data['governance']['question_routing']
        return routing.get(category) or routing.get('default') or 'operator'

    def path(self, rel):
        p = Path(rel)
        return p if p.is_absolute() else self.root / p

    def mode_for(self, plan=None):
        """Mode in use: the one of the plan, else the one of project.json, else None (Coding as before V51: the
        instructions of the project, or the ones in the engine)."""
        chosen = plan.get('mode') if isinstance(plan, dict) else None
        return self.mode if chosen is None else self._find_mode(chosen)

    def _find_mode(self, chosen):
        try:
            return None if chosen is None else modes.find(chosen, self.root)
        except modes.ModeProblem as ex:
            raise ModeNotUsable(ex) from ex

    def integration_branch_cfg(self, rid, branch):
        return self.repo(rid).get('integration_branches', {}).get(branch)

    def redacted(self):
        """Configurazione da registrare all'avvio: nessun valore di variabili d'ambiente."""
        d = copy.deepcopy(self.data)
        d.get('env', {}).pop('set', None)
        return d

    def instructions_path(self, role, mode):
        """File with the instructions of the agent of ``role``, or None for the built-in text."""
        agent = self.agents.get(self.role_agent(role)) or {}
        rel = (agent.get('instructions') or {}).get(mode) or (self.data.get('instructions') or {}).get(mode)
        return self.path(rel) if rel else None

    def reload_changes(self, candidate):
        """Differences between the settings in use and ``candidate``, by name (V12).

        ConfigError for values the engine could not work with, RestartRequired for settings that a running
        engine cannot adopt: the whole edit is then refused. Command arguments never appear in the text."""
        def changed(old, new):
            old, new = (x if isinstance(x, dict) else {} for x in (old, new))
            return sorted(k for k in old.keys() | new.keys()
                          if k not in old or k not in new or old[k] != new[k])

        def check(prefix, values, fields, checks):
            errors.extend(f'{prefix}.{f}: value not valid' for f in fields
                          if f in values and f in checks and not checks[f](values[f]))

        changes, errors, restart = [], [], {}
        for key in changed(self.data, candidate.data):
            old, new = self.data.get(key), candidate.data.get(key)
            fields = changed(old, new)
            if key == 'workers':
                for field in fields:
                    if field not in DEFAULTS['workers']:
                        errors.append(f'workers.{field}: unknown setting')
                    else:
                        changes.append(f'workers.{field}: {old[field]} -> {new[field]}')
            elif key == 'autonomy':
                # V06: modificabile a caldo; vale per i task non ancora avviati.
                changes.append(f'autonomy: {old} -> {new}')
            elif key == 'agents':
                self._agent_changes(candidate, changed, check, changes)
            elif key == 'roles':
                changes.extend(f'roles.{r}: {old.get(r)} -> {new.get(r)}' for r in fields)
            elif key == 'governance':
                changes.extend('governance.' + field for field in fields)
                errors.extend(candidate.governance_errors())
            elif key == 'project':
                for field in fields:
                    if field == 'id':
                        restart['project.id'] = WHY_PROJECT_ID
                    elif field == 'name' and self._folder_from_name():
                        restart['project.name'] = WHY_PROJECT_NAME
                    else:
                        changes.append('project.' + field)
            elif key == 'repositories':
                restart['repositories'] = WHY_REPOSITORIES
            elif key == 'storage':
                if not old or not new:
                    restart['storage'] = WHY_STORAGE
                    continue
                for field in fields:
                    if field in STORAGE_LIVE:
                        changes.append('storage.' + field)
                    else:
                        restart['storage.' + field] = WHY_STORAGE
            elif isinstance(new, dict) or (new is None and isinstance(old, dict)):
                changes.extend(f'{key}.{field}' for field in fields)
                if key == 'limits':
                    errors.extend(f'limits.{f}: a number, zero or more, or null' for f in fields
                                  if new.get(f) is not None and not _nonnegative(new[f]))
                else:
                    check(key, new or {}, fields, RELOAD_CHECKS.get(key, {}))
            elif key in RELOAD_CHECKS:
                errors.append(f'{key}: a group of settings is required')
            else:
                changes.append(key)  # not a setting of the engine
        if errors:
            raise ConfigError('Settings not valid:\n- ' + '\n- '.join(errors), errors)
        if restart:
            raise RestartRequired(restart)
        return changes

    def _agent_changes(self, candidate, changed, check, changes):
        for aid in sorted(self.agents.keys() | candidate.agents.keys()):
            if aid not in candidate.agents:
                changes.append(f'agents.{aid}: removed')
                continue
            before, after = self.agents.get(aid), candidate.agents[aid]
            fields = changed(before, after)
            check(f'agents.{aid}', after, fields, AGENT_RELOAD_CHECKS)
            if before is None:
                changes.append(f'agents.{aid}: added')
            else:
                changes.extend(f'agents.{aid}.{field}' for field in fields)

    def _folder_from_name(self):
        st = self.data.get('storage') or {}
        return st.get('mode') == 'gdrive' and not st.get('project_dir')

    def governance_errors(self):
        """Checks for a governance that changes while the engine runs (V12): nobody may be locked out."""
        g, errors = self.data['governance'], []
        for field in ('operator_roles', 'plan_approvers'):
            if not _strings(g[field]):
                errors.append(f'governance.{field}: a list of roles')
        for hid, human in g['humans'].items():
            if not _strings(human.get('roles', [])):
                errors.append(f'governance.humans.{hid}.roles: a list of roles')
        if not all(isinstance(v, str) and v for v in g['question_routing'].values()):
            errors.append('governance.question_routing: one role for each category')
        if not errors and not any(map(self.is_operator, g['humans'])):
            errors.append('governance.humans: at least one person needs one of the roles in '
                          'governance.operator_roles, or nobody could stop or resume the work')
        who = g.get('default_human')
        if who is not None and (not isinstance(who, str) or who not in g['humans']):
            errors.append('governance.default_human: use one of the IDs in governance.humans')
        return errors

    # --- validazione
    def validate(self):
        d = self.data
        errors = list(getattr(self, 'storage_errors', []))
        monitoring = d['monitoring']
        if not isinstance(monitoring, dict):
            errors.append('monitoring: a group of settings is required')
        elif not _nonnegative(monitoring.get('config_reload_warn_seconds', 300)):
            errors.append('monitoring.config_reload_warn_seconds: a number, zero or more, is required')
        if d.get('schema_version') != 1:
            errors.append(_problem('schema_version', 'schema_version must be 1'))
        if 'autonomy' in d and d['autonomy'] not in AUTONOMY_LEVELS:
            errors.append('autonomy: use "autonomous", "balanced" or "supervised"')
        proj = d.get('project') or {}
        if not _ID.match(str(proj.get('id', ''))):
            errors.append(_problem('project.id', 'project.id is missing or not valid'))
        repos = d.get('repositories')
        if not isinstance(repos, dict) or not repos:
            errors.append('repositories: at least one repository')
            repos = {}
        clone_names = {}
        for rid, r in repos.items():
            if not _ID.match(rid):
                errors.append(_problem('repositories', f'repository id not valid: {rid}'))
            if not r.get('url'):
                errors.append(_problem(f'repositories.{rid}.url', f'repositories.{rid}.url is required'))
            ib = r.get('integration_branches')
            if not isinstance(ib, dict) or not ib:
                errors.append(f'repositories.{rid}.integration_branches: at least one allowed branch')
                ib = {}
            protected = set(r.get('protected_branches', []))
            for b, bc in ib.items():
                field = f'repositories.{rid}.integration_branches.{b}'
                if b in protected:
                    errors.append(_problem(field, f'{rid}: {b} is protected and cannot be an automatic integration branch'))
                if not isinstance(bc, dict):
                    errors.append(_problem(field, f'{rid}.integration_branches.{b} must be a group of settings'))
                    continue
                rb = bc.get('reports_branch')
                for kind, branch in [('integration', b), ('reports', rb)]:
                    if not branch:
                        continue
                    key = (kind, safe_name(f'{rid}__{branch}').casefold())
                    prior = clone_names.setdefault(key, (rid, branch))
                    if prior != (rid, branch):
                        errors.append(_problem(field, f'{rid}: the clone folders of {branch} and {prior} are the same'))
                if rb and (rb in protected or rb in ib):
                    errors.append(_problem(f'{field}.reports_branch', f'{rid}: the reports branch {rb} is protected'))
                start = bc.get('start')
                if start is not None and not re.fullmatch(r'[0-9a-f]{40}', str(start)):
                    errors.append(_problem(f'{field}.start', f'{rid}.{b}.start must be a complete commit id'))
        agents = self.agents
        if not agents:
            errors.append('agents: at least one agent')
        for aid, a in agents.items():
            _validate_quota(f'agents.{aid}.quota', a['quota'], errors)
            if not _ID.match(aid):
                errors.append(_problem('agents', f'agent id not valid: {aid}'))
            if not _valid_command(a.get('command')):
                errors.append(f'agents.{aid}.command: a list with at least one word')
            commands = a.get('commands', {})
            if not isinstance(commands, dict) or not all(_valid_command(c) for c in commands.values()):
                errors.append(f'agents.{aid}.commands: commands not valid')
            if a.get('input') not in ('stdin', 'file', 'arg'):
                errors.append(f'agents.{aid}.input: stdin, file o arg')
            for k, v in (a.get('error_patterns') or {}).items():
                for p in v:
                    try:
                        re.compile(p)
                    except re.error as ex:
                        errors.append(f'agents.{aid}.error_patterns.{k}: regular expression not valid ({ex})')
            if not (a.get('structured_output') == 'auto' or type(a.get('structured_output')) is bool):
                errors.append(f'agents.{aid}.structured_output: auto, true o false')
            if int(a.get('max_sessions', 1)) < 1:
                errors.append(_problem(f'agents.{aid}.max_sessions', f'agents.{aid}.max_sessions >= 1'))
        roles = d.get('roles') or {}
        if self.two_authors:
            errors.append(_problem(f'roles.{AUTHOR} (roles.{EARLIER_AUTHOR}, its earlier name, has a different value: '
                                   f'keep only roles.{AUTHOR})',
                                   f'roles.{AUTHOR}: ' + two_names(f'roles.{AUTHOR}', f'roles.{EARLIER_AUTHOR}')))
        for r in ROLE_NAMES:
            if r not in roles:
                errors.append(_problem(f'roles.{r}', f'roles.{r} is required'))
            elif roles[r] not in agents:
                errors.append(f'roles.{r}: agent {roles[r]} is not configured')
        if roles.get(AUTHOR) in agents and 'code' not in agents[roles[AUTHOR]]['capabilities']:
            errors.append(_problem(f"agents.{roles[AUTHOR]}.capabilities", 'the author must have the capability "code"'))
        if roles.get('reviewer') in agents and 'review' not in agents[roles['reviewer']]['capabilities']:
            errors.append(_problem(f"agents.{roles['reviewer']}.capabilities", 'the reviewer must have the capability "review"'))
        if roles.get(AUTHOR) and roles.get(AUTHOR) == roles.get('reviewer'):
            errors.append(_problem('roles.reviewer', 'the author and the reviewer must be two different agents (independent review)'))
        w = d['workers']
        for field in ('development', 'validation'):
            if int(w.get(field, 1)) < 1:
                errors.append(_problem(f'workers.{field}', f'workers.{field} >= 1'))
        if type(w['max_unreviewed_candidates']) is not int or w['max_unreviewed_candidates'] < 0:
            errors.append('workers.max_unreviewed_candidates: a whole number, zero or more')
        protocol_limit = d['develop'].get('protocol_error_limit')
        if type(protocol_limit) is not int or protocol_limit < 1:
            errors.append('develop.protocol_error_limit: whole number >= 1')
        validation_limit = d['validation'].get('max_consecutive_failures')
        if type(validation_limit) is not int or validation_limit < 1:
            errors.append('validation.max_consecutive_failures: whole number >= 1')
        validation = d['validation']
        for field in ('steps', 'pre_steps'):
            if not isinstance(validation[field], list):
                raise ConfigError(f'validation.{field}: a list is required', [f'validation.{field}: '])
            for step in validation[field]:
                if not isinstance(step, dict):
                    raise ConfigError(f'validation.{field}: a group of settings is required', [f'validation.{field}: '])
                if field == 'pre_steps' and not _valid_command(step.get('command')):
                    errors.append('validation.pre_steps: command not valid')
        for step in [validation, *validation['steps'], *validation['pre_steps']]:
            timeout = step.get('timeout_seconds', validation['timeout_seconds'])
            if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
                errors.append('validation.timeout_seconds: a positive number')
        names = set()
        for s in d['validation']['steps']:
            if not s.get('name') or s['name'] in names:
                errors.append('validation.steps: a name is required and must be used once')
            names.add(s.get('name'))
            typ = s.get('type', 'command')
            if typ not in ('command', 'http_smoke', 'test_suite'):
                errors.append(f"validation.steps.{s.get('name')}: type {typ} not supported")
            if typ == 'test_suite':
                label = f"validation.steps.{s.get('name')}"
                if 'command' in s:
                    errors.append(f'{label}: test_suite uses tests, not command')
                parallelism = s.get('parallelism', 1)
                if type(parallelism) is not int or not 1 <= parallelism <= 32:
                    errors.append(f'{label}.parallelism: whole number from 1 to 32')
                cases = s.get('tests')
                if not isinstance(cases, list) or not cases:
                    errors.append(f'{label}.tests: a list with at least one test')
                    cases = []
                case_names = set()
                for case in cases:
                    if not isinstance(case, dict):
                        errors.append(f'{label}.tests: a group of settings is required')
                        continue
                    name = case.get('name')
                    if (not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}', name)
                            or name.casefold() in case_names):
                        errors.append(f'{label}.tests: a valid name is required, used once (capital letters do not count)')
                    else:
                        case_names.add(name.casefold())
                    command = case.get('command')
                    if (not isinstance(command, list) or not command or
                            any(not isinstance(arg, str) or '\x00' in arg for arg in command) or not command[0]):
                        errors.append(f'{label}.tests.{name}: command not valid')
                    if type(case.get('parallel_safe', False)) is not bool:
                        errors.append(f'{label}.tests.{name}.parallel_safe: true or false')
                    timeout = case.get('timeout_seconds', s.get('timeout_seconds', d['validation']['timeout_seconds']))
                    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
                        errors.append(f'{label}.tests.{name}.timeout_seconds: a positive number')
            elif not _valid_command(s.get('command')):
                errors.append(f"validation.steps.{s.get('name')}: command is required")
            if typ == 'http_smoke' and not s.get('url'):
                errors.append(f"validation.steps.{s.get('name')}: url is required")
        labels = d['review']['verdict_labels']
        if set(labels) != set(VERDICTS) or len(set(labels.values())) != len(VERDICTS):
            errors.append('review.verdict_labels: a different label for each verdict')
        humans = d['governance']['humans']
        for hid in humans:
            if not _ID.match(hid):
                errors.append(f'governance.humans: id not valid {hid}')
        for k, v in (d['env'].get('set') or {}).items():
            if not isinstance(v, str) or not v.startswith('$'):
                errors.append(f'env.set.{k}: only the name of a variable ($NAME), never the value itself')
            # V33 (C59): env.set reaches validation, which runs code written by the agents.
            if secret_like_name(k):
                errors.append(f'env.set.{k}: {SECRET_IN_ENV_SET}')
            elif isinstance(v, str) and v.startswith('$') and secret_like_name(v[1:]):
                errors.append(f'env.set.{k}: {SECRET_IN_ENV_SET} (it reads {v})')
        if errors:
            raise ConfigError('Settings not valid:\n- ' + '\n- '.join(errors), errors)
        self.mode = self._find_mode(d.get('mode'))


# Errors that malformed but syntactically valid JSON can raise while settings are merged and checked.
STRUCTURE_ERRORS = (TypeError, AttributeError, KeyError, IndexError, ValueError, OverflowError, RecursionError)


def structure_errors(data):
    """Places where valid JSON has the wrong shape (V26, V4RC11-X02/X05): an object where an object
    is read by key, a list where a list is read. Null counts as wrong: the engine reads these
    sections by key. Each item is ``"<setting>: <reason>"``, like the other validation errors."""
    if not isinstance(data, dict):
        return [f'{ROOT_FIELD}: a JSON object is required ({{...}})']
    errors = []

    def need(value, kind, field):
        if not isinstance(value, kind):
            errors.append(f"{field}: {'a group of settings' if kind is dict else 'a list'} is required")
            return False
        return True

    for key, default in DEFAULTS.items():
        if isinstance(default, dict) and key in data:
            need(data[key], dict, key)
    # null is accepted where it always was (it reads as "not set"): project, repositories, roles.
    for key in ('project', 'repositories', 'roles'):
        if data.get(key) is not None:
            need(data[key], dict, key)
    if 'agents' in data:
        need(data['agents'], dict, 'agents')
    for group in ('repositories', 'agents'):
        items = data.get(group)
        if not isinstance(items, dict):
            continue
        for item_id, item in items.items():
            if group == 'agents' and item is None:
                continue  # merged with the agent defaults, then reported as a missing command
            if need(item, dict, f'{group}.{item_id}') and group == 'agents':
                for field, kind in (('error_patterns', dict), ('capabilities', list)):
                    if item.get(field) is not None:
                        need(item[field], kind, f'agents.{item_id}.{field}')
    governance = data.get('governance')
    if isinstance(governance, dict):
        for field, kind in (('humans', dict), ('question_routing', dict),
                            ('plan_approvers', list), ('operator_roles', list)):
            if field in governance:
                need(governance[field], kind, f'governance.{field}')
        humans = governance.get('humans')
        if isinstance(humans, dict):
            for hid, human in humans.items():
                if need(human, dict, f'governance.humans.{hid}') and 'roles' in human:
                    need(human['roles'], list, f'governance.humans.{hid}.roles')
    validation = data.get('validation')
    if isinstance(validation, dict):
        for field in ('steps', 'pre_steps'):
            if field in validation:
                need(validation[field], list, f'validation.{field}')
    review = data.get('review')
    if isinstance(review, dict) and 'verdict_labels' in review:
        need(review['verdict_labels'], dict, 'review.verdict_labels')
    return errors


def load_config(instance_dir, source=None):
    """The project settings, or ConfigError for any problem of the file: missing, not UTF-8, not JSON, a
    number that Python refuses to convert, JSON of the wrong shape (V26, V38). ``__cause__`` is the
    original error. Only an OSError comes out as it is: the file may be in use for a moment, and the
    supervisor tries again instead of giving up."""
    root = Path(instance_dir)
    path = root / 'project.json'
    try:
        if source is None:
            source = path.read_bytes()
        data = json.loads(source.decode('utf-8-sig'))
    except FileNotFoundError:
        raise ConfigError(f'project.json is missing in {root}')
    except json.JSONDecodeError as ex:
        raise ConfigError(f'project.json is not valid JSON: {ex}') from ex
    except RecursionError as ex:
        raise ConfigError('project.json is not valid JSON: too many brackets inside each other') from ex
    except ValueError as ex:  # also UnicodeDecodeError
        raise ConfigError(f'project.json cannot be read: {ex}') from ex
    errors = structure_errors(data)
    if errors:
        raise ConfigError('Settings not valid:\n- ' + '\n- '.join(errors), errors)
    try:
        config = ProjectConfig(data, root)
    except ConfigError:
        raise
    except STRUCTURE_ERRORS as ex:
        # Safety net for shapes not listed in structure_errors: still a settings problem.
        raise ConfigError(f'Settings not valid:\n- {ROOT_FIELD}: wrong structure '
                          f'({type(ex).__name__}: {ex})') from ex
    config.source = source
    return config
