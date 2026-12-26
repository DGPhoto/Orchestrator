"""V15A: shared fixtures (fixed clock and fixed time zone, temporary state files)."""
import datetime as dt
import shutil
import tempfile
import unittest
from pathlib import Path

from orchestrator.core import quota_policy as qp

# Fixed UTC+1 offset: no dependency on the machine's zone or on tzdata (missing on Windows).
TZ = dt.timezone(dt.timedelta(hours=1))
NOW = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.timezone.utc).timestamp()   # Monday 13:00 local
WEEK_RESET = dt.datetime(2026, 12, 22, 22, 0, tzinfo=dt.timezone.utc).timestamp()   # Tue 23:00 local
SESSION_RESET = NOW + 3 * 3600   # Mon 16:00 local

AGENTS = {'claude-reviewer': 'claude-code', 'codex-coder': 'codex',
          'claude-coder': 'claude-code', 'codex-spare': 'codex'}
LABELS = {'claude-code': 'Claude', 'codex': 'Codex'}   # given by the caller, unknown to the core
ROLES = {'author': 'codex-coder', 'reviewer': 'claude-reviewer'}


def window(used, reset):
    return {'used_percent': used, 'resets_at': reset}


def usage(claude_week=10, codex_week=10, claude_session=None, codex_session=None):
    result = {'claude-code': {'week': window(claude_week, WEEK_RESET)},
              'codex': {'week': window(codex_week, WEEK_RESET)}}
    if claude_session is not None:
        result['claude-code']['session'] = window(claude_session, SESSION_RESET)
    if codex_session is not None:
        result['codex']['session'] = window(codex_session, SESSION_RESET)
    return result


def settings(**raw):
    parsed, errors = qp.parse_settings(raw)
    assert not errors, errors
    return parsed


class V15ACase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='v15a-'))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = self.tmp / 'project' / 'quota-policy.json'

    def run_policy(self, use, cfg=None, *, now=NOW, roles=ROLES, autonomy='balanced', state=None):
        return qp.evaluate(state or self.state, usage=use, agents=AGENTS, roles=roles,
                           settings=cfg if cfg is not None else settings(), autonomy=autonomy, now=now, tz=TZ,
                           labels=LABELS)
