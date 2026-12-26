"""Registro degli adapter. Gli adapter sono separati dal motore (orchestrator/core)."""
from .base import Adapter
from .claude_code import ClaudeCodeAdapter
from .codex import CodexAdapter

REGISTRY = {'command': Adapter, 'claude-code': ClaudeCodeAdapter, 'codex': CodexAdapter}
# Kind of AI assistant, as a person names it in the skills of a mode (V51).
ASSISTANTS = {'claude-code': 'claude', 'codex': 'codex'}


def make_adapter(agent_id, cfg, env_cfg, clock=None):
    kind = cfg.get('adapter', 'command')
    try:
        cls = REGISTRY[kind]
    except KeyError:
        raise ValueError(f'Adapter not supported: {kind}')
    return cls(agent_id, cfg, env_cfg, clock)
